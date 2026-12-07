"""控制面适配器：把通道调用翻译成控制器调用。"""

from __future__ import annotations

import pytest

from p4nest.contracts.compiler import PipelineArtifacts
from p4nest.contracts.errors import ControlPlaneError, UnsupportedOperation
from p4nest.model.runtime import ControlEndpoint
from p4nest.model.table import ActionProfileMemberSpec, TableEntrySpec, TableUpdate
from p4nest.plugins.mininet_bmv2.controlplane import Bmv2Channel, Bmv2ControlPlane


class FakeController:
    """记录调用并模拟连接状态。"""

    def __init__(self, *, name, address, device_id, request_dump=None) -> None:
        self.name = name
        self.address = address
        self.device_id = device_id
        self.request_dump = request_dump
        self.connected = False
        self.calls = []

    def connect(self) -> None:
        self.connected = True
        self.calls.append("connect")

    def disconnect(self) -> None:
        self.connected = False
        self.calls.append("disconnect")

    def install_pipeline(self, p4info, bmv2_json) -> None:
        self.calls.append(("install", p4info, bmv2_json))

    def write(self, entry) -> None:
        self.calls.append(("write", entry))

    def delete(self, entry) -> None:
        self.calls.append(("delete", entry))

    def write_batch(self, updates) -> None:
        self.calls.append(("write_batch", updates))

    def read(self, table=None):
        self.calls.append(("read", table))
        return []


def endpoint() -> ControlEndpoint:
    return ControlEndpoint(
        switch="s1",
        kind="p4runtime-grpc",
        address="127.0.0.1:50051",
        device_id=0,
    )


def artifacts(tmp_path) -> PipelineArtifacts:
    return PipelineArtifacts(
        kind="bmv2",
        primary=tmp_path / "main.json",
        p4info=tmp_path / "main.p4info.txtpb",
        auxiliary={},
        fingerprint="fp",
    )


def make_channel(tmp_path, controllers):
    def factory(**kwargs):
        controller = FakeController(**kwargs)
        controllers.append(controller)
        return controller

    return Bmv2Channel(endpoint(), controller_factory=factory)


def test_channel_connects_and_reports_connected(tmp_path):
    controllers = []
    channel = make_channel(tmp_path, controllers)

    channel.connect()

    assert channel.connected is True
    assert controllers[0].calls == ["connect"]


def test_channel_close_is_idempotent(tmp_path):
    controllers = []
    channel = make_channel(tmp_path, controllers)
    channel.connect()

    channel.close()
    channel.close()

    assert controllers[0].calls == ["connect", "disconnect"]


def test_channel_installs_pipeline_with_both_paths(tmp_path):
    controllers = []
    channel = make_channel(tmp_path, controllers)
    channel.connect()

    channel.install_pipeline(artifacts(tmp_path))

    _, p4info, primary = controllers[0].calls[-1]
    assert p4info == tmp_path / "main.p4info.txtpb"
    assert primary == tmp_path / "main.json"


def test_channel_rejects_pipeline_without_p4info(tmp_path):
    controllers = []
    channel = make_channel(tmp_path, controllers)
    pipeline = PipelineArtifacts(
        kind="bmv2",
        primary=tmp_path / "main.json",
        p4info=None,
        auxiliary={},
        fingerprint="fp",
    )

    with pytest.raises(ControlPlaneError, match="no p4info"):
        channel.install_pipeline(pipeline)


def test_channel_delegates_table_operations(tmp_path):
    controllers = []
    channel = make_channel(tmp_path, controllers)
    entry = TableEntrySpec(table="ipv4_lpm")

    channel.write(entry)
    channel.delete(entry)
    channel.write_batch([TableUpdate.insert(entry)])
    channel.read("ipv4_lpm")

    assert controllers[0].calls == [
        ("write", entry),
        ("delete", entry),
        ("write_batch", [TableUpdate.insert(entry)]),
        ("read", "ipv4_lpm"),
    ]


def test_channel_rejects_member_upsert(tmp_path):
    controllers = []
    channel = make_channel(tmp_path, controllers)
    member = ActionProfileMemberSpec(
        action_profile="ecmp",
        member_id=1,
        action="forward",
    )

    with pytest.raises(UnsupportedOperation, match="member upsert"):
        channel.write_member(member)


def test_controlplane_open_builds_request_dump_from_log_dir(tmp_path):
    controllers = []
    plane = Bmv2ControlPlane(controller_factory=lambda **kwargs: _record(kwargs, controllers))

    channel = plane.open(endpoint(), {"log_dir": str(tmp_path)})
    channel.connect()

    assert controllers[0].request_dump == tmp_path / "s1" / "requests.txt"


def _record(kwargs, controllers):
    controller = FakeController(**kwargs)
    controllers.append(controller)
    return controller
