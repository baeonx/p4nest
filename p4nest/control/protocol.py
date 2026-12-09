"""运行时控制协议的 JSON 编解码。

Responsibilities:
    - 定义控制请求与响应的线格式。
    - 校验协议版本与必填字段。

Boundaries:
    - 只处理 JSON，不连接 socket 或设备。

Thread safety:
    - 纯函数与不可变值对象。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..model.errors import ControlPlaneError

PROTOCOL_VERSION = 1


@dataclass(frozen=True)
class ControlRequest:
    """一次运行时控制请求。

    Attributes:
        request_id: 客户端生成的幂等标识。
        op: 操作名。
        switch: 目标交换机；全局操作为 None。
        payload: 操作参数。
        version: 协议版本。
    """
    request_id: str
    op: str
    switch: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    version: int = PROTOCOL_VERSION

    def to_dict(self) -> dict[str, Any]:
        """把请求转成可 JSON 序列化的字典。"""
        return {
            "version": self.version,
            "request_id": self.request_id,
            "op": self.op,
            "switch": self.switch,
            "payload": self.payload,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ControlRequest":
        """从字典解析请求。

        Raises:
            ControlPlaneError: 版本、必填字段或字段类型非法。
        """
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
    """一次运行时控制响应。

    Attributes:
        request_id: 对应请求的标识。
        ok: 操作是否成功。
        result: 成功时的返回值。
        error: 失败时的错误文本。
        version: 协议版本。
    """
    request_id: str
    ok: bool
    result: Any = None
    error: str | None = None
    version: int = PROTOCOL_VERSION

    def to_dict(self) -> dict[str, Any]:
        """把响应转成可 JSON 序列化的字典。"""
        return {
            "version": self.version,
            "request_id": self.request_id,
            "ok": self.ok,
            "result": self.result,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ControlResponse":
        """从字典解析响应。

        Raises:
            ControlPlaneError: 版本或字段类型非法。
        """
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
    """控制协议的编解码入口。"""
    VERSION = PROTOCOL_VERSION

    @staticmethod
    def encode(message: ControlRequest | ControlResponse) -> bytes:
        """把请求或响应编码成一行 UTF-8 JSON。"""
        return (json.dumps(message.to_dict(), ensure_ascii=False) + "\n").encode("utf-8")

    @staticmethod
    def decode_request(data: bytes | str) -> ControlRequest:
        """解析一行请求。

        Raises:
            ControlPlaneError: JSON 或字段非法。
        """
        try:
            payload = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ControlPlaneError(f"invalid control request JSON: {exc}") from exc
        return ControlRequest.from_dict(payload)

    @staticmethod
    def decode_response(data: bytes | str) -> ControlResponse:
        """解析一行响应。

        Raises:
            ControlPlaneError: JSON 或字段非法。
        """
        try:
            payload = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ControlPlaneError(f"invalid control response JSON: {exc}") from exc
        return ControlResponse.from_dict(payload)
