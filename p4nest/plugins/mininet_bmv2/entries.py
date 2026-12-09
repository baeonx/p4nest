"""mininet-bmv2 的 P4Runtime 编解码与 DTO 映射。

Responsibilities:
    - 编码表项、动作、member/group 与匹配字段。
    - 解码 P4Runtime 返回的 match 和 action 数据。
    - 把 DTO 与 flows.records 的字典表示互相转换。

Boundaries:
    - 只处理 protobuf 与 ``model.table`` DTO。
    - 不建立连接、不发送 RPC；传输属于 ``controller``。
    - 模块导入依赖 protobuf，仅由插件路径使用。

Thread safety:
    - 纯函数；无共享可变状态。
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from typing import Any

from p4.config.v1 import p4info_pb2
from p4.v1 import p4runtime_pb2

from ...flows.records import (
    entry_from_dict,
    entry_to_dict,
    group_from_dict,
    group_to_dict,
    member_from_dict,
    member_to_dict,
    update_from_dict,
    update_to_dict,
    view_to_dict,
)
from ...model.errors import ControlPlaneError
from ...model.table import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    ActionProfileUpdate,
    GroupMember,
    TableEntrySpec,
    TableEntryView,
    TableUpdate,
)
from .p4info import P4InfoHelper

_MAC_RE = re.compile(r"^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def _byte_width(bitwidth: int) -> int:
    if not isinstance(bitwidth, int) or isinstance(bitwidth, bool) or bitwidth <= 0:
        raise ControlPlaneError(f"invalid bitwidth: {bitwidth!r}")
    return (bitwidth + 7) // 8


def _fit_bytes(data: bytes, bitwidth: int) -> bytes:
    width = _byte_width(bitwidth)
    if len(data) > width:
        raise ControlPlaneError(
            f"value uses {len(data)} bytes, but bitwidth {bitwidth} needs at most {width}"
        )
    return data.rjust(width, b"\x00")


def _encode_text(text: str, bitwidth: int) -> bytes:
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
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ControlPlaneError(f"{label} value must be a two-item list or tuple")
    return value[0], value[1]


def parse_lpm(value: Any, bitwidth: int) -> tuple[bytes, int]:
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
    base, mask = _pair(value, "ternary")
    return encode_value(base, bitwidth), encode_value(mask, bitwidth)


def parse_range(value: Any, bitwidth: int) -> tuple[bytes, bytes]:
    low, high = _pair(value, "range")
    return encode_value(low, bitwidth), encode_value(high, bitwidth)


def parse_optional(value: Any, bitwidth: int) -> bytes:
    if value is None:
        return b""
    return encode_value(value, bitwidth)


def parse_valid(value: Any) -> bytes:
    if isinstance(value, bool):
        return b"\x01" if value else b"\x00"
    raise ControlPlaneError(f"valid match value must be bool, got {value!r}")

def _match_type_name(field: p4info_pb2.MatchField) -> str:
    which = field.WhichOneof("match")
    if which == "match_type":
        return p4info_pb2.MatchField.MatchType.Name(field.match_type)
    if which == "other_match_type":
        return field.other_match_type.upper()
    return "UNSPECIFIED"


def _build_match_field(
    field: p4info_pb2.MatchField, value: Any
) -> p4runtime_pb2.FieldMatch | None:
    match = p4runtime_pb2.FieldMatch(field_id=field.id)
    match_type = _match_type_name(field)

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


def build_action(
    action: p4info_pb2.Action, params: Mapping[str, Any]
) -> p4runtime_pb2.Action:
    if not isinstance(params, Mapping):
        raise ControlPlaneError(
            f"action {action.preamble.name}: params must be a mapping"
        )
    known = {param.name: param for param in action.params}
    unknown = set(params).difference(known)
    if unknown:
        raise ControlPlaneError(
            f"action {action.preamble.name}: unknown parameters {sorted(unknown)}"
        )
    missing = set(known).difference(params)
    if missing:
        raise ControlPlaneError(
            f"action {action.preamble.name}: missing parameters {sorted(missing)}"
        )

    message = p4runtime_pb2.Action(action_id=action.preamble.id)
    for name, value in params.items():
        param = known[name]
        message.params.add(
            param_id=param.id,
            value=encode_value(value, param.bitwidth),
        )
    return message


def build_table_entry(
    spec: TableEntrySpec,
    p4info: P4InfoHelper,
    *,
    for_delete: bool = False,
) -> p4runtime_pb2.TableEntry:
    if not isinstance(spec.table, str) or not spec.table:
        raise ControlPlaneError("table name must not be empty")
    table = p4info.table(spec.table)
    entry = p4runtime_pb2.TableEntry(table_id=table.preamble.id)
    implementation_id = getattr(table, "implementation_id", 0)

    if spec.default_action:
        if spec.match:
            raise ControlPlaneError(
                f"table {spec.table}: default action must not have match fields"
            )
        if spec.action_profile_member_id is not None or spec.action_profile_group_id is not None:
            raise ControlPlaneError(
                f"table {spec.table}: default action must use a direct action"
            )
        entry.is_default_action = True
    else:
        if not isinstance(spec.match, Mapping):
            raise ControlPlaneError(
                f"table {spec.table}: match must be a mapping"
            )
        fields = {field.name: field for field in table.match_fields}
        provided = set(spec.match)
        unknown = provided.difference(fields)
        if unknown:
            raise ControlPlaneError(
                f"table {spec.table}: unknown match fields {sorted(unknown)}"
            )
        for field in table.match_fields:
            if field.name not in provided and _match_type_name(field) != "OPTIONAL":
                raise ControlPlaneError(
                    f"table {spec.table}: missing match field {field.name}"
                )
        for name, value in spec.match.items():
            match = _build_match_field(fields[name], value)
            if match is not None:
                entry.match.append(match)

        needs_priority = any(
            _match_type_name(field) in ("TERNARY", "RANGE")
            for field in table.match_fields
        )
        if needs_priority:
            if (
                spec.priority is None
                or isinstance(spec.priority, bool)
                or not isinstance(spec.priority, int)
                or spec.priority <= 0
            ):
                raise ControlPlaneError(
                    f"table {spec.table}: positive priority is required"
                )
            entry.priority = spec.priority

    if not for_delete:
        selected = [
            spec.action is not None,
            spec.action_profile_member_id is not None,
            spec.action_profile_group_id is not None,
        ]
        if sum(selected) != 1:
            raise ControlPlaneError(
                f"table {spec.table}: exactly one of action, "
                "action_profile_member_id, action_profile_group_id is required"
            )
        if spec.action_profile_member_id is not None or spec.action_profile_group_id is not None:
            if not implementation_id:
                raise ControlPlaneError(
                    f"table {spec.table}: does not use an action profile"
                )
        elif implementation_id:
            raise ControlPlaneError(
                f"table {spec.table}: requires action profile member/group"
            )
        if spec.action_profile_member_id is not None:
            if spec.action_profile_member_id < 0:
                raise ControlPlaneError(
                    f"table {spec.table}: action_profile_member_id must be >= 0"
                )
            entry.action.action_profile_member_id = spec.action_profile_member_id
        elif spec.action_profile_group_id is not None:
            if spec.action_profile_group_id < 0:
                raise ControlPlaneError(
                    f"table {spec.table}: action_profile_group_id must be >= 0"
                )
            entry.action.action_profile_group_id = spec.action_profile_group_id
        else:
            action = p4info.action(spec.action or "")
            entry.action.action.CopyFrom(build_action(action, spec.params or {}))

    return entry


def view_from_table_entry(
    entry: p4runtime_pb2.TableEntry,
    p4info: P4InfoHelper,
) -> TableEntryView:
    table = p4info.table_by_id(entry.table_id)
    match_values: dict[str, Any] = {}
    for field_match in entry.match:
        field = p4info.match_field_by_id(entry.table_id, field_match.field_id)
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

    action_name = ""
    params: dict[str, Any] = {}
    member_id: int | None = None
    group_id: int | None = None
    if entry.HasField("action"):
        action_type = entry.action.WhichOneof("type")
        if action_type == "action":
            action = p4info.action_by_id(entry.action.action.action_id)
            action_name = action.preamble.name
            for param in entry.action.action.params:
                definition = p4info.action_param_by_id(
                    action.preamble.id, param.param_id
                )
                params[definition.name] = decode_value(
                    param.value, definition.bitwidth
                )
        elif action_type == "action_profile_member_id":
            member_id = entry.action.action_profile_member_id
        elif action_type == "action_profile_group_id":
            group_id = entry.action.action_profile_group_id

    return TableEntryView(
        table=table.preamble.name,
        match=match_values,
        action=action_name,
        params=params,
        priority=entry.priority or None,
        default=entry.is_default_action,
        action_profile_member_id=member_id,
        action_profile_group_id=group_id,
    )


__all__ = [
    "ActionProfileGroupSpec",
    "ActionProfileGroupView",
    "ActionProfileMemberSpec",
    "ActionProfileMemberView",
    "ActionProfileUpdate",
    "GroupMember",
    "TableEntrySpec",
    "TableEntryView",
    "TableUpdate",
    "build_action",
    "build_action_profile_group",
    "build_action_profile_member",
    "build_table_entry",
    "entry_from_dict",
    "entry_to_dict",
    "group_from_dict",
    "group_to_dict",
    "member_from_dict",
    "member_to_dict",
    "update_from_dict",
    "update_to_dict",
    "view_from_action_profile_group",
    "view_from_action_profile_member",
    "view_from_table_entry",
    "view_to_dict",
]


def build_action_profile_member(
    member: ActionProfileMemberSpec, p4info: P4InfoHelper
) -> p4runtime_pb2.ActionProfileMember:
    profile = p4info.action_profile(member.action_profile)
    action = p4info.action(member.action)
    return p4runtime_pb2.ActionProfileMember(
        action_profile_id=profile.preamble.id,
        member_id=member.member_id,
        action=build_action(action, member.params),
    )


def build_action_profile_group(
    group: ActionProfileGroupSpec, p4info: P4InfoHelper
) -> p4runtime_pb2.ActionProfileGroup:
    profile = p4info.action_profile(group.action_profile)
    message = p4runtime_pb2.ActionProfileGroup(
        action_profile_id=profile.preamble.id,
        group_id=group.group_id,
    )
    if group.max_size is not None:
        message.max_size = group.max_size
    for member in group.members:
        message.members.add(
            member_id=member.member_id,
            weight=member.weight,
        )
    return message


def view_from_action_profile_member(
    message: p4runtime_pb2.ActionProfileMember,
    p4info: P4InfoHelper,
) -> ActionProfileMemberView:
    profile = p4info.action_profile_by_id(message.action_profile_id)
    action = p4info.action_by_id(message.action.action_id)
    params: dict[str, Any] = {}
    for param in message.action.params:
        definition = p4info.action_param_by_id(action.preamble.id, param.param_id)
        params[definition.name] = decode_value(param.value, definition.bitwidth)
    return ActionProfileMemberView(
        action_profile=profile.preamble.name,
        member_id=message.member_id,
        action=action.preamble.name,
        params=params,
    )


def view_from_action_profile_group(
    message: p4runtime_pb2.ActionProfileGroup,
    p4info: P4InfoHelper,
) -> ActionProfileGroupView:
    profile = p4info.action_profile_by_id(message.action_profile_id)
    return ActionProfileGroupView(
        action_profile=profile.preamble.name,
        group_id=message.group_id,
        members=tuple(
            GroupMember(member_id=member.member_id, weight=member.weight)
            for member in message.members
        ),
        max_size=message.max_size or None,
    )
