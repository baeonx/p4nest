"""``flows.json`` 的匹配值类型。

Responsibilities:
    - 用值对象表达 LPM、ternary、range、optional 与 valid 匹配。
    - 在构造时校验明显非法的匹配参数。

Boundaries:
    - 不编码 protobuf；编码属于控制面实现。
    - 不依赖具体控制器或外部库。

Thread safety:
    - 值对象不可变。
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any

from ..model.errors import FlowError


def _require_int(value: Any, label: str) -> int:
    """确认 ``value`` 是整数（不含 bool），否则抛出 ``FlowError``。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise FlowError(f"{label} must be an integer")
    return value


@dataclass(frozen=True)
class Lpm:
    """最长前缀匹配值。

    Attributes:
        value: 网络地址或前缀值。
        prefix: 前缀长度，必须非负。
    """

    value: Any
    prefix: int

    def __post_init__(self) -> None:
        """校验值与前缀长度。

        Raises:
            FlowError: 值为空或前缀不是非负整数。
        """
        if self.value is None:
            raise FlowError("LPM value must not be None")
        prefix = _require_int(self.prefix, "LPM prefix")
        if prefix < 0:
            raise FlowError("LPM prefix must be >= 0")
        object.__setattr__(self, "prefix", prefix)

    @classmethod
    def from_prefix(cls, value: str) -> Lpm:
        """解析 ``10.0.1.1/24`` 形式的字符串。

        Args:
            value: ``地址/前缀长度`` 字符串。

        Returns:
            归一化后的 LPM 值。

        Raises:
            FlowError: 字符串格式或地址不合法。
        """
        if not isinstance(value, str) or "/" not in value:
            raise FlowError("LPM prefix must look like '10.0.1.1/24'")
        try:
            interface = ipaddress.ip_interface(value)
        except ValueError as exc:
            raise FlowError(f"invalid LPM prefix {value!r}: {exc}") from exc
        return cls(str(interface.ip), interface.network.prefixlen)

    def to_json(self) -> list[Any]:
        """返回 ``[value, prefix]`` 形式的 JSON 值。"""
        return [self.value, self.prefix]


@dataclass(frozen=True)
class Ternary:
    """三元匹配值。

    Attributes:
        value: 匹配值。
        mask: 掩码。
    """

    value: Any
    mask: Any

    def __post_init__(self) -> None:
        """校验值与掩码都不为空。

        Raises:
            FlowError: 值为 ``None`` 或掩码为 ``None``。
        """
        if self.value is None or self.mask is None:
            raise FlowError("ternary value and mask must not be None")

    def to_json(self) -> list[Any]:
        """返回 ``[value, mask]`` 形式的 JSON 值。"""
        return [self.value, self.mask]


@dataclass(frozen=True)
class Range:
    """范围匹配值。

    Attributes:
        low: 下界。
        high: 上界。
    """

    low: Any
    high: Any

    def __post_init__(self) -> None:
        """校验边界非空且整数下界不大于上界。

        Raises:
            FlowError: 边界为 ``None``，或整数下界大于上界。
        """
        if self.low is None or self.high is None:
            raise FlowError("range low and high must not be None")
        if (
            isinstance(self.low, int)
            and not isinstance(self.low, bool)
            and isinstance(self.high, int)
            and not isinstance(self.high, bool)
            and self.low > self.high
        ):
            raise FlowError("range low must be <= high")

    def to_json(self) -> list[Any]:
        """返回 ``[low, high]`` 形式的 JSON 值。"""
        return [self.low, self.high]


@dataclass(frozen=True)
class OptionalMatch:
    """可选匹配值。

    Attributes:
        value: 匹配值；``None`` 表示通配。
    """

    value: Any | None = None

    def to_json(self) -> Any:
        """返回原始值。"""
        return self.value


@dataclass(frozen=True)
class ValidMatch:
    """表项有效性匹配。

    Attributes:
        value: 期望的有效性。
    """

    value: bool

    def __post_init__(self) -> None:
        """校验值必须是 bool。

        Raises:
            FlowError: 值不是 bool。
        """
        if not isinstance(self.value, bool):
            raise FlowError("valid match value must be bool")

    def to_json(self) -> bool:
        """返回布尔值。"""
        return self.value


def serialize_match_value(value: Any) -> Any:
    """把匹配值转成可 JSON 化的形式。

    Args:
        value: 匹配值；可能是匹配值对象、元组或普通标量。

    Returns:
        匹配值对象的 ``to_json()`` 结果、元组转成的列表，或原值。
    """
    if isinstance(value, (Lpm, Ternary, Range, OptionalMatch, ValidMatch)):
        return value.to_json()
    if isinstance(value, tuple):
        return list(value)
    return value


__all__ = [
    "Lpm",
    "OptionalMatch",
    "Range",
    "Ternary",
    "ValidMatch",
    "serialize_match_value",
]
