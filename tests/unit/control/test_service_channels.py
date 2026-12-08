"""``ControlService`` 的 action profile 与 packet-out 路径。"""

from __future__ import annotations

import json

from p4nest.control.protocol import ControlRequest
from p4nest.control.service import ControlService
from p4nest.model.table import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    TableEntrySpec,
    TableEntryView,
)


class FakeChannel:
    """内存通道，实现 ``ControlChannel`` 的服务端所需方法。"""

    def __init__(self) -> None:
        self.entries: list[TableEntrySpec] = []
        self.members: list[ActionProfileMemberSpec] = []
        self.groups: list[ActionProfileGroupSpec] = []
        self.calls: list[tuple] = []

    def write_batch(self, updates) -> None:
        self.calls.append(("write_batch", list(updates)))
        for update in updates:
            if update.kind == "delete":
                self.entries = [
                    entry
                    for entry in self.entries
                    if not _same_entry(entry, update.entry)
                ]
            elif update.kind == "insert":
                self.entries.append(update.entry)
            else:
                self.entries = [
                    entry
                    for entry in self.entries
                    if not _same_entry(entry, update.entry)
                ]
                self.entries.append(update.entry)

    def delete(self, entry) -> None:
        self.calls.append(("delete", entry))
        self.entries = [
            current for current in self.entries if not _same_entry(current, entry)
        ]

    def read(self, table=None):
        self.calls.append(("read", table))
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
        self.members = [
            current
            for current in self.members
            if (current.action_profile, current.member_id)
            != (member.action_profile, member.member_id)
        ]
        self.members.append(member)

    def delete_member(self, member) -> None:
        self.calls.append(("delete_member", member))
        self.members = [
            current
            for current in self.members
            if (current.action_profile, current.member_id)
            != (member.action_profile, member.member_id)
        ]

    def write_group(self, group) -> None:
        self.calls.append(("write_group", group))
        self.groups = [
            current
            for current in self.groups
            if (current.action_profile, current.group_id)
            != (group.action_profile, group.group_id)
        ]
        self.groups.append(group)

    def delete_group(self, group) -> None:
        self.calls.append(("delete_group", group))
        self.groups = [
            current
            for current in self.groups
            if (current.action_profile, current.group_id)
            != (group.action_profile, group.group_id)
        ]

    def read_members(self, action_profile=None):
        self.calls.append(("read_members", action_profile))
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
        self.calls.append(("read_groups", action_profile))
        return [
            ActionProfileGroupView(
                action_profile=group.action_profile,
                group_id=group.group_id,
                members=group.members,
                max_size=group.max_size,
            )
            for group in self.groups
            if action_profile is None or group.action_profile == action_profile
        ]

    def packet_out(self, payload, metadata) -> None:
        self.calls.append(("packet_out", payload, metadata))


def _same_entry(left: TableEntrySpec, right: TableEntrySpec) -> bool:
    return (
        left.table,
        dict(left.match),
        left.priority,
        left.default_action,
    ) == (
        right.table,
        dict(right.match),
        right.priority,
        right.default_action,
    )


def make_service(tmp_path, channel: FakeChannel) -> ControlService:
    return ControlService(
        {"s1": channel},
        flows_path=tmp_path / "flows.json",
        log_dir=tmp_path / "logs",
    )


def member_record(member_id: int = 1) -> dict[str, object]:
    return {
        "type": "member",
        "action_profile": "ecmp",
        "member_id": member_id,
        "action": "forward",
        "params": {"port": 1},
    }


def group_record(group_id: int = 10) -> dict[str, object]:
    return {
        "type": "group",
        "action_profile": "ecmp",
        "group_id": group_id,
        "members": [1],
    }


def test_member_insert_writes_channel_and_persists_flows(tmp_path):
    channel = FakeChannel()
    service = make_service(tmp_path, channel)

    response = service.execute(
        ControlRequest(
            request_id="m1",
            op="member_insert",
            switch="s1",
            payload={"member": member_record()},
        )
    )

    assert response.ok is True
    assert channel.members == [
        ActionProfileMemberSpec(
            action_profile="ecmp",
            member_id=1,
            action="forward",
            params={"port": 1},
        )
    ]
    flows = json.loads((tmp_path / "flows.json").read_text(encoding="utf-8"))
    assert flows["s1"][0]["type"] == "member"


def test_member_delete_calls_delete_member_and_removes_flows(tmp_path):
    channel = FakeChannel()
    channel.members.append(
        ActionProfileMemberSpec(
            action_profile="ecmp",
            member_id=1,
            action="forward",
        )
    )
    service = make_service(tmp_path, channel)
    service.execute(
        ControlRequest(
            request_id="m1",
            op="member_insert",
            switch="s1",
            payload={"member": member_record()},
        )
    )

    response = service.execute(
        ControlRequest(
            request_id="m2",
            op="member_delete",
            switch="s1",
            payload={"member": member_record()},
        )
    )

    assert response.ok is True
    assert channel.members == []
    deleted = [
        call[1] for call in channel.calls if call[0] == "delete_member"
    ]
    assert [member.member_id for member in deleted] == [1]
    flows = json.loads((tmp_path / "flows.json").read_text(encoding="utf-8"))
    assert flows["s1"] == []


def test_group_insert_writes_channel_and_persists_flows(tmp_path):
    channel = FakeChannel()
    service = make_service(tmp_path, channel)
    service.execute(
        ControlRequest(
            request_id="m1",
            op="member_insert",
            switch="s1",
            payload={"member": member_record()},
        )
    )

    response = service.execute(
        ControlRequest(
            request_id="g1",
            op="group_insert",
            switch="s1",
            payload={"group": group_record()},
        )
    )

    assert response.ok is True
    assert [group.group_id for group in channel.groups] == [10]
    flows = json.loads((tmp_path / "flows.json").read_text(encoding="utf-8"))
    assert [record["type"] for record in flows["s1"]] == ["member", "group"]


def test_group_delete_calls_delete_group(tmp_path):
    channel = FakeChannel()
    channel.members.append(
        ActionProfileMemberSpec(
            action_profile="ecmp",
            member_id=1,
            action="forward",
        )
    )
    channel.groups.append(
        ActionProfileGroupSpec(action_profile="ecmp", group_id=10)
    )
    service = make_service(tmp_path, channel)

    response = service.execute(
        ControlRequest(
            request_id="g1",
            op="group_delete",
            switch="s1",
            payload={"group": group_record()},
        )
    )

    assert response.ok is True
    assert channel.groups == []
    assert any(call[0] == "delete_group" for call in channel.calls)


def test_packet_out_delegates_to_channel(tmp_path):
    channel = FakeChannel()
    service = make_service(tmp_path, channel)

    response = service.execute(
        ControlRequest(
            request_id="p1",
            op="packet_out",
            switch="s1",
            payload={"payload_b64": "AQI=", "metadata": {"1": "Aw=="}},
        )
    )

    assert response.ok is True
    assert response.result == {"switch": "s1", "bytes": 2}
    assert channel.calls == [("packet_out", b"\x01\x02", {1: b"\x03"})]
