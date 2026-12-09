"""P4Runtime 匹配字段的编解码。"""

from __future__ import annotations

from typing import Any

from p4.config.v1 import p4info_pb2
from p4.v1 import p4runtime_pb2

from ...model.errors import ControlPlaneError
from .codec import (
    decode_value,
    encode_value,
    parse_lpm,
    parse_optional,
    parse_range,
    parse_ternary,
    parse_valid,
)
from .p4info import P4InfoHelper


def match_type_name(field: p4info_pb2.MatchField) -> str:
    """返回匹配字段在 P4Info 中声明的类型名。

    Args:
        field: P4Info 中的匹配字段定义。

    Returns:
        ``EXACT``、``LPM``、``TERNARY`` 等类型名；未知时返回 ``UNSPECIFIED``。
    """
    which = field.WhichOneof("match")
    if which == "match_type":
        return p4info_pb2.MatchField.MatchType.Name(field.match_type)
    if which == "other_match_type":
        return field.other_match_type.upper()
    return "UNSPECIFIED"


def build_match_field(
    field: p4info_pb2.MatchField,
    value: Any,
) -> p4runtime_pb2.FieldMatch | None:
    """把一条匹配值编码成 P4Runtime ``FieldMatch``。

    Args:
        field: P4Info 中的匹配字段定义。
        value: 用户提供的匹配值。

    Returns:
        编码后的字段匹配；optional 字段的 ``None`` 返回 ``None``。

    Raises:
        ControlPlaneError: 匹配类型不支持，或值无法编码。
    """
    match = p4runtime_pb2.FieldMatch(field_id=field.id)
    match_type = match_type_name(field)

    if match_type == "EXACT":
        match.exact.value = encode_value(value, field.bitwidth)
    elif match_type == "LPM":
        raw, prefix = parse_lpm(value, field.bitwidth)
        match.lpm.value = raw
        match.lpm.prefix_len = prefix
    elif match_type == "TERNARY":
        raw, mask = parse_ternary(value, field.bitwidth)
        match.ternary.value = raw
        match.ternary.mask = mask
    elif match_type == "RANGE":
        low, high = parse_range(value, field.bitwidth)
        match.range.low = low
        match.range.high = high
    elif match_type == "OPTIONAL":
        if value is None:
            return None
        match.optional.value = parse_optional(value, field.bitwidth)
    elif match_type == "VALID":
        match.exact.value = parse_valid(value)
    else:
        raise ControlPlaneError(
            f"unsupported match type {match_type!r} for field {field.name}"
        )
    return match


def read_match_fields(
    entry: p4runtime_pb2.TableEntry,
    table_id: int,
    p4info: P4InfoHelper,
) -> dict[str, Any]:
    """解码表项里的所有匹配字段。

    Args:
        entry: P4Runtime 返回的表项。
        table_id: 表项所属表的 P4Info ID。
        p4info: P4Info 查询器。

    Returns:
        字段名到解码值的映射；optional 空值解码为 ``None``。
    """
    match_values: dict[str, Any] = {}
    for field_match in entry.match:
        field = p4info.match_field_by_id(table_id, field_match.field_id)
        which = field_match.WhichOneof("field_match_type")
        if which == "exact":
            value: Any = decode_value(field_match.exact.value, field.bitwidth)
        elif which == "lpm":
            value = (
                decode_value(field_match.lpm.value, field.bitwidth),
                field_match.lpm.prefix_len,
            )
        elif which == "ternary":
            value = (
                decode_value(field_match.ternary.value, field.bitwidth),
                decode_value(field_match.ternary.mask, field.bitwidth),
            )
        elif which == "range":
            value = (
                decode_value(field_match.range.low, field.bitwidth),
                decode_value(field_match.range.high, field.bitwidth),
            )
        elif which == "optional":
            value = (
                None
                if not field_match.optional.value
                else decode_value(field_match.optional.value, field.bitwidth)
            )
        elif which == "other":
            value = bytes(field_match.other.value)
        else:
            value = None
        match_values[field.name] = value
    return match_values


__all__ = ["build_match_field", "match_type_name", "read_match_fields"]
