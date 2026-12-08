from __future__ import annotations

import logging
import queue
import threading
import time
from pathlib import Path
from typing import Any, Iterator, Mapping, Protocol, Sequence

import grpc
from p4.v1 import p4runtime_pb2 as p4runtime
from p4.v1 import p4runtime_pb2_grpc

from ..errors import ControlPlaneError
from ..model.runtime import ControlEndpoint
from .action_profile import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    build_action_profile_group,
    build_action_profile_member,
    view_from_action_profile_group,
    view_from_action_profile_member,
)
from .entry import (
    TableEntrySpec,
    TableEntryView,
    TableUpdate,
    build_table_entry,
    view_from_table_entry,
)
from .errors import rpc_error_text, status_error_text
from .p4info import P4InfoHelper

logger = logging.getLogger("p4nest.p4rt")


class SwitchController(Protocol):
    def connect(self) -> None: ...
    def disconnect(self) -> None: ...
    def install_pipeline(self, p4info: Path, bmv2_json: Path) -> None: ...
    def write(self, entry: TableEntrySpec) -> None: ...
    def delete(self, entry: TableEntrySpec) -> None: ...
    def read(self, table: str | None = None) -> list[TableEntryView]: ...


def _election_id(high: int = 0, low: int = 1) -> p4runtime.Uint128:
    election = p4runtime.Uint128()
    election.high = high
    election.low = low
    return election


class Bmv2Controller:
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

        self._channel: grpc.Channel | None = None
        self._stub: p4runtime_pb2_grpc.P4RuntimeStub | None = None
        self._stream: Any = None
        self._requests: queue.Queue[p4runtime.StreamMessageRequest | None] | None = None
        self._responses: queue.Queue[Any] | None = None
        self._reader_thread: threading.Thread | None = None
        self._closed = True
        self._connected = False
        self._p4info: P4InfoHelper | None = None
        self._dump_lock = threading.Lock()
        self._write_lock = threading.Lock()

    @property
    def connected(self) -> bool:
        return self._connected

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
        if self._p4info is None:
            raise ControlPlaneError(
                f"{self._label()}: forwarding pipeline is not installed"
            )
        return self._p4info

    def _label(self) -> str:
        return (
            f"{self.name} ({self.address}, device_id={self.device_id})"
        )

    def _dump(self, kind: str, message: Any) -> None:
        if self.request_dump is None:
            return
        try:
            self.request_dump.parent.mkdir(parents=True, exist_ok=True)
            with self._dump_lock:
                with self.request_dump.open("a", encoding="utf-8") as handle:
                    handle.write(f"=== {kind} ===\n{message}\n")
        except OSError as exc:
            logger.warning("%s: cannot write request dump: %s", self._label(), exc)

    def _reader(self) -> None:
        responses = self._responses
        if responses is None:
            return
        try:
            assert self._stream is not None
            for response in self._stream:
                which = response.WhichOneof("update")
                if which in ("arbitration", "error"):
                    responses.put(response)
        except Exception as exc:
            if not self._closed:
                responses.put(exc)

    def _send_stream(self, request: p4runtime.StreamMessageRequest) -> None:
        assert self._requests is not None
        self._dump("StreamMessageRequest", request)
        self._requests.put(request)

    def _wait_arbitration(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        assert self._responses is not None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ControlPlaneError(
                    f"{self._label()}: arbitration timed out after {timeout}s"
                )
            try:
                response = self._responses.get(timeout=remaining)
            except queue.Empty as exc:
                raise ControlPlaneError(
                    f"{self._label()}: arbitration timed out after {timeout}s"
                ) from exc
            if isinstance(response, Exception):
                if isinstance(response, grpc.RpcError):
                    raise ControlPlaneError(
                        f"{self._label()}: {rpc_error_text(response)}"
                    ) from response
                raise ControlPlaneError(
                    f"{self._label()}: stream failed: {response}"
                ) from response
            which = response.WhichOneof("update")
            if which == "error":
                raise ControlPlaneError(
                    f"{self._label()}: arbitration error: "
                    f"{status_error_text(response.error)}"
                )
            if which == "arbitration":
                status = response.arbitration.status
                if status.code != 0:
                    raise ControlPlaneError(
                        f"{self._label()}: arbitration rejected: "
                        f"{status_error_text(status)}"
                    )
                return

    def _cleanup(self) -> None:
        self._connected = False
        self._closed = True
        requests = self._requests
        if requests is not None:
            try:
                requests.put_nowait(None)
            except Exception:
                pass
        stream = self._stream
        if stream is not None:
            try:
                stream.cancel()
            except Exception:
                pass
        channel = self._channel
        if channel is not None:
            channel.close()
        thread = self._reader_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._stream = None
        self._channel = None
        self._stub = None
        self._reader_thread = None
        self._requests = None
        self._responses = None
        self._p4info = None

    def _connect_once(self, timeout: float) -> None:
        self._closed = False
        channel = grpc.insecure_channel(self.address)
        self._channel = channel
        grpc.channel_ready_future(channel).result(timeout=timeout)
        stub = p4runtime_pb2_grpc.P4RuntimeStub(channel)
        requests: queue.Queue[p4runtime.StreamMessageRequest | None] = queue.Queue()
        responses: queue.Queue[Any] = queue.Queue()
        stream = stub.StreamChannel(self._request_iter_for(requests, responses))
        self._stub = stub
        self._requests = requests
        self._responses = responses
        self._stream = stream
        self._reader_thread = threading.Thread(
            target=self._reader, name=f"p4nest-{self.name}", daemon=True
        )
        self._reader_thread.start()

        request = p4runtime.StreamMessageRequest()
        request.arbitration.device_id = self.device_id
        request.arbitration.election_id.CopyFrom(_election_id(self.election_id_high, self.election_id_low))
        self._send_stream(request)
        self._wait_arbitration(timeout)

    def connect(self) -> None:
        if self._connected:
            return
        deadline = time.monotonic() + self.timeout
        last_error: ControlPlaneError | None = None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                self._connect_once(remaining)
            except Exception as exc:
                self._cleanup()
                if isinstance(exc, ControlPlaneError):
                    error = exc
                elif isinstance(exc, grpc.RpcError):
                    error = ControlPlaneError(
                        f"{self._label()}: connect failed: {rpc_error_text(exc)}"
                    )
                elif isinstance(exc, grpc.FutureTimeoutError):
                    error = ControlPlaneError(
                        f"{self._label()}: connection timed out after {self.timeout}s"
                    )
                else:
                    error = ControlPlaneError(
                        f"{self._label()}: connect failed: {exc}"
                    )
                last_error = error
                if "UNAVAILABLE" not in str(error):
                    raise error from exc
                time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))
                continue
            self._connected = True
            return
        if last_error is not None:
            raise last_error
        raise ControlPlaneError(
            f"{self._label()}: connection timed out after {self.timeout}s"
        )

    def _request_iter_for(
        self,
        requests: queue.Queue[p4runtime.StreamMessageRequest | None],
        responses: queue.Queue[Any],
    ) -> Iterator[p4runtime.StreamMessageRequest]:
        while True:
            request = requests.get()
            if request is None:
                return
            yield request

    def disconnect(self) -> None:
        if self._channel is None and self._stream is None:
            self._connected = False
            self._p4info = None
            return
        self._cleanup()

    def _require_connected(self) -> None:
        if not self._connected:
            raise ControlPlaneError(f"{self._label()}: controller is not connected")
        if self._stub is None:
            raise ControlPlaneError(f"{self._label()}: gRPC stub is not available")

    def install_pipeline(self, p4info: Path, bmv2_json: Path) -> None:
        self._require_connected()
        assert self._stub is not None
        p4info = Path(p4info)
        bmv2_json = Path(bmv2_json)
        try:
            device_config = bmv2_json.read_bytes()
        except OSError as exc:
            raise ControlPlaneError(
                f"{self._label()}: cannot read BMv2 JSON {bmv2_json}: {exc}"
            ) from exc
        if not device_config:
            raise ControlPlaneError(
                f"{self._label()}: BMv2 JSON is empty: {bmv2_json}"
            )
        helper = P4InfoHelper.from_file(p4info)
        request = p4runtime.SetForwardingPipelineConfigRequest()
        request.device_id = self.device_id
        request.election_id.CopyFrom(_election_id(self.election_id_high, self.election_id_low))
        request.action = p4runtime.SetForwardingPipelineConfigRequest.VERIFY_AND_COMMIT
        request.config.p4info.CopyFrom(helper.p4info)
        request.config.p4_device_config = device_config
        self._dump("SetForwardingPipelineConfig", request)
        try:
            self._stub.SetForwardingPipelineConfig(request, timeout=self.timeout)
        except grpc.RpcError as exc:
            raise ControlPlaneError(
                f"{self._label()}: install pipeline failed: {rpc_error_text(exc)}"
            ) from exc
        self._p4info = helper

    def load_p4info(self, p4info: Path) -> None:
        self._require_connected()
        self._p4info = P4InfoHelper.from_file(Path(p4info))

    def _prepare_entry(
        self, entry: TableEntrySpec, *, for_delete: bool = False
    ) -> p4runtime.TableEntry:
        self._require_connected()
        return build_table_entry(entry, self.p4info, for_delete=for_delete)

    def _write_prepared(
        self, entry: p4runtime.TableEntry, update_type: int
    ) -> None:
        self._write_prepared_batch([(entry, update_type)], rollback_on_error=False)

    def _write_prepared_batch(
        self,
        prepared: list[tuple[p4runtime.TableEntry, int]],
        *,
        rollback_on_error: bool = True,
    ) -> None:
        self._require_connected()
        assert self._stub is not None
        request = p4runtime.WriteRequest()
        request.device_id = self.device_id
        request.election_id.CopyFrom(_election_id(self.election_id_high, self.election_id_low))
        if rollback_on_error:
            request.atomicity = p4runtime.WriteRequest.ROLLBACK_ON_ERROR
        for entry, update_type in prepared:
            update = request.updates.add()
            update.type = update_type
            update.entity.table_entry.CopyFrom(entry)
        self._dump("WriteRequest", request)
        try:
            self._stub.Write(request, timeout=self.timeout)
        except grpc.RpcError as exc:
            raise ControlPlaneError(
                f"{self._label()}: table write failed: {rpc_error_text(exc)}"
            ) from exc

    def write_batch(self, updates: Sequence[TableUpdate]) -> None:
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
        self._require_connected()
        assert self._stub is not None
        request = p4runtime.WriteRequest()
        request.device_id = self.device_id
        request.election_id.CopyFrom(
            _election_id(self.election_id_high, self.election_id_low)
        )
        update = request.updates.add()
        update.type = update_type
        update.entity.CopyFrom(entity)
        self._dump("WriteRequest", request)
        try:
            self._stub.Write(request, timeout=self.timeout)
        except grpc.RpcError as exc:
            raise ControlPlaneError(
                f"{self._label()}: table write failed: {rpc_error_text(exc)}"
            ) from exc

    def write_action_profile_member(
        self, member: ActionProfileMemberSpec, update_type: int
    ) -> None:
        message = build_action_profile_member(member, self.p4info)
        entity = p4runtime.Entity()
        if update_type == p4runtime.Update.DELETE:
            entity.action_profile_member.action_profile_id = message.action_profile_id
            entity.action_profile_member.member_id = message.member_id
        else:
            entity.action_profile_member.CopyFrom(message)
        self._write_action_profile_entity(entity, update_type)

    def write_action_profile_group(
        self, group: ActionProfileGroupSpec, update_type: int
    ) -> None:
        message = build_action_profile_group(group, self.p4info)
        entity = p4runtime.Entity()
        if update_type == p4runtime.Update.DELETE:
            entity.action_profile_group.action_profile_id = message.action_profile_id
            entity.action_profile_group.group_id = message.group_id
            if message.max_size:
                entity.action_profile_group.max_size = message.max_size
        else:
            entity.action_profile_group.CopyFrom(message)
        self._write_action_profile_entity(entity, update_type)

    def read_action_profile_members(
        self, action_profile: str | None = None
    ) -> list[ActionProfileMemberView]:
        self._require_connected()
        assert self._stub is not None
        helper = self.p4info
        profiles = (
            [helper.action_profile(action_profile)]
            if action_profile is not None
            else list(helper.action_profiles)
        )
        request = p4runtime.ReadRequest()
        request.device_id = self.device_id
        for profile in profiles:
            entity = request.entities.add()
            entity.action_profile_member.action_profile_id = profile.preamble.id
        try:
            responses = self._stub.Read(request, timeout=self.timeout)
        except grpc.RpcError as exc:
            raise ControlPlaneError(
                f"{self._label()}: action profile member read failed: {rpc_error_text(exc)}"
            ) from exc
        views: dict[tuple[int, int], ActionProfileMemberView] = {}
        try:
            for response in responses:
                for entity in response.entities:
                    if entity.WhichOneof("entity") != "action_profile_member":
                        continue
                    message = entity.action_profile_member
                    views[(message.action_profile_id, message.member_id)] = (
                        view_from_action_profile_member(message, helper)
                    )
        except grpc.RpcError as exc:
            raise ControlPlaneError(
                f"{self._label()}: action profile member read failed: {rpc_error_text(exc)}"
            ) from exc
        return list(views.values())

    def read_action_profile_groups(
        self, action_profile: str | None = None
    ) -> list[ActionProfileGroupView]:
        self._require_connected()
        assert self._stub is not None
        helper = self.p4info
        profiles = (
            [helper.action_profile(action_profile)]
            if action_profile is not None
            else list(helper.action_profiles)
        )
        request = p4runtime.ReadRequest()
        request.device_id = self.device_id
        for profile in profiles:
            entity = request.entities.add()
            entity.action_profile_group.action_profile_id = profile.preamble.id
        try:
            responses = self._stub.Read(request, timeout=self.timeout)
        except grpc.RpcError as exc:
            raise ControlPlaneError(
                f"{self._label()}: action profile group read failed: {rpc_error_text(exc)}"
            ) from exc
        views: dict[tuple[int, int], ActionProfileGroupView] = {}
        try:
            for response in responses:
                for entity in response.entities:
                    if entity.WhichOneof("entity") != "action_profile_group":
                        continue
                    message = entity.action_profile_group
                    views[(message.action_profile_id, message.group_id)] = (
                        view_from_action_profile_group(message, helper)
                    )
        except grpc.RpcError as exc:
            raise ControlPlaneError(
                f"{self._label()}: action profile group read failed: {rpc_error_text(exc)}"
            ) from exc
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
        self._require_connected()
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
        self._send_stream(request)

    def write(self, entry: TableEntrySpec) -> None:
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
        self.write(
            TableEntrySpec(
                table=table,
                action=action,
                params=params or {},
                default_action=True,
            )
        )

    def delete(self, entry: TableEntrySpec) -> None:
        prepared = self._prepare_entry(entry, for_delete=True)
        self._write_prepared(prepared, p4runtime.Update.DELETE)

    def read(self, table: str | None = None) -> list[TableEntryView]:
        self._require_connected()
        assert self._stub is not None
        helper = self.p4info
        if table is not None:
            tables = [helper.table(table)]
        else:
            tables = list(helper.tables)
        if not tables:
            return []
        request = p4runtime.ReadRequest()
        request.device_id = self.device_id
        for table_definition in tables:
            entity = request.entities.add()
            entity.table_entry.table_id = table_definition.preamble.id
        self._dump("ReadRequest", request)
        try:
            responses = self._stub.Read(request, timeout=self.timeout)
        except grpc.RpcError as exc:
            raise ControlPlaneError(
                f"{self._label()}: table read failed: {rpc_error_text(exc)}"
            ) from exc

        views: list[TableEntryView] = []
        try:
            for response in responses:
                for entity in response.entities:
                    if entity.WhichOneof("entity") != "table_entry":
                        continue
                    views.append(view_from_table_entry(entity.table_entry, helper))
        except grpc.RpcError as exc:
            raise ControlPlaneError(
                f"{self._label()}: table read failed: {rpc_error_text(exc)}"
            ) from exc
        return views

    def close(self) -> None:
        """关闭传输；``ControlChannel.close`` 的兼容别名。"""
        self.disconnect()

    def __enter__(self) -> "Bmv2Controller":
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.disconnect()
