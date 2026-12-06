from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from p4.config.v1 import p4info_pb2
from p4.v1 import p4runtime_pb2

from ..errors import ControlPlaneError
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


@dataclass(frozen=True)
class TableEntrySpec:
    table: str
    match: Mapping[str, Any] = field(default_factory=dict)
    action: str | None = None
    params: Mapping[str, Any] = field(default_factory=dict)
    priority: int | None = None
    default_action: bool = False
    action_profile_member_id: int | None = None
    action_profile_group_id: int | None = None


@dataclass(frozen=True)
class TableEntryView:
    table: str
    match: Mapping[str, Any]
    action: str
    params: Mapping[str, Any]
    priority: int | None = None
    default: bool = False
    action_profile_member_id: int | None = None
    action_profile_group_id: int | None = None


@dataclass(frozen=True)
class TableUpdate:
    kind: str
    entry: TableEntrySpec

    def __post_init__(self) -> None:
        if self.kind not in ("insert", "modify", "delete"):
            raise ControlPlaneError(
                f"unsupported table update kind: {self.kind!r}"
            )
        if not isinstance(self.entry, TableEntrySpec):
            raise ControlPlaneError("update entry must be a TableEntrySpec")

    @classmethod
    def insert(cls, entry: TableEntrySpec) -> "TableUpdate":
        return cls("insert", entry)

    @classmethod
    def modify(cls, entry: TableEntrySpec) -> "TableUpdate":
        return cls("modify", entry)

    @classmethod
    def delete(cls, entry: TableEntrySpec) -> "TableUpdate":
        return cls("delete", entry)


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


def entry_to_dict(entry: TableEntrySpec) -> dict[str, Any]:
    if not isinstance(entry, TableEntrySpec):
        raise ControlPlaneError("entry must be a TableEntrySpec")
    return {
        "table": entry.table,
        "match": dict(entry.match),
        "action": entry.action,
        "params": dict(entry.params),
        "priority": entry.priority,
        "default_action": entry.default_action,
        "action_profile_member_id": entry.action_profile_member_id,
        "action_profile_group_id": entry.action_profile_group_id,
    }


def entry_from_dict(data: Any) -> TableEntrySpec:
    if not isinstance(data, Mapping):
        raise ControlPlaneError("entry must be a mapping")
    table = data.get("table")
    if not isinstance(table, str) or not table:
        raise ControlPlaneError("entry table must be a non-empty string")
    match = data.get("match", {})
    params = data.get("params", {})
    action = data.get("action")
    priority = data.get("priority")
    default_action = data.get("default_action", False)
    action_profile_member_id = data.get("action_profile_member_id")
    action_profile_group_id = data.get("action_profile_group_id")
    if not isinstance(match, Mapping):
        raise ControlPlaneError("entry match must be a mapping")
    if not isinstance(params, Mapping):
        raise ControlPlaneError("entry params must be a mapping")
    if action is not None and (not isinstance(action, str) or not action):
        raise ControlPlaneError("entry action must be a non-empty string")
    if priority is not None and (
        isinstance(priority, bool) or not isinstance(priority, int)
    ):
        raise ControlPlaneError("entry priority must be an integer")
    if not isinstance(default_action, bool):
        raise ControlPlaneError("entry default_action must be bool")
    for label, value in (
        ("action_profile_member_id", action_profile_member_id),
        ("action_profile_group_id", action_profile_group_id),
    ):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise ControlPlaneError(f"entry {label} must be a non-negative integer")
    return TableEntrySpec(
        table=table,
        match=dict(match),
        action=action,
        params=dict(params),
        priority=priority,
        default_action=default_action,
        action_profile_member_id=action_profile_member_id,
        action_profile_group_id=action_profile_group_id,
    )


def update_to_dict(update: TableUpdate) -> dict[str, Any]:
    return {"type": update.kind, "entry": entry_to_dict(update.entry)}


def update_from_dict(data: Any) -> TableUpdate:
    if not isinstance(data, Mapping):
        raise ControlPlaneError("update must be a mapping")
    kind = data.get("type")
    if kind not in ("insert", "modify", "delete"):
        raise ControlPlaneError(f"unsupported update type: {kind!r}")
    entry = entry_from_dict(data.get("entry"))
    return TableUpdate(kind, entry)


def view_to_dict(view: TableEntryView) -> dict[str, Any]:
    return {
        "table": view.table,
        "match": dict(view.match),
        "action": view.action,
        "params": dict(view.params),
        "priority": view.priority,
        "default": view.default,
        "action_profile_member_id": view.action_profile_member_id,
        "action_profile_group_id": view.action_profile_group_id,
    }
