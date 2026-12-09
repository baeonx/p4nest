"""P4Runtime 标量值的编解码。"""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from ...model.errors import ControlPlaneError

_MAC_RE = re.compile(r"^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def _byte_width(bitwidth: int) -> int:
    """把位宽换算成字节数，并校验位宽合法。"""
    if not isinstance(bitwidth, int) or isinstance(bitwidth, bool) or bitwidth <= 0:
        raise ControlPlaneError(f"invalid bitwidth: {bitwidth!r}")
    return (bitwidth + 7) // 8


def _fit_bytes(data: bytes, bitwidth: int) -> bytes:
    """把字节串右侧补零到字段宽度，并拒绝超宽数据。"""
    width = _byte_width(bitwidth)
    if len(data) > width:
        raise ControlPlaneError(
            f"value uses {len(data)} bytes, but bitwidth {bitwidth} needs at most {width}"
        )
    return data.rjust(width, b"\x00")


def _encode_text(text: str, bitwidth: int) -> bytes:
    """把 MAC、IP 或整数文本编码为字段字节串。"""
    value = text.strip()
    if not value:
        raise ControlPlaneError("value must not be empty")
    try:
        if _MAC_RE.match(value):
            raw = bytes.fromhex(value.replace(":", ""))
        elif ":" in value:
            raw = ipaddress.IPv6Address(value).packed
        elif "." in value:
            raw = ipaddress.IPv4Address(value).packed
        else:
            number = int(value, 0)
            raw = encode_int(number, bitwidth)
    except (ValueError, ipaddress.AddressValueError) as exc:
        raise ControlPlaneError(f"cannot encode value {text!r}: {exc}") from exc
    return _fit_bytes(raw, bitwidth)


def encode_int(value: int, bitwidth: int) -> bytes:
    """把整数编码为指定宽度的无符号大端字节串。

    负值按二进制补码解释，例如 ``-1`` 编码为全 ``0xff``。

    Args:
        value: 要编码的整数。
        bitwidth: 字段位宽，必须为正整数。

    Returns:
        宽度为 ``(bitwidth + 7) // 8`` 的大端字节串。

    Raises:
        ControlPlaneError: 位宽非法、值不是 int 或超出位宽。
    """
    width = _byte_width(bitwidth)
    if isinstance(value, bool):
        value = int(value)
    if not isinstance(value, int):
        raise ControlPlaneError(f"expected integer, got {type(value).__name__}")
    if value < 0:
        value += 1 << bitwidth
    if value < 0 or value >= (1 << bitwidth):
        raise ControlPlaneError(f"value {value} does not fit in bitwidth {bitwidth}")
    return value.to_bytes(width, "big")


def encode_value(value: Any, bitwidth: int) -> bytes:
    """按值类型把匹配值编码为字段字节串。

    支持 ``bytes``、``bytearray``、``int``，以及 MAC、IPv4、IPv6
    或整数文本字符串。

    Args:
        value: 要编码的值。
        bitwidth: 字段位宽。

    Returns:
        右侧补零到字段宽度的字节串。

    Raises:
        ControlPlaneError: 值类型不支持，或内容无法按位宽编码。
    """
    if isinstance(value, (bytes, bytearray)):
        return _fit_bytes(bytes(value), bitwidth)
    if isinstance(value, str):
        return _encode_text(value, bitwidth)
    if isinstance(value, int):
        return encode_int(value, bitwidth)
    raise ControlPlaneError(
        f"cannot encode value of type {type(value).__name__} for bitwidth {bitwidth}"
    )


def decode_value(data: bytes, bitwidth: int) -> int:
    """把字段字节串解码为无符号整数。

    Args:
        data: P4Runtime 返回的字段字节串。
        bitwidth: 字段位宽。

    Returns:
        按大端解释的无符号整数。

    Raises:
        ControlPlaneError: 数据不是 bytes，或长度超过字段宽度。
    """
    if not isinstance(data, (bytes, bytearray)):
        raise ControlPlaneError(
            f"expected bytes for decode, got {type(data).__name__}"
        )
    width = _byte_width(bitwidth)
    raw = bytes(data)
    if len(raw) > width:
        raise ControlPlaneError(
            f"decoded value uses {len(raw)} bytes, but bitwidth {bitwidth} needs at most {width}"
        )
    return int.from_bytes(raw, "big")


def _pair(value: Any, label: str) -> tuple[Any, Any]:
    """把二元匹配值拆成两个元素，并校验长度。"""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ControlPlaneError(f"{label} value must be a two-item list or tuple")
    return value[0], value[1]


def parse_lpm(value: Any, bitwidth: int) -> tuple[bytes, int]:
    """解析 LPM 匹配值。

    Args:
        value: ``"10.0.0.0/24"`` 形式的 CIDR 字符串，或 ``(address, prefix)``。
        bitwidth: 字段位宽。

    Returns:
        编码后的地址与前缀长度。

    Raises:
        ControlPlaneError: CIDR 非法、前缀不是整数或超出位宽。
    """
    if isinstance(value, str) and "/" in value:
        try:
            interface = ipaddress.ip_interface(value)
        except ValueError as exc:
            raise ControlPlaneError(f"invalid LPM value {value!r}: {exc}") from exc
        prefix = interface.network.prefixlen
        return encode_value(str(interface.ip), bitwidth), prefix
    address, prefix = _pair(value, "LPM")
    if isinstance(prefix, bool) or not isinstance(prefix, int):
        raise ControlPlaneError(f"LPM prefix must be an integer, got {prefix!r}")
    if prefix < 0 or prefix > bitwidth:
        raise ControlPlaneError(f"LPM prefix {prefix} is outside 0..{bitwidth}")
    return encode_value(address, bitwidth), prefix


def parse_ternary(value: Any, bitwidth: int) -> tuple[bytes, bytes]:
    """解析 ``(value, mask)`` 形式的 ternary 匹配值。"""
    base, mask = _pair(value, "ternary")
    return encode_value(base, bitwidth), encode_value(mask, bitwidth)


def parse_range(value: Any, bitwidth: int) -> tuple[bytes, bytes]:
    """解析 ``(low, high)`` 形式的 range 匹配值。"""
    low, high = _pair(value, "range")
    return encode_value(low, bitwidth), encode_value(high, bitwidth)


def parse_optional(value: Any, bitwidth: int) -> bytes:
    """解析 optional 匹配值；``None`` 表示为空字节串。"""
    if value is None:
        return b""
    return encode_value(value, bitwidth)


def parse_valid(value: Any) -> bytes:
    """解析 valid 匹配值，只接受 bool。"""
    if isinstance(value, bool):
        return b"\x01" if value else b"\x00"
    raise ControlPlaneError(f"valid match value must be bool, got {value!r}")


__all__ = [
    "decode_value",
    "encode_int",
    "encode_value",
    "parse_lpm",
    "parse_optional",
    "parse_range",
    "parse_ternary",
    "parse_valid",
]
