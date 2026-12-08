"""fake 控制面：内存表项、action profile 与 packet-out。"""

from __future__ import annotations

from p4nest.contracts.compiler import PipelineArtifacts
from p4nest.contracts.controlplane import ControlChannel, ControlPlane
from p4nest.model.runtime import ControlEndpoint
from p4nest.model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    TableEntrySpec,
    TableUpdate,
)
from p4nest.plugins.fake.controlplane import FakeChannel, FakeControlPlane


def endpoint() -> ControlEndpoint:
    return ControlEndpoint(
        switch="s1",
        kind="fake",
        address="fake://s1",
        device_id=0,
    )


def entry() -> TableEntrySpec:
    return TableEntrySpec(
        table="ipv4_lpm",
        match={"ipv4_dst": "10.0.0.0/24"},
        action="forward",
        params={"port": 1},
        priority=10,
    )


def member() -> ActionProfileMemberSpec:
    return ActionProfileMemberSpec(
        action_profile="ecmp",
        member_id=1,
        action="forward",
        params={"port": 1},
    )


def group() -> ActionProfileGroupSpec:
    return ActionProfileGroupSpec(action_profile="ecmp", group_id=10)


def test_open_returns_a_disconnected_channel():
    plane = FakeControlPlane()
    channel = plane.open(endpoint(), {})

    assert isinstance(plane, ControlPlane)
    assert isinstance(channel, FakeChannel)
    assert isinstance(channel, ControlChannel)
    assert channel.endpoint == endpoint()
    assert channel.connected is False


def test_connect_and_close_are_idempotent():
    channel = FakeControlPlane().open(endpoint(), {})
    channel.connect()
    channel.connect()

    assert channel.connected is True
    channel.close()
    channel.close()
    assert channel.connected is False


def test_install_pipeline_records_artifacts(tmp_path):
    channel = FakeControlPlane().open(endpoint(), {})
    pipeline = PipelineArtifacts(
        kind="fake",
        primary=tmp_path / "main.json",
        p4info=tmp_path / "main.p4info.txtpb",
        auxiliary={},
        fingerprint="fp",
    )

    channel.install_pipeline(pipeline)

    assert channel.installed is pipeline


def test_write_batch_applies_insert_modify_delete():
    channel = FakeControlPlane().open(endpoint(), {})

    channel.write_batch([TableUpdate.insert(entry())])
    assert len(channel.read("ipv4_lpm")) == 1

    changed = TableEntrySpec(
        table="ipv4_lpm",
        match={"ipv4_dst": "10.0.0.0/24"},
        action="forward",
        params={"port": 2},
        priority=10,
    )
    channel.write_batch([TableUpdate.modify(changed)])
    views = channel.read("ipv4_lpm")
    assert views[0].params == {"port": 2}

    channel.write_batch([TableUpdate.delete(changed)])
    assert channel.read("ipv4_lpm") == []


def test_write_and_delete_are_upserts():
    channel = FakeControlPlane().open(endpoint(), {})

    channel.write(entry())
    channel.write(entry())
    assert len(channel.read()) == 1

    channel.delete(entry())
    assert channel.read() == []


def test_member_operations_round_trip():
    channel = FakeControlPlane().open(endpoint(), {})

    channel.write_member(member())
    assert [view.member_id for view in channel.read_members("ecmp")] == [1]

    channel.delete_member(member())
    assert channel.read_members("ecmp") == []


def test_group_operations_round_trip():
    channel = FakeControlPlane().open(endpoint(), {})

    channel.write_group(group())
    assert [view.group_id for view in channel.read_groups("ecmp")] == [10]

    channel.delete_group(group())
    assert channel.read_groups("ecmp") == []


def test_packet_out_records_payload_and_metadata():
    channel = FakeControlPlane().open(endpoint(), {})

    channel.packet_out(b"\x01\x02", {1: b"\x03"})

    assert channel.packets == [(b"\x01\x02", {1: b"\x03"})]


def test_check_returns_no_diagnostics():
    plane = FakeControlPlane()

    assert plane.check({"s1": endpoint()}, {}) == ()
