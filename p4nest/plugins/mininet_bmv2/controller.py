"""BMv2 控制器：mininet-bmv2 插件的 P4Runtime 客户端实现。

Responsibilities:
    - 通过 gRPC 传输安装 pipeline，并保存 P4Info。
    - 把 ``model.table`` DTO 编码成 P4Runtime 请求。
    - 读取表项与 action profile，并把后端错误翻译成契约错误。

Boundaries:
    - 连接、流与 arbitration 生命周期委托给 ``transport.GrpcSession``。
    - 不解析 ``flows.json``、不维护事务日志；这些属于核心服务。
    - 只在控制面工厂内部导入；模块导入会加载 gRPC 与 P4Runtime。

Thread safety:
    - 写操作由内部锁串行化；读操作依赖调用方串行化。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol, Self

import grpc
from p4.v1 import p4runtime_pb2 as p4runtime
from p4.v1 import p4runtime_pb2_grpc

from ...model.errors import ControlPlaneError
from ...model.runtime import ControlEndpoint
from .entries import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    TableEntrySpec,
    TableEntryView,
    TableUpdate,
    build_action_profile_group,
    build_action_profile_member,
    build_table_entry,
    view_from_action_profile_group,
    view_from_action_profile_member,
    view_from_table_entry,
)
from .p4info import P4InfoHelper
from .rpc_errors import rpc_error_text
from .transport import GrpcSession, election_id


class SwitchController(Protocol):
    """legacy 控制器需要的最小接口。"""

    def connect(self) -> None:
        """连接交换机。"""

    def disconnect(self) -> None:
        """断开连接；幂等。"""

    def install_pipeline(self, p4info: Path, bmv2_json: Path) -> None:
        """安装 P4Info 与后端 pipeline。"""

    def write(self, entry: TableEntrySpec) -> None:
        """插入或更新一条表项。"""

    def delete(self, entry: TableEntrySpec) -> None:
        """删除一条表项。"""

    def read(self, table: str | None = None) -> list[TableEntryView]:
        """读取表项视图。"""


class Bmv2Controller:
    """通过 gRPC 与一台 BMv2 交换机通信。"""
    def __init__(
        self,
        name: str,
        address: str,
        device_id: int,
        *,
        request_dump: Path | None = None,
        timeout: float = 10.0,
        election_id_high: int = 0,
        election_id_low: int = 1,
    ) -> None:
        """保存连接参数并初始化流、队列与锁。"""
        if not name:
            raise ControlPlaneError("controller name must not be empty")
        if not address:
            raise ControlPlaneError("controller address must not be empty")
        if device_id < 0:
            raise ControlPlaneError("device_id must be >= 0")
        if timeout <= 0:
            raise ControlPlaneError("timeout must be > 0")
        self.name = name
        self.address = address
        self.device_id = device_id
        self.request_dump = Path(request_dump) if request_dump is not None else None
        self.timeout = float(timeout)
        self.election_id_high = int(election_id_high)
        self.election_id_low = int(election_id_low)
        if self.election_id_high < 0 or self.election_id_low < 0:
            raise ControlPlaneError("election_id fields must be >= 0")

        self._session = GrpcSession(
            label=self._label(),
            address=self.address,
            device_id=self.device_id,
            request_dump=self.request_dump,
            timeout=self.timeout,
            election_id_high=self.election_id_high,
            election_id_low=self.election_id_low,
        )
        self._p4info: P4InfoHelper | None = None
        self._write_lock = threading.Lock()

    @property
    def connected(self) -> bool:
        """返回 gRPC 是否已连接。"""
        return self._session.connected

    @property
    def endpoint(self) -> ControlEndpoint:
        """返回该控制器绑定的控制端点。"""
        return ControlEndpoint(
            switch=self.name,
            kind="p4runtime-grpc",
            address=self.address,
            device_id=self.device_id,
        )

    @property
    def p4info(self) -> P4InfoHelper:
        """返回已安装的 P4Info；未安装时报错。"""
        if self._p4info is None:
            raise ControlPlaneError(
                f"{self._label()}: forwarding pipeline is not installed"
            )
        return self._p4info

    def _label(self) -> str:
        """返回日志用的交换机标识。"""
        return (
            f"{self.name} ({self.address}, device_id={self.device_id})"
        )

    def _new_write_request(self) -> p4runtime.WriteRequest:
        """构造带 device ID 与 election ID 的写请求。"""
        request = p4runtime.WriteRequest()
        request.device_id = self.device_id
        request.election_id.CopyFrom(
            election_id(self.election_id_high, self.election_id_low)
        )
        return request

    def _new_read_request(self) -> p4runtime.ReadRequest:
        """构造带 device ID 的读请求。"""
        request = p4runtime.ReadRequest()
        request.device_id = self.device_id
        return request

    @contextmanager
    def _rpc_errors(self, operation: str) -> Iterator[None]:
        """把 gRPC 错误翻译成带上下文的契约错误。"""
        try:
            yield
        except grpc.RpcError as exc:
            raise ControlPlaneError(
                f"{self._label()}: {operation}: {rpc_error_text(exc)}"
            ) from exc

    def connect(self) -> None:
        """连接交换机并完成 arbitration；已连接时返回。"""
        try:
            self._session.connect()
        except Exception:
            self._p4info = None
            raise

    def disconnect(self) -> None:
        """断开连接并清理资源；幂等。"""
        self._session.disconnect()
        self._p4info = None

    def install_pipeline(self, p4info: Path, bmv2_json: Path) -> None:
        """安装 P4Info 与 BMv2 JSON。"""
        stub = self._session.require_stub()
        device_config = self._load_device_config(bmv2_json)
        helper = self._load_pipeline_p4info(p4info)
        request = self._build_pipeline_config_request(helper, device_config)
        self._send_pipeline_config(stub, request)
        self._p4info = helper

    def _load_device_config(self, path: Path) -> bytes:
        """读取 BMv2 JSON，并把文件错误与空文件翻译成契约错误。"""
        path = Path(path)
        try:
            device_config = path.read_bytes()
        except OSError as exc:
            raise ControlPlaneError(
                f"{self._label()}: cannot read BMv2 JSON {path}: {exc}"
            ) from exc
        if not device_config:
            raise ControlPlaneError(
                f"{self._label()}: BMv2 JSON is empty: {path}"
            )
        return device_config

    def _load_pipeline_p4info(self, path: Path) -> P4InfoHelper:
        """解析 pipeline 使用的 P4Info 文件。"""
        return P4InfoHelper.from_file(Path(path))

    def _build_pipeline_config_request(
        self, helper: P4InfoHelper, device_config: bytes
    ) -> p4runtime.SetForwardingPipelineConfigRequest:
        """构造 pipeline 安装请求。"""
        request = p4runtime.SetForwardingPipelineConfigRequest()
        request.device_id = self.device_id
        request.election_id.CopyFrom(
            election_id(self.election_id_high, self.election_id_low)
        )
        request.action = (
            p4runtime.SetForwardingPipelineConfigRequest.VERIFY_AND_COMMIT
        )
        request.config.p4info.CopyFrom(helper.p4info)
        request.config.p4_device_config = device_config
        return request

    def _send_pipeline_config(
        self,
        stub: p4runtime_pb2_grpc.P4RuntimeStub,
        request: p4runtime.SetForwardingPipelineConfigRequest,
    ) -> None:
        """转储并发送 pipeline 请求；RPC 错误统一翻译。"""
        self._session.dump("SetForwardingPipelineConfig", request)
        with self._rpc_errors("install pipeline failed"):
            stub.SetForwardingPipelineConfig(request, timeout=self.timeout)

    def load_p4info(self, p4info: Path) -> None:
        """加载并保存 P4Info helper。"""
        self._session.require_connected()
        self._p4info = P4InfoHelper.from_file(Path(p4info))

    def _prepare_entry(
        self, entry: TableEntrySpec, *, for_delete: bool = False
    ) -> p4runtime.TableEntry:
        """把表项编码成 P4Runtime TableEntry。"""
        self._session.require_connected()
        return build_table_entry(entry, self.p4info, for_delete=for_delete)

    def _write_prepared(
        self, entry: p4runtime.TableEntry, update_type: int
    ) -> None:
        """发送单条写请求。"""
        self._write_prepared_batch([(entry, update_type)], rollback_on_error=False)

    def _write_prepared_batch(
        self,
        prepared: list[tuple[p4runtime.TableEntry, int]],
        *,
        rollback_on_error: bool = True,
    ) -> None:
        """发送一批写请求，可选择失败回滚。"""
        stub = self._session.require_stub()
        request = self._new_write_request()
        if rollback_on_error:
            request.atomicity = p4runtime.WriteRequest.ROLLBACK_ON_ERROR
        for entry, update_type in prepared:
            update = request.updates.add()
            update.type = update_type
            update.entity.table_entry.CopyFrom(entry)
        self._session.dump("WriteRequest", request)
        with self._rpc_errors("table write failed"):
            stub.Write(request, timeout=self.timeout)

    def write_batch(self, updates: Sequence[TableUpdate]) -> None:
        """按顺序应用一批表项更新。"""
        prepared: list[tuple[p4runtime.TableEntry, int]] = []
        for update in updates:
            if not isinstance(update, TableUpdate):
                raise ControlPlaneError("updates must contain TableUpdate objects")
            if update.kind == "delete":
                entry = self._prepare_entry(update.entry, for_delete=True)
                update_type = p4runtime.Update.DELETE
            elif update.kind == "modify":
                entry = self._prepare_entry(update.entry)
                update_type = p4runtime.Update.MODIFY
            else:
                entry = self._prepare_entry(update.entry)
                update_type = p4runtime.Update.INSERT
            prepared.append((entry, update_type))
        with self._write_lock:
            self._write_prepared_batch(prepared, rollback_on_error=False)

    def write_member(self, member: ActionProfileMemberSpec) -> None:
        """插入或更新一个 action profile member。

        对应 ``ControlChannel.write_member`` 的 upsert 语义：先读当前值，
        已存在则 MODIFY，否则 INSERT。
        """
        update_type = (
            p4runtime.Update.MODIFY
            if self._member_exists(member)
            else p4runtime.Update.INSERT
        )
        self.write_action_profile_member(member, update_type)

    def delete_member(self, member: ActionProfileMemberSpec) -> None:
        """删除一个 action profile member。"""
        self.write_action_profile_member(member, p4runtime.Update.DELETE)

    def write_group(self, group: ActionProfileGroupSpec) -> None:
        """插入或更新一个 action profile group。

        对应 ``ControlChannel.write_group`` 的 upsert 语义。
        """
        update_type = (
            p4runtime.Update.MODIFY
            if self._group_exists(group)
            else p4runtime.Update.INSERT
        )
        self.write_action_profile_group(group, update_type)

    def delete_group(self, group: ActionProfileGroupSpec) -> None:
        """删除一个 action profile group。"""
        self.write_action_profile_group(group, p4runtime.Update.DELETE)

    def packet_out(
        self,
        payload: bytes,
        metadata: Mapping[int, bytes] | None = None,
    ) -> None:
        """通过 packet-out 路径注入报文。"""
        self.send_packet(payload, metadata=metadata)

    def _member_exists(self, member: ActionProfileMemberSpec) -> bool:
        """返回设备上是否已存在同 ID 的 member。"""
        return any(
            view.member_id == member.member_id
            for view in self.read_action_profile_members(member.action_profile)
        )

    def _group_exists(self, group: ActionProfileGroupSpec) -> bool:
        """返回设备上是否已存在同 ID 的 group。"""
        return any(
            view.group_id == group.group_id
            for view in self.read_action_profile_groups(group.action_profile)
        )

    def _write_action_profile_entity(self, entity: Any, update_type: int) -> None:
        """发送 action profile 写请求。"""
        stub = self._session.require_stub()
        request = self._new_write_request()
        update = request.updates.add()
        update.type = update_type
        update.entity.CopyFrom(entity)
        self._session.dump("WriteRequest", request)
        with self._rpc_errors("table write failed"):
            stub.Write(request, timeout=self.timeout)

    @staticmethod
    def _action_profile_entity(
        message: Any,
        *,
        field: str,
        delete_fields: Sequence[str],
        for_delete: bool,
        conditional_fields: Sequence[str] = (),
    ) -> p4runtime.Entity:
        """构造 member/group 写实体；删除时只带标识字段。"""
        entity = p4runtime.Entity()
        target = getattr(entity, field)
        if not for_delete:
            target.CopyFrom(message)
            return entity
        for name in delete_fields:
            setattr(target, name, getattr(message, name))
        for name in conditional_fields:
            value = getattr(message, name)
            if value:
                setattr(target, name, value)
        return entity

    def write_action_profile_member(
        self, member: ActionProfileMemberSpec, update_type: int
    ) -> None:
        """插入、修改或删除 member。"""
        message = build_action_profile_member(member, self.p4info)
        entity = self._action_profile_entity(
            message,
            field="action_profile_member",
            delete_fields=("action_profile_id", "member_id"),
            for_delete=update_type == p4runtime.Update.DELETE,
        )
        self._write_action_profile_entity(entity, update_type)

    def write_action_profile_group(
        self, group: ActionProfileGroupSpec, update_type: int
    ) -> None:
        """插入、修改或删除 group。"""
        message = build_action_profile_group(group, self.p4info)
        entity = self._action_profile_entity(
            message,
            field="action_profile_group",
            delete_fields=("action_profile_id", "group_id"),
            conditional_fields=("max_size",),
            for_delete=update_type == p4runtime.Update.DELETE,
        )
        self._write_action_profile_entity(entity, update_type)

    def read_action_profile_members(
        self, action_profile: str | None = None
    ) -> list[ActionProfileMemberView]:
        """读取 member 视图。"""
        return self._read_action_profile(
            action_profile,
            entity_field="action_profile_member",
            id_field="member_id",
            operation="action profile member read failed",
            view_factory=view_from_action_profile_member,
        )

    def read_action_profile_groups(
        self, action_profile: str | None = None
    ) -> list[ActionProfileGroupView]:
        """读取 group 视图。"""
        return self._read_action_profile(
            action_profile,
            entity_field="action_profile_group",
            id_field="group_id",
            operation="action profile group read failed",
            view_factory=view_from_action_profile_group,
        )

    def _read_action_profile(
        self,
        action_profile: str | None,
        *,
        entity_field: str,
        id_field: str,
        operation: str,
        view_factory: Callable[[Any, P4InfoHelper], Any],
    ) -> list[Any]:
        """读取 action profile 实体，并用给定工厂映射成视图。"""
        stub = self._session.require_stub()
        helper = self.p4info
        profiles = (
            [helper.action_profile(action_profile)]
            if action_profile is not None
            else list(helper.action_profiles)
        )
        request = self._new_read_request()
        for profile in profiles:
            entity = request.entities.add()
            getattr(entity, entity_field).action_profile_id = profile.preamble.id
        views: dict[tuple[int, int], Any] = {}
        with self._rpc_errors(operation):
            for response in stub.Read(request, timeout=self.timeout):
                for entity in response.entities:
                    if entity.WhichOneof("entity") != entity_field:
                        continue
                    message = getattr(entity, entity_field)
                    key = (
                        message.action_profile_id,
                        getattr(message, id_field),
                    )
                    views[key] = view_factory(message, helper)
        return list(views.values())

    def read_members(
        self, action_profile: str | None = None
    ) -> list[ActionProfileMemberView]:
        """读取 member；``ControlChannel.read_members`` 的兼容别名。"""
        return self.read_action_profile_members(action_profile)

    def read_groups(
        self, action_profile: str | None = None
    ) -> list[ActionProfileGroupView]:
        """读取 group；``ControlChannel.read_groups`` 的兼容别名。"""
        return self.read_action_profile_groups(action_profile)

    def send_packet(
        self,
        payload: bytes,
        *,
        metadata: Mapping[int, bytes] | None = None,
    ) -> None:
        """通过 packet-out 流发送报文。"""
        self._session.require_connected()
        if not isinstance(payload, (bytes, bytearray)) or not payload:
            raise ControlPlaneError("packet payload must be non-empty bytes")
        request = p4runtime.StreamMessageRequest()
        request.packet.payload = bytes(payload)
        for metadata_id, value in (metadata or {}).items():
            if metadata_id < 0:
                raise ControlPlaneError("PacketOut metadata_id must be >= 0")
            if not isinstance(value, (bytes, bytearray)):
                raise ControlPlaneError("PacketOut metadata value must be bytes")
            request.packet.metadata.add(metadata_id=metadata_id, value=bytes(value))
        self._session.send_stream(request)

    def write(self, entry: TableEntrySpec) -> None:
        """插入或更新一条表项。"""
        prepared = self._prepare_entry(entry)
        update = (
            p4runtime.Update.MODIFY
            if entry.default_action
            else p4runtime.Update.INSERT
        )
        self._write_prepared(prepared, update)

    def write_default(
        self,
        table: str,
        action: str,
        params: Mapping[str, Any] | None = None,
    ) -> None:
        """设置表的默认动作。"""
        self.write(
            TableEntrySpec(
                table=table,
                action=action,
                params=params or {},
                default_action=True,
            )
        )

    def delete(self, entry: TableEntrySpec) -> None:
        """删除一条表项。"""
        prepared = self._prepare_entry(entry, for_delete=True)
        self._write_prepared(prepared, p4runtime.Update.DELETE)

    def read(self, table: str | None = None) -> list[TableEntryView]:
        """读取表项视图。"""
        stub = self._session.require_stub()
        helper = self.p4info
        if table is not None:
            tables = [helper.table(table)]
        else:
            tables = list(helper.tables)
        if not tables:
            return []
        request = self._new_read_request()
        for table_definition in tables:
            entity = request.entities.add()
            entity.table_entry.table_id = table_definition.preamble.id
        self._session.dump("ReadRequest", request)

        views: list[TableEntryView] = []
        with self._rpc_errors("table read failed"):
            for response in stub.Read(request, timeout=self.timeout):
                for entity in response.entities:
                    if entity.WhichOneof("entity") != "table_entry":
                        continue
                    views.append(
                        view_from_table_entry(entity.table_entry, helper)
                    )
        return views

    def close(self) -> None:
        """关闭传输；``ControlChannel.close`` 的兼容别名。"""
        self.disconnect()

    def __enter__(self) -> Self:
        """进入上下文并连接。"""
        self.connect()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """退出上下文并断开连接。"""
        self.disconnect()
