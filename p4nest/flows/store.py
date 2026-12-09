"""``flows.json`` 的增量合并与事务标记。

Responsibilities:
    - 在内存中预览表项、member、group 的增量变更。
    - 按需把合并结果原子写回文件。
    - 记录 ``IN_DOUBT`` 事务所需的 inflight 文件。

Boundaries:
    - 不连接交换机；设备写入属于控制服务。
    - 不依赖 protobuf 或具体控制器。

Thread safety:
    - 实例无内部锁；调用方负责串行化读写。
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..model.errors import FlowError
from ..model.table import (
    ActionProfileUpdate,
    TableEntrySpec,
    TableUpdate,
)
from .config import FlowConfig
from .match import serialize_match_value


def _stable(value: Any) -> str:
    """返回稳定的 JSON 字符串，用于构造合并键。"""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _normalize(value: Any) -> Any:
    """递归归一化匹配值，使等价输入得到相同的合并键。"""
    value = serialize_match_value(value)
    if isinstance(value, dict):
        return {key: _normalize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    return value


def _entry_key(entry: TableEntrySpec) -> tuple[str, str, int | None, bool]:
    """返回表项的合并键：表名、匹配、优先级与是否默认动作。"""
    match = {
        key: _normalize(value)
        for key, value in entry.match.items()
    }
    return (
        entry.table,
        _stable(match),
        entry.priority,
        entry.default_action,
    )


def _normalized_entry(entry: TableEntrySpec, *, require_action: bool) -> TableEntrySpec:
    """校验并复制表项，归一化匹配值。"""
    if not isinstance(entry, TableEntrySpec):
        raise FlowError("entry must be a TableEntrySpec")
    if not entry.table:
        raise FlowError("table must not be empty")
    if entry.default_action and entry.match:
        raise FlowError("default action must not have match fields")
    if entry.default_action and entry.priority is not None:
        raise FlowError("default action must not have priority")
    if require_action:
        selected = [
            entry.action is not None,
            entry.action_profile_member_id is not None,
            entry.action_profile_group_id is not None,
        ]
        if sum(selected) != 1:
            raise FlowError(
                "exactly one of action, member_id, group_id is required"
            )
    return TableEntrySpec(
        table=entry.table,
        match={
            key: _normalize(value)
            for key, value in entry.match.items()
        },
        action=entry.action,
        params=dict(entry.params),
        priority=entry.priority,
        default_action=entry.default_action,
        action_profile_member_id=entry.action_profile_member_id,
        action_profile_group_id=entry.action_profile_group_id,
    )


class FlowStore:
    """``flows.json`` 的读写入口与增量合并器。

    Args:
        path: ``flows.json`` 路径；``None`` 时只做内存合并。
        log_dir: 运行日志目录；用于放置 ``control.inflight.json``。

    Invariants:
        - ``load`` 在文件不存在时返回空配置，不创建文件。
        - ``preview_*`` 不写盘；``update_*`` 默认写盘。
    """

    def __init__(self, path: str | Path | None, *, log_dir: str | Path | None = None) -> None:
        """保存路径并计算 inflight 文件位置。"""
        self.path = Path(path).expanduser().resolve() if path is not None else None
        self.log_dir = Path(log_dir).expanduser().resolve() if log_dir is not None else None
        self.inflight_path = (
            self.log_dir / "control.inflight.json"
            if self.log_dir is not None
            else None
        )

    @property
    def recovery_required(self) -> bool:
        """返回是否存在需要恢复的 inflight 事务。"""
        return bool(self.inflight_path is not None and self.inflight_path.exists())

    def load(self) -> FlowConfig:
        """读取当前 ``flows.json``；文件或路径缺失时返回空配置。

        Raises:
            FlowError: 文件存在但无法解析。
        """
        if self.path is None:
            return FlowConfig({})
        if not self.path.exists():
            return FlowConfig({})
        return FlowConfig.from_file(self.path)

    def save(self, config: FlowConfig) -> None:
        """把配置原子写回 ``flows.json``。

        Raises:
            FlowError: 未配置路径或写入失败。
        """
        if self.path is None:
            raise FlowError("flows path is not configured")
        config.save(self.path)

    def preview_table(
        self,
        switch: str,
        updates: Sequence[TableUpdate],
    ) -> FlowConfig:
        """在内存中合并一批表项更新，不写盘。

        合并键为 ``(表名, 归一化匹配, 优先级, 是否默认动作)``：
        命中则替换，未命中则追加；删除只移除命中的表项。

        Args:
            switch: 目标交换机。
            updates: 表项更新序列。

        Returns:
            合并后的新配置。

        Raises:
            FlowError: 交换机名为空或更新不是 ``TableUpdate``。
        """
        if not switch:
            raise FlowError("switch must not be empty")
        config = self.load()
        entries = list(config.for_switch(switch))
        for update in updates:
            if not isinstance(update, TableUpdate):
                raise FlowError("updates must contain TableUpdate objects")
            require_action = update.kind != "delete"
            normalized = _normalized_entry(update.entry, require_action=require_action)
            key = _entry_key(normalized)
            index = next(
                (i for i, entry in enumerate(entries) if _entry_key(entry) == key),
                None,
            )
            if update.kind == "delete":
                if index is not None:
                    entries.pop(index)
                continue
            if index is None:
                entries.append(normalized)
            else:
                entries[index] = normalized
        entries_by_switch: dict[str, tuple[TableEntrySpec, ...]] = dict(config.entries)
        entries_by_switch[switch] = tuple(entries)
        return FlowConfig(
            entries_by_switch,
            dict(config.members),
            dict(config.groups),
        )

    def update(
        self,
        switch: str,
        updates: Sequence[TableUpdate],
        *,
        save: bool = True,
    ) -> FlowConfig:
        """合并表项更新，并按 ``save`` 决定是否写盘。

        Args:
            switch: 目标交换机。
            updates: 表项更新序列。
            save: 是否立即写回文件。

        Returns:
            合并后的新配置。

        Raises:
            FlowError: 合并或写盘失败。
        """
        result = self.preview_table(switch, updates)
        if save:
            self.save(result)
        return result

    def preview_member(
        self,
        switch: str,
        update: ActionProfileUpdate,
    ) -> FlowConfig:
        """在内存中合并一次 member 变更，不写盘。

        Args:
            switch: 目标交换机。
            update: member 类更新。

        Returns:
            合并后的新配置。

        Raises:
            FlowError: 更新类型不是 member 类。
        """
        if update.kind not in ("member_insert", "member_modify", "member_delete"):
            raise FlowError("member update expected")
        assert update.member is not None
        config = self.load()
        members = list(config.members_for_switch(switch))
        key = (update.member.action_profile, update.member.member_id)
        index = next(
            (
                i
                for i, member in enumerate(members)
                if (member.action_profile, member.member_id) == key
            ),
            None,
        )
        if update.kind == "member_delete":
            if index is not None:
                members.pop(index)
        elif index is None:
            members.append(update.member)
        else:
            members[index] = update.member
        members_by_switch = dict(config.members)
        members_by_switch[switch] = tuple(members)
        return FlowConfig(
            dict(config.entries),
            members_by_switch,
            dict(config.groups),
        )

    def update_member(
        self,
        switch: str,
        update: ActionProfileUpdate,
        *,
        save: bool = True,
    ) -> FlowConfig:
        """合并 member 变更，并按 ``save`` 决定是否写盘。

        Raises:
            FlowError: 合并或写盘失败。
        """
        result = self.preview_member(switch, update)
        if save:
            self.save(result)
        return result

    def preview_group(
        self,
        switch: str,
        update: ActionProfileUpdate,
    ) -> FlowConfig:
        """在内存中合并一次 group 变更，不写盘。

        Args:
            switch: 目标交换机。
            update: group 类更新。

        Returns:
            合并后的新配置。

        Raises:
            FlowError: 更新类型不是 group 类。
        """
        if update.kind not in ("group_insert", "group_modify", "group_delete"):
            raise FlowError("group update expected")
        assert update.group is not None
        config = self.load()
        groups = list(config.groups_for_switch(switch))
        key = (update.group.action_profile, update.group.group_id)
        index = next(
            (
                i
                for i, group in enumerate(groups)
                if (group.action_profile, group.group_id) == key
            ),
            None,
        )
        if update.kind == "group_delete":
            if index is not None:
                groups.pop(index)
        elif index is None:
            groups.append(update.group)
        else:
            groups[index] = update.group
        groups_by_switch = dict(config.groups)
        groups_by_switch[switch] = tuple(groups)
        return FlowConfig(
            dict(config.entries),
            dict(config.members),
            groups_by_switch,
        )

    def update_group(
        self,
        switch: str,
        update: ActionProfileUpdate,
        *,
        save: bool = True,
    ) -> FlowConfig:
        """合并 group 变更，并按 ``save`` 决定是否写盘。

        Raises:
            FlowError: 合并或写盘失败。
        """
        result = self.preview_group(switch, update)
        if save:
            self.save(result)
        return result

    def mark_inflight(
        self,
        *,
        request_id: str,
        switch: str,
        operation: str,
        old_entries: Sequence[TableEntrySpec] = (),
        new_entries: Sequence[TableEntrySpec] = (),
    ) -> None:
        """记录一次进行中的写事务；未配置 ``log_dir`` 时什么也不做。

        Args:
            request_id: 请求标识。
            switch: 目标交换机。
            operation: 操作名。
            old_entries: 写入前的表项快照。
            new_entries: 写入后的表项快照。
        """
        if self.inflight_path is None:
            return
        self.inflight_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "request_id": request_id,
            "switch": switch,
            "operation": operation,
            "old_entries": [self._entry_dict(entry) for entry in old_entries],
            "new_entries": [self._entry_dict(entry) for entry in new_entries],
        }
        self._write_json_atomic(self.inflight_path, data)

    def clear_inflight(self) -> None:
        """删除 inflight 文件；文件不存在时忽略。"""
        if self.inflight_path is not None:
            self.inflight_path.unlink(missing_ok=True)

    @staticmethod
    def _entry_dict(entry: TableEntrySpec) -> dict[str, Any]:
        """把表项投影成 inflight 文件中的字典。"""
        return {
            "table": entry.table,
            "match": {key: _normalize(value) for key, value in entry.match.items()},
            "action": entry.action,
            "params": dict(entry.params),
            "priority": entry.priority,
            "default_action": entry.default_action,
        }

    @staticmethod
    def _write_json_atomic(path: Path, data: Any) -> None:
        """用临时文件加 ``os.replace`` 原子写入 JSON。"""
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        try:
            fd, name = tempfile.mkstemp(
                prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
            )
        except OSError as exc:
            raise FlowError(f"cannot create temporary file for {path}: {exc}") from exc
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(temporary, path)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise FlowError(f"cannot write {path}: {exc}") from exc
