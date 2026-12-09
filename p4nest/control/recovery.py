"""运行时控制的崩溃恢复：把设备与 flows 拉回一致状态。

Responsibilities:
    - 读取未完成事务日志，判断设备与 flows 的当前状态。
    - 在可判定时提交或回滚，否则标记 IN_DOUBT。

Boundaries:
    - 只通过 ``ControlChannel`` 访问设备。
    - 不创建新事务，也不处理客户端请求。

Thread safety:
    - 由 ``ControlService`` 在启动或显式 recover 时串行调用。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from ..contracts.controlplane import ControlChannel
from ..model.errors import ControlPlaneError
from ..flows.config import FlowConfig
from ..flows.records import (
    entry_from_dict,
    group_from_dict,
    member_from_dict,
)
from ..flows.store import FlowStore
from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    TableEntrySpec,
    TableUpdate,
)
from .journal import JournalStore, TransactionJournal

logger = logging.getLogger("p4nest.control.recovery")


def _entry_key(entry: TableEntrySpec) -> tuple[str, str, int | None, bool]:
    """返回表项的规范化比较键。"""
    import json

    return (
        entry.table,
        json.dumps(dict(entry.match), sort_keys=True, default=str),
        entry.priority,
        entry.default_action,
    )


def _spec_from_view(view: Any) -> TableEntrySpec:
    """把设备读回的视图转成表项值对象。"""
    return TableEntrySpec(
        table=view.table,
        match=dict(view.match),
        action=view.action or None,
        params=dict(view.params),
        priority=view.priority,
        default_action=view.default,
        action_profile_member_id=view.action_profile_member_id,
        action_profile_group_id=view.action_profile_group_id,
    )


def _member_key(member: ActionProfileMemberSpec) -> tuple[str, int]:
    """返回 member 的唯一键。"""
    return member.action_profile, member.member_id


def _group_key(group: ActionProfileGroupSpec) -> tuple[str, int]:
    """返回 group 的唯一键。"""
    return group.action_profile, group.group_id


class RecoveryManager:
    """根据事务日志把设备与 flows 恢复到一致状态。

    Args:
        channels: 交换机名到控制通道的映射。
        flow_store: ``flows.json`` 存储。
        journal_store: 事务日志存储。
    """

    def __init__(
        self,
        channels: Mapping[str, ControlChannel],
        flow_store: FlowStore,
        journal_store: JournalStore,
    ) -> None:
        """保存通道与存储。"""
        self._channels = dict(channels)
        self._flow_store = flow_store
        self._journal_store = journal_store

    def recover_all(self) -> list[TransactionJournal]:
        """恢复所有未完成事务；失败的事务标记为 IN_DOUBT。"""
        journals = self._journal_store.scan_incomplete()
        result: list[TransactionJournal] = []
        for journal in journals:
            try:
                self.recover(journal)
            except Exception as exc:
                logger.exception("journal recovery failed: %s", journal.request_id)
                journal.tx_state = "IN_DOUBT"
                journal.error = str(exc)
                self._save(journal)
            result.append(journal)
        return result

    def recover(self, journal: TransactionJournal) -> None:
        """恢复单个事务。

        Raises:
            ControlPlaneError: 状态无法判定或回滚失败。
        """
        if journal.tx_state in ("COMMITTED", "ABORTED"):
            self._journal_store.delete(journal.request_id)
            return
        if journal.tx_state == "IN_DOUBT":
            return
        if not journal.step("device_write_started"):
            if journal.tx_state == "ACTIVE":
                self._journal_store.delete(journal.request_id)
                return
        device = self._device_states(journal)
        flows = self._flows_state(journal)
        if all(state == "old" for state in device) and flows == "old":
            self._finish_aborted(journal)
            return
        if all(state == "new" for state in device) and flows == "new":
            self._finish_committed(journal)
            return
        if all(state == "new" for state in device) and flows == "old":
            self._rollback(journal)
            return
        if all(state == "old" for state in device) and flows == "new":
            self._set_in_doubt(journal, "device is old but flows is new")
            return
        if "other" in device or flows == "other":
            self._set_in_doubt(journal, "cannot determine device or flows state")
            return
        self._set_in_doubt(journal, "mixed device states")

    def _finish_committed(self, journal: TransactionJournal) -> None:
        """标记事务已提交并删除日志。"""
        journal.tx_state = "COMMITTED"
        self._save(journal)
        self._journal_store.delete(journal.request_id)

    def _finish_aborted(self, journal: TransactionJournal) -> None:
        """标记事务已回滚并删除日志。"""
        journal.tx_state = "ABORTED"
        self._save(journal)
        self._journal_store.delete(journal.request_id)

    def _set_in_doubt(self, journal: TransactionJournal, error: str) -> None:
        """标记事务无法判定并抛出错误。"""
        journal.tx_state = "IN_DOUBT"
        journal.error = error
        self._save(journal)
        raise ControlPlaneError(error)

    def _rollback(self, journal: TransactionJournal) -> None:
        """按相反顺序回滚事务中的设备操作。"""
        journal.tx_state = "ABORTING"
        journal.set_step("rollback_started", True)
        self._save(journal)
        try:
            for operation in self._rollback_order(journal.operations):
                self._rollback_operation(journal.switch, operation)
        except Exception as exc:
            journal.tx_state = "IN_DOUBT"
            journal.error = f"rollback failed: {exc}"
            journal.set_step("rollback_done", False)
            self._save(journal)
            raise ControlPlaneError(journal.error) from exc
        journal.set_step("rollback_done", True)
        self._finish_aborted(journal)

    @staticmethod
    def _rollback_order(operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """返回回滚顺序：表项、group、member。"""
        order = {"table": 0, "group": 1, "member": 2}
        return sorted(
            operations,
            key=lambda op: order.get(op.get("entity_type"), 99),
        )

    def _rollback_operation(self, switch: str, operation: dict[str, Any]) -> None:
        """回滚单条设备操作。"""
        channel = self._channels[switch]
        entity_type = operation.get("entity_type")
        old = operation.get("old")
        new = operation.get("new")
        if entity_type == "table":
            old_spec = entry_from_dict(old) if old is not None else None
            new_spec = entry_from_dict(new) if new is not None else None
            if old_spec is None and new_spec is not None:
                channel.write_batch([TableUpdate.delete(new_spec)])
            elif old_spec is not None:
                current = self._read_table(switch, old_spec)
                if current is None:
                    channel.write_batch([TableUpdate.insert(old_spec)])
                elif _entry_key(current) == _entry_key(old_spec):
                    return
                else:
                    channel.write_batch([TableUpdate.modify(old_spec)])
            return
        if entity_type == "member":
            old_spec = member_from_dict(old) if old is not None else None
            new_spec = member_from_dict(new) if new is not None else None
            if old_spec is None and new_spec is not None:
                channel.delete_member(new_spec)
            elif old_spec is not None:
                current = self._read_member(switch, old_spec)
                if current is None:
                    channel.write_member(old_spec)
                elif _member_key(current) == _member_key(old_spec):
                    return
                else:
                    channel.write_member(old_spec)
            return
        if entity_type == "group":
            old_spec = group_from_dict(old) if old is not None else None
            new_spec = group_from_dict(new) if new is not None else None
            if old_spec is None and new_spec is not None:
                channel.delete_group(new_spec)
            elif old_spec is not None:
                current = self._read_group(switch, old_spec)
                if current is None:
                    channel.write_group(old_spec)
                elif _group_key(current) == _group_key(old_spec):
                    return
                else:
                    channel.write_group(old_spec)
            return
        raise ControlPlaneError(f"unknown journal entity type: {entity_type!r}")

    def _device_states(self, journal: TransactionJournal) -> list[str]:
        """返回事务中每条操作对应的设备状态。"""
        result: list[str] = []
        for operation in journal.operations:
            result.append(self._device_state(journal.switch, operation))
        return result

    def _device_state(self, switch: str, operation: dict[str, Any]) -> str:
        """判断单条操作在设备上处于 old、new 还是 other。"""
        entity_type = operation.get("entity_type")
        old = operation.get("old")
        new = operation.get("new")
        if entity_type == "table":
            old_spec = entry_from_dict(old) if old is not None else None
            new_spec = entry_from_dict(new) if new is not None else None
            current = self._read_table(
                switch, old_spec or new_spec, table=(old_spec or new_spec).table
            )
            if old_spec is None and current is None:
                return "old"
            if new_spec is None and current is None:
                return "new"
            if current is not None and old_spec is not None and _entry_key(current) == _entry_key(old_spec):
                return "old"
            if current is not None and new_spec is not None and _entry_key(current) == _entry_key(new_spec):
                return "new"
            return "other"
        if entity_type == "member":
            old_spec = member_from_dict(old) if old is not None else None
            new_spec = member_from_dict(new) if new is not None else None
            current = self._read_member(switch, old_spec or new_spec)
            if old_spec is None and current is None:
                return "old"
            if new_spec is None and current is None:
                return "new"
            if current is not None and old_spec is not None and _member_key(current) == _member_key(old_spec):
                return "old"
            if current is not None and new_spec is not None and _member_key(current) == _member_key(new_spec):
                return "new"
            return "other"
        if entity_type == "group":
            old_spec = group_from_dict(old) if old is not None else None
            new_spec = group_from_dict(new) if new is not None else None
            current = self._read_group(switch, old_spec or new_spec)
            if old_spec is None and current is None:
                return "old"
            if new_spec is None and current is None:
                return "new"
            if current is not None and old_spec is not None and _group_key(current) == _group_key(old_spec):
                return "old"
            if current is not None and new_spec is not None and _group_key(current) == _group_key(new_spec):
                return "new"
            return "other"
        raise ControlPlaneError(f"unknown journal entity type: {entity_type!r}")

    def _flows_state(self, journal: TransactionJournal) -> str:
        """判断事务在 flows 上处于 old、new 还是 other。"""
        try:
            config = self._flow_store.load()
        except Exception:
            return "other"
        states = [
            self._flows_operation_state(config, journal.switch, operation)
            for operation in journal.operations
        ]
        if states and all(state == "new" for state in states):
            return "new"
        if states and all(state == "old" for state in states):
            return "old"
        return "other"

    def _flows_operation_state(
        self, config: FlowConfig, switch: str, operation: dict[str, Any]
    ) -> str:
        """判断单条操作在 flows 上的状态。"""
        entity_type = operation.get("entity_type")
        old = operation.get("old")
        new = operation.get("new")
        has_old = self._flows_has(config, switch, entity_type, old)
        has_new = self._flows_has(config, switch, entity_type, new)
        if old is None and new is not None:
            return "new" if has_new else "old"
        if old is not None and new is None:
            return "new" if not has_old else "old"
        if has_new:
            return "new"
        if has_old:
            return "old"
        return "other"

    @staticmethod
    def _flows_has(
        config: FlowConfig, switch: str, entity_type: str, record: Any
    ) -> bool:
        """返回 flows 是否包含指定记录。"""
        if record is None:
            return False
        if entity_type == "table":
            spec = entry_from_dict(record)
            return any(
                _entry_key(entry) == _entry_key(spec)
                for entry in config.for_switch(switch)
            )
        if entity_type == "member":
            spec = member_from_dict(record)
            return any(
                _member_key(member) == _member_key(spec)
                for member in config.members_for_switch(switch)
            )
        if entity_type == "group":
            spec = group_from_dict(record)
            return any(
                _group_key(group) == _group_key(spec)
                for group in config.groups_for_switch(switch)
            )
        return False

    def _read_table(
        self,
        switch: str,
        spec: TableEntrySpec | None,
        *,
        table: str | None = None,
    ) -> TableEntrySpec | None:
        """从设备读取指定表项；不存在时返回 None。"""
        if spec is None and table is None:
            return None
        channel = self._channels[switch]
        target = table or (spec.table if spec is not None else None)
        views = channel.read(target)
        if spec is None:
            return None
        key = _entry_key(spec)
        for view in views:
            current = _spec_from_view(view)
            if _entry_key(current) == key:
                return current
        return None

    def _read_member(
        self, switch: str, spec: ActionProfileMemberSpec | None
    ) -> ActionProfileMemberSpec | None:
        """从设备读取指定 member；不存在时返回 None。"""
        if spec is None:
            return None
        channel = self._channels[switch]
        for view in channel.read_members(spec.action_profile):
            current = ActionProfileMemberSpec(
                action_profile=view.action_profile,
                member_id=view.member_id,
                action=view.action,
                params=view.params,
            )
            if _member_key(current) == _member_key(spec):
                return current
        return None

    def _read_group(
        self, switch: str, spec: ActionProfileGroupSpec | None
    ) -> ActionProfileGroupSpec | None:
        """从设备读取指定 group；不存在时返回 None。"""
        if spec is None:
            return None
        channel = self._channels[switch]
        for view in channel.read_groups(spec.action_profile):
            current = ActionProfileGroupSpec(
                action_profile=view.action_profile,
                group_id=view.group_id,
                members=view.members,
                max_size=view.max_size,
            )
            if _group_key(current) == _group_key(spec):
                return current
        return None

    def _save(self, journal: TransactionJournal) -> None:
        """保存日志，并把写入失败翻译成 ``ControlPlaneError``。"""
        try:
            self._journal_store.save(journal)
        except Exception as exc:
            logger.exception("cannot save journal %s", journal.request_id)
            raise ControlPlaneError(f"cannot save journal: {exc}") from exc
