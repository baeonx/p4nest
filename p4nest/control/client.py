"""运行时控制的 Unix socket 客户端。

Responsibilities:
    - 从 ``run.json`` 定位控制 socket。
    - 把控制请求编码后发送，并把失败翻译成 ``ControlPlaneError``。

Boundaries:
    - 不执行设备写入，也不维护 journal；这些属于服务端。
    - 不导入 protobuf 或具体控制器。

Thread safety:
    - 单个客户端实例不保证线程安全；每个线程使用独立连接。
"""

from __future__ import annotations

import base64
import json
import socket
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..model.errors import ControlPlaneError
from ..flows.records import (
    entry_to_dict,
    group_to_dict,
    member_to_dict,
    update_to_dict,
)
from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    TableEntrySpec,
    TableUpdate,
)
from .protocol import ControlProtocol, ControlRequest, ControlResponse


class SwitchClient:
    """绑定单台交换机的便捷客户端。"""
    def __init__(self, client: ControlClient, switch: str) -> None:
        """保存底层客户端与交换机名。"""
        self._client = client
        self.switch = switch

    def insert(self, entry: TableEntrySpec) -> Any:
        """插入一条表项。"""
        return self._client.request(
            "insert", switch=self.switch, payload={"entry": entry_to_dict(entry)}
        )

    def modify(self, entry: TableEntrySpec) -> Any:
        """修改一条表项。"""
        return self._client.request(
            "modify", switch=self.switch, payload={"entry": entry_to_dict(entry)}
        )

    def delete(self, entry: TableEntrySpec) -> Any:
        """删除一条表项。"""
        return self._client.request(
            "delete", switch=self.switch, payload={"entry": entry_to_dict(entry)}
        )

    def set_default(
        self,
        table: str,
        action: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """设置表的默认动作。"""
        return self._client.request(
            "set_default",
            switch=self.switch,
            payload={"table": table, "action": action, "params": params or {}},
        )

    def apply(self, updates: Sequence[TableUpdate]) -> Any:
        """按顺序应用一批表项更新。"""
        return self._client.request(
            "apply",
            switch=self.switch,
            payload={"updates": [update_to_dict(update) for update in updates]},
        )

    def read(self, table: str | None = None) -> Any:
        """读取表项，可限定单张表。"""
        payload: dict[str, Any] = {}
        if table is not None:
            payload["table"] = table
        return self._client.request("read", switch=self.switch, payload=payload)

    def member_read(self, action_profile: str | None = None) -> Any:
        """读取 action profile member。"""
        payload: dict[str, Any] = {}
        if action_profile is not None:
            payload["action_profile"] = action_profile
        return self._client.request(
            "member_read", switch=self.switch, payload=payload
        )

    def member_insert(self, member: ActionProfileMemberSpec) -> Any:
        """插入一个 member。"""
        return self._client.request(
            "member_insert",
            switch=self.switch,
            payload={"member": member_to_dict(member)},
        )

    def member_modify(self, member: ActionProfileMemberSpec) -> Any:
        """修改一个 member。"""
        return self._client.request(
            "member_modify",
            switch=self.switch,
            payload={"member": member_to_dict(member)},
        )

    def member_delete(self, member: ActionProfileMemberSpec) -> Any:
        """删除一个 member。"""
        return self._client.request(
            "member_delete",
            switch=self.switch,
            payload={"member": member_to_dict(member)},
        )

    def group_read(self, action_profile: str | None = None) -> Any:
        """读取 action profile group。"""
        payload: dict[str, Any] = {}
        if action_profile is not None:
            payload["action_profile"] = action_profile
        return self._client.request(
            "group_read", switch=self.switch, payload=payload
        )

    def group_insert(self, group: ActionProfileGroupSpec) -> Any:
        """插入一个 group。"""
        return self._client.request(
            "group_insert",
            switch=self.switch,
            payload={"group": group_to_dict(group)},
        )

    def group_modify(self, group: ActionProfileGroupSpec) -> Any:
        """修改一个 group。"""
        return self._client.request(
            "group_modify",
            switch=self.switch,
            payload={"group": group_to_dict(group)},
        )

    def group_delete(self, group: ActionProfileGroupSpec) -> Any:
        """删除一个 group。"""
        return self._client.request(
            "group_delete",
            switch=self.switch,
            payload={"group": group_to_dict(group)},
        )

    def packet_out(
        self,
        payload: bytes,
        metadata: dict[int, bytes] | None = None,
    ) -> Any:
        """注入一个 packet-out 报文。

        Raises:
            ControlPlaneError: 报文为空或不是 bytes。
        """
        if not isinstance(payload, (bytes, bytearray)) or not payload:
            raise ControlPlaneError("packet_out payload must be non-empty bytes")
        encoded_metadata = {
            str(key): base64.b64encode(value).decode("ascii")
            for key, value in (metadata or {}).items()
        }
        return self._client.request(
            "packet_out",
            switch=self.switch,
            payload={
                "payload_b64": base64.b64encode(bytes(payload)).decode("ascii"),
                "metadata": encoded_metadata,
            },
        )


class ControlClient:
    """连接到控制 socket 的 JSON 客户端。

    Args:
        socket_path: Unix socket 路径。
        timeout: 连接与单次请求的超时秒数。
    """
    def __init__(self, socket_path: str | Path, *, timeout: float = 30.0) -> None:
        """保存 socket 路径与超时，不建立连接。"""
        self.socket_path = Path(socket_path)
        self.timeout = float(timeout)
        self._socket: socket.socket | None = None
        self._reader: Any = None
        self._writer: Any = None

    @classmethod
    def from_run(
        cls, run_json: str | Path, *, timeout: float = 30.0
    ) -> ControlClient:
        """从 ``run.json`` 读取 socket 并连接。

        Raises:
            ControlPlaneError: 文件不可读、实验未运行或缺少 socket 字段。
        """
        path = Path(run_json)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ControlPlaneError(f"cannot read run.json {path}: {exc}") from exc
        if data.get("status") != "started":
            status = data.get("status")
            raise ControlPlaneError(
                f"run.json status is {status!r}; the lab is not running. "
                "Start it with 'p4nest run --control' for an interactive lab, "
                "or keep Lab.up() alive from the Python API."
            )
        socket_path = data.get("control_socket")
        if not isinstance(socket_path, str) or not socket_path:
            raise ControlPlaneError("run.json has no control_socket")
        client = cls(socket_path, timeout=timeout)
        client.connect()
        return client

    def connect(self) -> None:
        """在超时内重试连接 socket；已连接时直接返回。

        Raises:
            ControlPlaneError: 超时仍未连上。
        """
        if self._socket is not None:
            return
        deadline = time.monotonic() + self.timeout
        last_error: Exception | None = None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(min(self.timeout, max(0.2, remaining)))
            try:
                sock.connect(str(self.socket_path))
            except OSError as exc:
                last_error = exc
                sock.close()
                time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
                continue
            self._socket = sock
            self._reader = sock.makefile("rb")
            self._writer = sock.makefile("wb")
            return
        raise ControlPlaneError(
            f"cannot connect to control socket {self.socket_path}: {last_error}"
        )

    def switch(self, name: str) -> SwitchClient:
        """返回绑定指定交换机的子客户端。

        Raises:
            ControlPlaneError: 交换机名为空。
        """
        if not isinstance(name, str) or not name:
            raise ControlPlaneError("switch name must be a non-empty string")
        return SwitchClient(self, name)

    def request(
        self,
        op: str,
        *,
        switch: str | None = None,
        payload: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> Any:
        """发送一次请求并返回结果。

        Raises:
            ControlPlaneError: 传输失败或服务端返回失败。
        """
        request_id = request_id or str(uuid.uuid4())
        request = ControlRequest(
            request_id=request_id,
            op=op,
            switch=switch,
            payload=payload or {},
        )
        response = self._roundtrip(request)
        if not response.ok:
            raise ControlPlaneError(response.error or "control request failed")
        return response.result

    def _roundtrip(self, request: ControlRequest) -> ControlResponse:
        """发送请求并解析响应；首次失败时重连一次。

        Raises:
            ControlPlaneError: 两次尝试都失败。
        """
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                self.connect()
                assert self._writer is not None
                assert self._reader is not None
                self._writer.write(ControlProtocol.encode(request))
                self._writer.flush()
                line = self._reader.readline()
                if not line:
                    raise ControlPlaneError("control server closed the connection")
                return ControlProtocol.decode_response(line)
            except (OSError, ControlPlaneError) as exc:
                last_error = exc
                self.close()
                if attempt == 0:
                    time.sleep(0.1)
                    continue
        raise ControlPlaneError(
            f"control request {request.request_id} failed: {last_error}"
        )

    def ping(self) -> Any:
        """探测服务是否存活。"""
        return self.request("ping")

    def journal_list(self) -> Any:
        """列出事务日志。"""
        return self.request("journal_list")

    def journal_show(self, request_id: str) -> Any:
        """查看指定事务日志。"""
        return self.request("journal_show", payload={"request_id": request_id})

    def recover(self) -> Any:
        """触发未完成事务恢复。"""
        return self.request("recover")

    def close(self) -> None:
        """关闭 socket 与读写缓冲；幂等。"""
        for item in (self._reader, self._writer):
            if item is not None:
                try:
                    item.close()
                except OSError:
                    pass
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
        self._socket = None
        self._reader = None
        self._writer = None

    def __enter__(self) -> ControlClient:
        """进入上下文，返回自身。"""
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        """退出上下文并关闭连接。"""
        self.close()
