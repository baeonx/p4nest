from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..errors import ControlPlaneError

PROTOCOL_VERSION = 1


@dataclass(frozen=True)
class ControlRequest:
    request_id: str
    op: str
    switch: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    version: int = PROTOCOL_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "request_id": self.request_id,
            "op": self.op,
            "switch": self.switch,
            "payload": self.payload,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ControlRequest":
        if not isinstance(data, dict):
            raise ControlPlaneError("control request must be an object")
        version = data.get("version", PROTOCOL_VERSION)
        if version != PROTOCOL_VERSION:
            raise ControlPlaneError(
                f"unsupported control protocol version: {version!r}"
            )
        request_id = data.get("request_id")
        op = data.get("op")
        switch = data.get("switch")
        payload = data.get("payload", {})
        if not isinstance(request_id, str) or not request_id:
            raise ControlPlaneError("control request_id must be a non-empty string")
        if not isinstance(op, str) or not op:
            raise ControlPlaneError("control op must be a non-empty string")
        if switch is not None and (not isinstance(switch, str) or not switch):
            raise ControlPlaneError("control switch must be a non-empty string")
        if not isinstance(payload, dict):
            raise ControlPlaneError("control payload must be an object")
        return cls(
            request_id=request_id,
            op=op,
            switch=switch,
            payload=dict(payload),
            version=version,
        )


@dataclass(frozen=True)
class ControlResponse:
    request_id: str
    ok: bool
    result: Any = None
    error: str | None = None
    version: int = PROTOCOL_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "request_id": self.request_id,
            "ok": self.ok,
            "result": self.result,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ControlResponse":
        if not isinstance(data, dict):
            raise ControlPlaneError("control response must be an object")
        version = data.get("version", PROTOCOL_VERSION)
        if version != PROTOCOL_VERSION:
            raise ControlPlaneError(
                f"unsupported control protocol version: {version!r}"
            )
        request_id = data.get("request_id")
        ok = data.get("ok")
        if not isinstance(request_id, str) or not request_id:
            raise ControlPlaneError("control response request_id is invalid")
        if not isinstance(ok, bool):
            raise ControlPlaneError("control response ok must be bool")
        error = data.get("error")
        if error is not None and not isinstance(error, str):
            raise ControlPlaneError("control response error must be a string or null")
        return cls(
            request_id=request_id,
            ok=ok,
            result=data.get("result"),
            error=error,
            version=version,
        )


class ControlProtocol:
    VERSION = PROTOCOL_VERSION

    @staticmethod
    def encode(message: ControlRequest | ControlResponse) -> bytes:
        return (json.dumps(message.to_dict(), ensure_ascii=False) + "\n").encode("utf-8")

    @staticmethod
    def decode_request(data: bytes | str) -> ControlRequest:
        try:
            payload = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ControlPlaneError(f"invalid control request JSON: {exc}") from exc
        return ControlRequest.from_dict(payload)

    @staticmethod
    def decode_response(data: bytes | str) -> ControlResponse:
        try:
            payload = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ControlPlaneError(f"invalid control response JSON: {exc}") from exc
        return ControlResponse.from_dict(payload)
