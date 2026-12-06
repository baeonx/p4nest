from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any

from ..errors import FlowError


def _require_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FlowError(f"{label} must be an integer")
    return value


@dataclass(frozen=True)
class Lpm:
    value: Any
    prefix: int

    def __post_init__(self) -> None:
        if self.value is None:
            raise FlowError("LPM value must not be None")
        prefix = _require_int(self.prefix, "LPM prefix")
        if prefix < 0:
            raise FlowError("LPM prefix must be >= 0")
        object.__setattr__(self, "prefix", prefix)

    @classmethod
    def from_prefix(cls, value: str) -> "Lpm":
        if not isinstance(value, str) or "/" not in value:
            raise FlowError("LPM prefix must look like '10.0.1.1/24'")
        try:
            interface = ipaddress.ip_interface(value)
        except ValueError as exc:
            raise FlowError(f"invalid LPM prefix {value!r}: {exc}") from exc
        return cls(str(interface.ip), interface.network.prefixlen)

    def to_json(self) -> list[Any]:
        return [self.value, self.prefix]


@dataclass(frozen=True)
class Ternary:
    value: Any
    mask: Any

    def __post_init__(self) -> None:
        if self.value is None or self.mask is None:
            raise FlowError("ternary value and mask must not be None")

    def to_json(self) -> list[Any]:
        return [self.value, self.mask]


@dataclass(frozen=True)
class Range:
    low: Any
    high: Any

    def __post_init__(self) -> None:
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
        return [self.low, self.high]


@dataclass(frozen=True)
class OptionalMatch:
    value: Any | None = None

    def to_json(self) -> Any:
        return self.value


@dataclass(frozen=True)
class ValidMatch:
    value: bool

    def __post_init__(self) -> None:
        if not isinstance(self.value, bool):
            raise FlowError("valid match value must be bool")

    def to_json(self) -> bool:
        return self.value


def serialize_match_value(value: Any) -> Any:
    if isinstance(value, (Lpm, Ternary, Range, OptionalMatch, ValidMatch)):
        return value.to_json()
    if isinstance(value, tuple):
        return list(value)
    return value
