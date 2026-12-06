from __future__ import annotations

import logging
from typing import Any, Mapping

from p4.v1 import p4runtime_pb2

from ..errors import ControlPlaneError
from ..flows.config import FlowConfig
from ..flows.store import FlowStore
from ..p4rt.action_profile import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    group_from_dict,
    member_from_dict,
)
from ..p4rt.entry import TableEntrySpec, TableUpdate, entry_from_dict
from .journal import JournalStore, TransactionJournal

logger = logging.getLogger("p4nest.control.recovery")


def _entry_key(entry: TableEntrySpec) -> tuple[str, str, int | None, bool]:
    import json

    return (
        entry.table,
        json.dumps(dict(entry.match), sort_keys=True, default=str),
        entry.priority,
        entry.default_action,
    )


def _spec_from_view(view: Any) -> TableEntrySpec:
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
    return member.action_profile, member.member_id


def _group_key(group: ActionProfileGroupSpec) -> tuple[str, int]:
    return group.action_profile, group.group_id


class RecoveryManager:
    def __init__(
        self,
        controllers: Mapping[str, Any],
        flow_store: FlowStore,
        journal_store: JournalStore,
    ) -> None:
        self._controllers = dict(controllers)
        self._flow_store = flow_store
        self._journal_store = journal_store

    def recover_all(self) -> list[TransactionJournal]:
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
        journal.tx_state = "COMMITTED"
        self._save(journal)
        self._journal_store.delete(journal.request_id)

    def _finish_aborted(self, journal: TransactionJournal) -> None:
        journal.tx_state = "ABORTED"
        self._save(journal)
        self._journal_store.delete(journal.request_id)

    def _set_in_doubt(self, journal: TransactionJournal, error: str) -> None:
        journal.tx_state = "IN_DOUBT"
        journal.error = error
        self._save(journal)
        raise ControlPlaneError(error)

    def _rollback(self, journal: TransactionJournal) -> None:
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
        order = {"table": 0, "group": 1, "member": 2}
        return sorted(
            operations,
            key=lambda op: order.get(op.get("entity_type"), 99),
        )

    def _rollback_operation(self, switch: str, operation: dict[str, Any]) -> None:
        controller = self._controllers[switch]
        entity_type = operation.get("entity_type")
        old = operation.get("old")
        new = operation.get("new")
        if entity_type == "table":
            old_spec = entry_from_dict(old) if old is not None else None
            new_spec = entry_from_dict(new) if new is not None else None
            if old_spec is None and new_spec is not None:
                controller.write_batch([TableUpdate.delete(new_spec)])
            elif old_spec is not None:
                current = self._read_table(switch, old_spec)
                if current is None:
                    controller.write_batch([TableUpdate.insert(old_spec)])
                elif _entry_key(current) == _entry_key(old_spec):
                    return
                else:
                    controller.write_batch([TableUpdate.modify(old_spec)])
            return
        if entity_type == "member":
            old_spec = member_from_dict(old) if old is not None else None
            new_spec = member_from_dict(new) if new is not None else None
            if old_spec is None and new_spec is not None:
                controller.write_action_profile_member(
                    new_spec, p4runtime_pb2.Update.DELETE
                )
            elif old_spec is not None:
                current = self._read_member(switch, old_spec)
                if current is None:
                    controller.write_action_profile_member(
                        old_spec, p4runtime_pb2.Update.INSERT
                    )
                elif _member_key(current) == _member_key(old_spec):
                    return
                else:
                    controller.write_action_profile_member(
                        old_spec, p4runtime_pb2.Update.MODIFY
                    )
            return
        if entity_type == "group":
            old_spec = group_from_dict(old) if old is not None else None
            new_spec = group_from_dict(new) if new is not None else None
            if old_spec is None and new_spec is not None:
                controller.write_action_profile_group(
                    new_spec, p4runtime_pb2.Update.DELETE
                )
            elif old_spec is not None:
                current = self._read_group(switch, old_spec)
                if current is None:
                    controller.write_action_profile_group(
                        old_spec, p4runtime_pb2.Update.INSERT
                    )
                elif _group_key(current) == _group_key(old_spec):
                    return
                else:
                    controller.write_action_profile_group(
                        old_spec, p4runtime_pb2.Update.MODIFY
                    )
            return
        raise ControlPlaneError(f"unknown journal entity type: {entity_type!r}")

    def _device_states(self, journal: TransactionJournal) -> list[str]:
        result: list[str] = []
        for operation in journal.operations:
            result.append(self._device_state(journal.switch, operation))
        return result

    def _device_state(self, switch: str, operation: dict[str, Any]) -> str:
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
        if spec is None and table is None:
            return None
        controller = self._controllers[switch]
        target = table or (spec.table if spec is not None else None)
        views = controller.read(target)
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
        if spec is None:
            return None
        controller = self._controllers[switch]
        for view in controller.read_action_profile_members(spec.action_profile):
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
        if spec is None:
            return None
        controller = self._controllers[switch]
        for view in controller.read_action_profile_groups(spec.action_profile):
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
        try:
            self._journal_store.save(journal)
        except Exception as exc:
            logger.exception("cannot save journal %s", journal.request_id)
            raise ControlPlaneError(f"cannot save journal: {exc}") from exc
