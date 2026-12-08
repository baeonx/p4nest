"""``SwitchSession`` 只通过 ``ControlChannel`` 契约访问交换机。"""

from __future__ import annotations

import pytest

from p4nest.control.switch import SwitchSession
from p4nest.model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    TableEntrySpec,
    TableUpdate,
)


class FakeChannel:
    """记录契约调用，不连接任何后端。"""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def write_batch(self, updates) -> None:
        self.calls.append(("write_batch", list(updates)))

    def delete(self, entry) -> None:
        self.calls.append(("delete", entry))

    def read(self, table=None):
        self.calls.append(("read", table))
        return []

    def write_member(self, member) -> None:
        self.calls.append(("write_member", member))

    def delete_member(self, member) -> None:
        self.calls.append(("delete_member", member))

    def write_group(self, group) -> None:
        self.calls.append(("write_group", group))

    def delete_group(self, group) -> None:
        self.calls.append(("delete_group", group))

    def read_members(self, action_profile=None):
        self.calls.append(("read_members", action_profile))
        return []

    def read_groups(self, action_profile=None):
        self.calls.append(("read_groups", action_profile))
        return []

    def packet_out(self, payload, metadata) -> None:
        self.calls.append(("packet_out", payload, metadata))


def make_session() -> tuple[SwitchSession, FakeChannel]:
    channel = FakeChannel()
    return SwitchSession("s1", channel), channel


def test_insert_sends_insert_update():
    session, channel = make_session()
    entry = TableEntrySpec(table="ipv4_lpm")

    session.insert(entry)

    assert channel.calls == [("write_batch", [TableUpdate.insert(entry)])]


def test_modify_sends_modify_update():
    session, channel = make_session()
    entry = TableEntrySpec(table="ipv4_lpm")

    session.modify(entry)

    assert channel.calls == [("write_batch", [TableUpdate.modify(entry)])]


def test_delete_uses_channel_delete():
    session, channel = make_session()
    entry = TableEntrySpec(table="ipv4_lpm")

    session.delete(entry)

    assert channel.calls == [("delete", entry)]


def test_set_default_sends_default_modify():
    session, channel = make_session()

    session.set_default("ipv4_lpm", "drop", {"reason": 1})

    kind, updates = channel.calls[0]
    assert kind == "write_batch"
    assert updates[0].kind == "modify"
    assert updates[0].entry.table == "ipv4_lpm"
    assert updates[0].entry.action == "drop"
    assert updates[0].entry.params == {"reason": 1}
    assert updates[0].entry.default_action is True


def test_apply_forwards_all_updates():
    session, channel = make_session()
    updates = [
        TableUpdate.insert(TableEntrySpec(table="t")),
        TableUpdate.delete(TableEntrySpec(table="t")),
    ]

    session.apply(updates)

    assert channel.calls == [("write_batch", updates)]


def test_read_forwards_table_filter():
    session, channel = make_session()

    assert session.read("ipv4_lpm") == []
    assert channel.calls == [("read", "ipv4_lpm")]


def test_member_insert_and_modify_use_write_member():
    session, channel = make_session()
    member = ActionProfileMemberSpec(
        action_profile="ecmp",
        member_id=1,
        action="forward",
    )

    session.insert_member(member)
    session.modify_member(member)

    assert channel.calls == [
        ("write_member", member),
        ("write_member", member),
    ]


def test_member_delete_uses_delete_member():
    session, channel = make_session()
    member = ActionProfileMemberSpec(
        action_profile="ecmp",
        member_id=1,
        action="forward",
    )

    session.delete_member(member)

    assert channel.calls == [("delete_member", member)]


def test_member_read_forwards_profile():
    session, channel = make_session()

    assert session.read_members("ecmp") == []
    assert channel.calls == [("read_members", "ecmp")]


def test_group_insert_and_modify_use_write_group():
    session, channel = make_session()
    group = ActionProfileGroupSpec(action_profile="ecmp", group_id=10)

    session.insert_group(group)
    session.modify_group(group)

    assert channel.calls == [
        ("write_group", group),
        ("write_group", group),
    ]


def test_group_delete_uses_delete_group():
    session, channel = make_session()
    group = ActionProfileGroupSpec(action_profile="ecmp", group_id=10)

    session.delete_group(group)

    assert channel.calls == [("delete_group", group)]


def test_group_read_forwards_profile():
    session, channel = make_session()

    assert session.read_groups("ecmp") == []
    assert channel.calls == [("read_groups", "ecmp")]


def test_packet_out_forwards_payload_and_metadata():
    session, channel = make_session()

    session.packet_out(b"\x01\x02", {1: b"\x03"})

    assert channel.calls == [("packet_out", b"\x01\x02", {1: b"\x03"})]


def test_packet_out_defaults_metadata_to_empty_mapping():
    session, channel = make_session()

    session.packet_out(b"\x01")

    assert channel.calls == [("packet_out", b"\x01", {})]


def test_empty_switch_name_is_rejected():
    with pytest.raises(ValueError, match="switch name"):
        SwitchSession("", FakeChannel())
