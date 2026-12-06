from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .errors import TrafficError


def _coerce_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise TrafficError(f"field {field}: value must be an unsigned integer")
    if isinstance(value, str):
        try:
            value = int(value, 0)
        except ValueError as exc:
            raise TrafficError(f"field {field}: invalid integer {value!r}") from exc
    if not isinstance(value, int) or value < 0:
        raise TrafficError(f"field {field}: value must be an unsigned integer")
    return value


@dataclass(frozen=True)
class Header:
    name: str
    fields: tuple[tuple[str, int], ...]

    def __init__(
        self,
        name: str,
        fields: Mapping[str, int] | None = None,
        **kwargs: int,
    ) -> None:
        if not isinstance(name, str) or not name:
            raise TrafficError("header name must not be empty")
        if fields is not None and kwargs:
            raise TrafficError("use either a fields mapping or keyword widths")
        raw = dict(fields or kwargs)
        if not raw:
            raise TrafficError(f"header {name}: fields must not be empty")
        normalized: list[tuple[str, int]] = []
        seen: set[str] = set()
        for field, width in raw.items():
            if not isinstance(field, str) or not field:
                raise TrafficError(f"header {name}: field name must not be empty")
            if field in seen:
                raise TrafficError(f"header {name}: duplicate field {field}")
            if isinstance(width, bool) or not isinstance(width, int) or width <= 0:
                raise TrafficError(f"header {name}.{field}: invalid bit width")
            seen.add(field)
            normalized.append((field, width))
        total = sum(width for _, width in normalized)
        if total % 8 != 0:
            raise TrafficError(
                f"header {name}: total bit width {total} is not a multiple of 8; "
                "add an explicit padding field"
            )
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "fields", tuple(normalized))

    @property
    def bit_length(self) -> int:
        return sum(width for _, width in self.fields)

    @property
    def byte_length(self) -> int:
        return self.bit_length // 8

    def encode(self, values: Mapping[str, Any]) -> bytes:
        widths = dict(self.fields)
        unknown = set(values).difference(widths)
        if unknown:
            raise TrafficError(
                f"header {self.name}: unknown fields {sorted(unknown)}"
            )
        missing = set(widths).difference(values)
        if missing:
            raise TrafficError(
                f"header {self.name}: missing fields {sorted(missing)}"
            )
        acc = 0
        for field, width in self.fields:
            value = _coerce_int(values[field], field)
            if value >= (1 << width):
                raise TrafficError(
                    f"header {self.name}.{field}: {value} does not fit in {width} bits"
                )
            acc = (acc << width) | value
        return acc.to_bytes(self.byte_length, "big")

    def decode(self, data: bytes) -> dict[str, int]:
        if len(data) != self.byte_length:
            raise TrafficError(
                f"header {self.name}: expected {self.byte_length} bytes, got {len(data)}"
            )
        acc = int.from_bytes(data, "big")
        result: dict[str, int] = {}
        remaining = self.bit_length
        for field, width in self.fields:
            remaining -= width
            result[field] = (acc >> remaining) & ((1 << width) - 1)
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "fields": {field: width for field, width in self.fields},
        }
