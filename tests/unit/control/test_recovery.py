"""``RecoveryManager`` 通过 ``ControlChannel`` 回滚未完成事务。"""

from __future__ import annotations

from p4nest.control.journal import JournalStore, TransactionJournal
from p4nest.control.recovery import RecoveryManager
from p4nest.flows.records import entry_to_dict, member_to_dict
from p4nest.flows.store import FlowStore
from p4nest.model.table import (
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    TableEntrySpec,
    TableEntryView,
)


class FakeChannel:
    """只实现恢复路径需要的方法。"""

    def __init__(self) -> None:
        self.entries: list[TableEntrySpec] = []
        self.members: list[ActionProfileMemberSpec] = []
        self.calls: list[tuple] = []

    def write_batch(self, updates) -> None:
        self.calls.append(("write_batch", list(updates)))
        for update in updates:
            if update.kind == "delete":
                self.entries = [
                    entry
                    for entry in self.entries
                    if entry.table != update.entry.table
                ]
            else:
                self.entries.append(update.entry)

    def read(self, table=None):
        return [
            TableEntryView(
                table=entry.table,
                match=dict(entry.match),
                action=entry.action or "",
                params=dict(entry.params),
                priority=entry.priority,
                default=entry.default_action,
                action_profile_member_id=entry.action_profile_member_id,
                action_profile_group_id=entry.action_profile_group_id,
            )
            for entry in self.entries
            if table is None or entry.table == table
        ]

    def write_member(self, member) -> None:
        self.calls.append(("write_member", member))
        self.members.append(member)

    def delete_member(self, member) -> None:
        self.calls.append(("delete_member", member))
        self.members = [
            current
            for current in self.members
            if (current.action_profile, current.member_id)
            != (member.action_profile, member.member_id)
        ]

    def read_members(self, action_profile=None):
        return [
            ActionProfileMemberView(
                action_profile=member.action_profile,
                member_id=member.member_id,
                action=member.action,
                params=dict(member.params),
            )
            for member in self.members
            if action_profile is None or member.action_profile == action_profile
        ]

    def read_groups(self, action_profile=None):
        return []


def make_manager(tmp_path, channel):
    return RecoveryManager(
        {"s1": channel},
        FlowStore(tmp_path / "flows.json", log_dir=tmp_path / "logs"),
        JournalStore(tmp_path / "logs"),
    )


def make_journal(tmp_path, operation):
    journal = TransactionJournal(
        request_id="r1",
        switch="s1",
        operations=[operation],
    )
    store = JournalStore(tmp_path / "logs")
    store.create(journal)
    journal.set_step("device_write_started", True)
    journal.tx_state = "PARTIALLY_COMMITTED"
    store.save(journal)
    return journal


def test_recover_rolls_back_table_entry_when_flows_are_old(tmp_path):
    channel = FakeChannel()
    entry = TableEntrySpec(table="ipv4_lpm", match={"ipv4_dst": 1}, action="drop")
    channel.entries.append(entry)
    journal = make_journal(
        tmp_path,
        {
            "entity_type": "table",
            "operation": "insert",
            "old": None,
            "new": entry_to_dict(entry),
        },
    )
    manager = make_manager(tmp_path, channel)

    manager.recover(journal)

    assert channel.entries == []
    assert any(
        call[0] == "write_batch"
        and call[1][0].kind == "delete"
        for call in channel.calls
    )
    assert JournalStore(tmp_path / "logs").list() == []


def test_recover_rolls_back_member_when_flows_are_old(tmp_path):
    channel = FakeChannel()
    member = ActionProfileMemberSpec(
        action_profile="ecmp",
        member_id=1,
        action="forward",
    )
    channel.members.append(member)
    journal = make_journal(
        tmp_path,
        {
            "entity_type": "member",
            "operation": "insert",
            "old": None,
            "new": member_to_dict(member),
        },
    )
    manager = make_manager(tmp_path, channel)

    manager.recover(journal)

    assert channel.members == []
    assert any(call[0] == "delete_member" for call in channel.calls)
    assert JournalStore(tmp_path / "logs").list() == []
