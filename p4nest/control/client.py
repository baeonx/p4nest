from __future__ import annotations

import base64
import json
import socket
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

from ..errors import ControlPlaneError
from ..p4rt.action_profile import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    group_to_dict,
    member_to_dict,
)
from ..p4rt.entry import (
    TableEntrySpec,
    TableUpdate,
    entry_to_dict,
    update_to_dict,
)
from .protocol import ControlProtocol, ControlRequest, ControlResponse


class SwitchClient:
    def __init__(self, client: "ControlClient", switch: str) -> None:
        self._client = client
        self.switch = switch

    def insert(self, entry: TableEntrySpec) -> Any:
        return self._client.request(
            "insert", switch=self.switch, payload={"entry": entry_to_dict(entry)}
        )

    def modify(self, entry: TableEntrySpec) -> Any:
        return self._client.request(
            "modify", switch=self.switch, payload={"entry": entry_to_dict(entry)}
        )

    def delete(self, entry: TableEntrySpec) -> Any:
        return self._client.request(
            "delete", switch=self.switch, payload={"entry": entry_to_dict(entry)}
        )

    def set_default(
        self,
        table: str,
        action: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        return self._client.request(
            "set_default",
            switch=self.switch,
            payload={"table": table, "action": action, "params": params or {}},
        )

    def apply(self, updates: Sequence[TableUpdate]) -> Any:
        return self._client.request(
            "apply",
            switch=self.switch,
            payload={"updates": [update_to_dict(update) for update in updates]},
        )

    def read(self, table: str | None = None) -> Any:
        payload: dict[str, Any] = {}
        if table is not None:
            payload["table"] = table
        return self._client.request("read", switch=self.switch, payload=payload)

    def member_read(self, action_profile: str | None = None) -> Any:
        payload: dict[str, Any] = {}
        if action_profile is not None:
            payload["action_profile"] = action_profile
        return self._client.request(
            "member_read", switch=self.switch, payload=payload
        )

    def member_insert(self, member: ActionProfileMemberSpec) -> Any:
        return self._client.request(
            "member_insert",
            switch=self.switch,
            payload={"member": member_to_dict(member)},
        )

    def member_modify(self, member: ActionProfileMemberSpec) -> Any:
        return self._client.request(
            "member_modify",
            switch=self.switch,
            payload={"member": member_to_dict(member)},
        )

    def member_delete(self, member: ActionProfileMemberSpec) -> Any:
        return self._client.request(
            "member_delete",
            switch=self.switch,
            payload={"member": member_to_dict(member)},
        )

    def group_read(self, action_profile: str | None = None) -> Any:
        payload: dict[str, Any] = {}
        if action_profile is not None:
            payload["action_profile"] = action_profile
        return self._client.request(
            "group_read", switch=self.switch, payload=payload
        )

    def group_insert(self, group: ActionProfileGroupSpec) -> Any:
        return self._client.request(
            "group_insert",
            switch=self.switch,
            payload={"group": group_to_dict(group)},
        )

    def group_modify(self, group: ActionProfileGroupSpec) -> Any:
        return self._client.request(
            "group_modify",
            switch=self.switch,
            payload={"group": group_to_dict(group)},
        )

    def group_delete(self, group: ActionProfileGroupSpec) -> Any:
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
    def __init__(self, socket_path: str | Path, *, timeout: float = 30.0) -> None:
        self.socket_path = Path(socket_path)
        self.timeout = float(timeout)
        self._socket: socket.socket | None = None
        self._reader: Any = None
        self._writer: Any = None

    @classmethod
    def from_run(
        cls, run_json: str | Path, *, timeout: float = 30.0
    ) -> "ControlClient":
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
        return self.request("ping")

    def journal_list(self) -> Any:
        return self.request("journal_list")

    def journal_show(self, request_id: str) -> Any:
        return self.request("journal_show", payload={"request_id": request_id})

    def recover(self) -> Any:
        return self.request("recover")

    def close(self) -> None:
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

    def __enter__(self) -> "ControlClient":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
