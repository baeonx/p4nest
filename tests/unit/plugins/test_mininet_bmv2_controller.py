"""``Bmv2Controller`` 的请求构造与错误翻译表征测试。"""

from __future__ import annotations

import queue
from pathlib import Path
from typing import Any

import grpc
import pytest
from google.protobuf import text_format
from p4.config.v1 import p4info_pb2
from p4.v1 import p4runtime_pb2 as p4runtime

from p4nest.model.errors import ControlPlaneError
from p4nest.model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    GroupMember,
    TableEntrySpec,
    TableUpdate,
)
from p4nest.plugins.mininet_bmv2.controller import Bmv2Controller
from p4nest.plugins.mininet_bmv2.p4info import P4InfoHelper

P4INFO_TEXT = """
tables {
  preamble { id: 1 name: "ipv4_lpm" }
  match_fields { id: 1 name: "ipv4_dst" bitwidth: 32 match_type: LPM }
  action_refs { id: 10 }
}
tables {
  preamble { id: 2 name: "exact" }
  match_fields { id: 1 name: "dst" bitwidth: 8 match_type: EXACT }
  action_refs { id: 10 }
}
action_profiles {
  preamble { id: 20 name: "ecmp" }
  table_ids: 4
  size: 64
}
actions {
  preamble { id: 10 name: "forward" }
  params { id: 1 name: "port" bitwidth: 9 }
}
"""


def p4info() -> P4InfoHelper:
    """构造测试用 P4Info 查询器。"""
    info = p4info_pb2.P4Info()
    text_format.Merge(P4INFO_TEXT, info)
    return P4InfoHelper(info)


class FakeRpcError(grpc.RpcError):
    """带 code/details 的 RPC 错误。"""

    def code(self) -> grpc.StatusCode:
        """返回错误码。"""
        return grpc.StatusCode.UNAVAILABLE

    def details(self) -> str:
        """返回错误详情。"""
        return "boom"


class FakeStub:
    """记录请求并返回预设响应的 P4Runtime stub。"""

    def __init__(self) -> None:
        """初始化空请求记录。"""
        self.pipeline_requests: list[p4runtime.SetForwardingPipelineConfigRequest] = []
        self.write_requests: list[p4runtime.WriteRequest] = []
        self.read_requests: list[p4runtime.ReadRequest] = []
        self.read_responses: list[p4runtime.ReadResponse] = []
        self.pipeline_error: Exception | None = None
        self.write_error: Exception | None = None
        self.read_error: Exception | None = None

    def SetForwardingPipelineConfig(self, request: Any, timeout: float | None = None) -> None:
        """记录 pipeline 请求。"""
        if self.pipeline_error is not None:
            raise self.pipeline_error
        self.pipeline_requests.append(request)

    def Write(self, request: Any, timeout: float | None = None) -> None:
        """记录写请求。"""
        if self.write_error is not None:
            raise self.write_error
        self.write_requests.append(request)

    def Read(self, request: Any, timeout: float | None = None) -> Any:
        """记录读请求并返回预设响应。"""
        if self.read_error is not None:
            raise self.read_error
        self.read_requests.append(request)
        return self.read_responses


def make_controller(stub: FakeStub | None = None) -> Bmv2Controller:
    """构造已连接并使用 fake stub 的控制器。"""
    controller = Bmv2Controller(
        "s1",
        "127.0.0.1:50051",
        3,
    )
    controller._session._connected = True
    controller._session._stub = stub if stub is not None else FakeStub()
    controller._p4info = p4info()
    return controller


def write_p4info(tmp_path: Path) -> Path:
    """把测试 P4Info 写入临时文件。"""
    path = tmp_path / "main.p4info.txtpb"
    path.write_text(P4INFO_TEXT, encoding="utf-8")
    return path


def test_install_pipeline_builds_config_and_caches_helper(tmp_path):
    stub = FakeStub()
    controller = make_controller(stub)
    p4info_path = write_p4info(tmp_path)
    json_path = tmp_path / "main.json"
    json_path.write_bytes(b'{"program":"main"}')

    controller.install_pipeline(p4info_path, json_path)

    request = stub.pipeline_requests[0]
    assert request.device_id == 3
    assert request.action == p4runtime.SetForwardingPipelineConfigRequest.VERIFY_AND_COMMIT
    assert request.config.p4_device_config == b'{"program":"main"}'
    assert request.config.p4info.tables[0].preamble.name == "ipv4_lpm"
    assert controller.p4info.table("ipv4_lpm").preamble.id == 1


def test_install_pipeline_rejects_empty_device_config(tmp_path):
    controller = make_controller(FakeStub())
    p4info_path = write_p4info(tmp_path)
    json_path = tmp_path / "main.json"
    json_path.write_bytes(b"")

    with pytest.raises(ControlPlaneError, match="BMv2 JSON is empty"):
        controller.install_pipeline(p4info_path, json_path)


def test_install_pipeline_translates_p4info_parse_error(tmp_path):
    controller = make_controller(FakeStub())
    p4info_path = tmp_path / "broken.p4info"
    p4info_path.write_text("not a p4info", encoding="utf-8")
    json_path = tmp_path / "main.json"
    json_path.write_bytes(b'{"program":"main"}')

    with pytest.raises(ControlPlaneError, match="cannot parse P4Info"):
        controller.install_pipeline(p4info_path, json_path)


def test_write_default_action_uses_modify():
    stub = FakeStub()
    controller = make_controller(stub)

    controller.write(
        TableEntrySpec(
            table="ipv4_lpm",
            action="forward",
            params={"port": 1},
            default_action=True,
        )
    )

    request = stub.write_requests[0]
    assert request.device_id == 3
    assert request.updates[0].type == p4runtime.Update.MODIFY
    entry = request.updates[0].entity.table_entry
    assert entry.table_id == 1
    assert entry.is_default_action is True


def test_write_batch_keeps_update_types_without_rollback():
    stub = FakeStub()
    controller = make_controller(stub)
    insert = TableEntrySpec(
        table="exact",
        match={"dst": 1},
        action="forward",
        params={"port": 1},
    )
    modify = TableEntrySpec(
        table="exact",
        match={"dst": 2},
        action="forward",
        params={"port": 2},
    )
    delete = TableEntrySpec(
        table="exact",
        match={"dst": 3},
        action="forward",
        params={"port": 3},
    )

    controller.write_batch(
        [
            TableUpdate.insert(insert),
            TableUpdate.modify(modify),
            TableUpdate.delete(delete),
        ]
    )

    request = stub.write_requests[0]
    assert [update.type for update in request.updates] == [
        p4runtime.Update.INSERT,
        p4runtime.Update.MODIFY,
        p4runtime.Update.DELETE,
    ]
    assert request.atomicity == p4runtime.WriteRequest.CONTINUE_ON_ERROR


def test_read_table_returns_views_and_skips_other_entities():
    stub = FakeStub()
    response = p4runtime.ReadResponse()
    table_entity = response.entities.add()
    table_entity.table_entry.table_id = 1
    other_entity = response.entities.add()
    other_entity.action_profile_member.action_profile_id = 20
    stub.read_responses = [response]
    controller = make_controller(stub)

    views = controller.read("ipv4_lpm")

    assert [view.table for view in views] == ["ipv4_lpm"]
    assert len(stub.read_requests[0].entities) == 1
    assert stub.read_requests[0].entities[0].table_entry.table_id == 1


def test_read_all_tables_requests_every_definition():
    stub = FakeStub()
    controller = make_controller(stub)

    controller.read()

    table_ids = [
        entity.table_entry.table_id for entity in stub.read_requests[0].entities
    ]
    assert table_ids == [1, 2]


def test_read_action_profile_members_maps_views():
    stub = FakeStub()
    response = p4runtime.ReadResponse()
    entity = response.entities.add()
    entity.action_profile_member.action_profile_id = 20
    entity.action_profile_member.member_id = 5
    entity.action_profile_member.action.action_id = 10
    stub.read_responses = [response]
    controller = make_controller(stub)

    views = controller.read_action_profile_members("ecmp")

    assert [(view.action_profile, view.member_id) for view in views] == [
        ("ecmp", 5)
    ]
    assert (
        stub.read_requests[0].entities[0].action_profile_member.action_profile_id
        == 20
    )


def test_read_action_profile_groups_maps_views():
    stub = FakeStub()
    response = p4runtime.ReadResponse()
    entity = response.entities.add()
    entity.action_profile_group.action_profile_id = 20
    entity.action_profile_group.group_id = 7
    member = entity.action_profile_group.members.add()
    member.member_id = 5
    member.weight = 2
    entity.action_profile_group.max_size = 8
    stub.read_responses = [response]
    controller = make_controller(stub)

    views = controller.read_action_profile_groups("ecmp")

    assert len(views) == 1
    assert views[0].group_id == 7
    assert views[0].members == (GroupMember(member_id=5, weight=2),)
    assert views[0].max_size == 8


def test_write_member_upserts_existing_member():
    stub = FakeStub()
    response = p4runtime.ReadResponse()
    entity = response.entities.add()
    entity.action_profile_member.action_profile_id = 20
    entity.action_profile_member.member_id = 5
    entity.action_profile_member.action.action_id = 10
    stub.read_responses = [response]
    controller = make_controller(stub)

    controller.write_member(
        ActionProfileMemberSpec(
            action_profile="ecmp",
            member_id=5,
            action="forward",
            params={"port": 1},
        )
    )

    assert stub.write_requests[0].updates[0].type == p4runtime.Update.MODIFY


def test_delete_member_sends_only_identity_fields():
    stub = FakeStub()
    controller = make_controller(stub)

    controller.delete_member(
        ActionProfileMemberSpec(
            action_profile="ecmp",
            member_id=5,
            action="forward",
            params={"port": 1},
        )
    )

    update = stub.write_requests[0].updates[0]
    assert update.type == p4runtime.Update.DELETE
    assert update.entity.WhichOneof("entity") == "action_profile_member"
    assert update.entity.action_profile_member.action_profile_id == 20
    assert update.entity.action_profile_member.member_id == 5


def test_delete_group_keeps_max_size_identity():
    stub = FakeStub()
    controller = make_controller(stub)

    controller.delete_group(
        ActionProfileGroupSpec(
            action_profile="ecmp",
            group_id=7,
            members=(GroupMember(member_id=5, weight=1),),
            max_size=8,
        )
    )

    update = stub.write_requests[0].updates[0]
    assert update.type == p4runtime.Update.DELETE
    assert update.entity.WhichOneof("entity") == "action_profile_group"
    assert update.entity.action_profile_group.action_profile_id == 20
    assert update.entity.action_profile_group.group_id == 7
    assert update.entity.action_profile_group.max_size == 8


def test_write_group_inserts_when_missing():
    stub = FakeStub()
    controller = make_controller(stub)

    controller.write_group(
        ActionProfileGroupSpec(
            action_profile="ecmp",
            group_id=7,
            members=(GroupMember(member_id=5, weight=1),),
        )
    )

    assert stub.write_requests[0].updates[0].type == p4runtime.Update.INSERT


@pytest.mark.parametrize(
    ("operation", "method", "message"),
    [
        (
            "pipeline",
            lambda controller, tmp_path: controller.install_pipeline(
                write_p4info(tmp_path), tmp_path / "missing.json"
            ),
            "cannot read BMv2 JSON",
        ),
        (
            "read",
            lambda controller, tmp_path: controller.read(),
            "table read failed: UNAVAILABLE: boom",
        ),
        (
            "write",
            lambda controller, tmp_path: controller.write(
                TableEntrySpec(
                    table="exact",
                    match={"dst": 1},
                    action="forward",
                    params={"port": 1},
                )
            ),
            "table write failed: UNAVAILABLE: boom",
        ),
    ],
)
def test_errors_are_translated_with_context(operation, method, message, tmp_path):
    stub = FakeStub()
    if operation == "pipeline":
        stub.pipeline_error = FakeRpcError()
    elif operation == "read":
        stub.read_error = FakeRpcError()
    else:
        stub.write_error = FakeRpcError()
    controller = make_controller(stub)

    with pytest.raises(ControlPlaneError, match=message):
        method(controller, tmp_path)


def test_send_packet_records_stream_request():
    controller = make_controller()
    controller._session._requests = queue.Queue()

    controller.send_packet(b"\x01\x02", metadata={7: b"\x03"})

    request = controller._session._requests.get_nowait()
    assert request.packet.payload == b"\x01\x02"
    assert request.packet.metadata[0].metadata_id == 7
    assert request.packet.metadata[0].value == b"\x03"


def test_disconnect_clears_cached_p4info():
    controller = make_controller()

    controller.disconnect()

    with pytest.raises(ControlPlaneError, match="pipeline is not installed"):
        _ = controller.p4info


def test_connect_failure_clears_cached_p4info(monkeypatch):
    controller = make_controller()

    def fail() -> None:
        """模拟连接失败。"""
        raise ControlPlaneError("connect failed")

    monkeypatch.setattr(controller._session, "connect", fail)

    with pytest.raises(ControlPlaneError, match="connect failed"):
        controller.connect()

    with pytest.raises(ControlPlaneError, match="pipeline is not installed"):
        _ = controller.p4info


def test_disconnected_controller_rejects_writes():
    controller = Bmv2Controller("s1", "127.0.0.1:50051", 0)

    with pytest.raises(ControlPlaneError, match="not connected"):
        controller.write(
            TableEntrySpec(
                table="exact",
                match={"dst": 1},
                action="forward",
                params={"port": 1},
            )
        )
