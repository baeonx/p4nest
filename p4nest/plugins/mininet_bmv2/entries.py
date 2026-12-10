"""mininet-bmv2 的 P4Runtime 表项编解码与 DTO 映射。

Responsibilities:
    - 编码表项、动作与 action profile member/group。
    - 解码 P4Runtime 返回的表项与 action profile。
    - 把 DTO 与 flows.records 的字典表示互相转换。

Boundaries:
    - 标量值编解码位于 ``codec``，匹配字段编解码位于 ``match``。
    - 只处理 protobuf 与 ``model.table`` DTO。
    - 不建立连接、不发送 RPC；传输属于 ``controller``。
    - 模块导入依赖 protobuf，仅由插件路径使用。

Thread safety:
    - 纯函数；无共享可变状态。
"""

from __future__ import annotations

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
from .codec import (
    decode_value,
    encode_int,
    encode_value,
    parse_lpm,
    parse_optional,
    parse_range,
    parse_ternary,
    parse_valid,
)
from .match import build_match_field, match_type_name, read_match_fields
from .p4info import P4InfoHelper


def build_action(
    action: p4info_pb2.Action, params: Mapping[str, Any]
) -> p4runtime_pb2.Action:
    """把动作参数编码成 P4Runtime ``Action``。

    Args:
        action: P4Info 中的动作定义。
        params: 参数名到值的映射，必须与动作定义完全一致。

    Returns:
        带 action id 与已编码参数的 ``Action``。

    Raises:
        ControlPlaneError: 参数不是映射，或存在缺失、未知参数。
    """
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
    """把一条表项 spec 编码成 P4Runtime ``TableEntry``。

    Args:
        spec: 待写入的表项。
        p4info: P4Info 查询器。
        for_delete: 为 ``True`` 时只编码定位字段，不要求动作。

    Returns:
        可直接用于写请求的 ``TableEntry``。

    Raises:
        ControlPlaneError: 表名、匹配字段、动作或优先级不合法。

    Side effects:
        无；返回新的 protobuf 消息。
    """
    if not isinstance(spec.table, str) or not spec.table:
        raise ControlPlaneError("table name must not be empty")
    table = p4info.table(spec.table)
    entry = p4runtime_pb2.TableEntry(table_id=table.preamble.id)
    implementation_id = getattr(table, "implementation_id", 0)

    if spec.default_action:
        _apply_default_action(spec, entry)
    else:
        _apply_match(spec, table, entry)
        _apply_priority(spec, table, entry)

    if not for_delete:
        _apply_action_source(spec, entry, p4info, implementation_id)

    return entry


def _apply_default_action(
    spec: TableEntrySpec, entry: p4runtime_pb2.TableEntry
) -> None:
    """标记默认动作表项，并拒绝匹配字段或 action profile 引用。"""
    if spec.match:
        raise ControlPlaneError(
            f"table {spec.table}: default action must not have match fields"
        )
    if spec.action_profile_member_id is not None or spec.action_profile_group_id is not None:
        raise ControlPlaneError(
            f"table {spec.table}: default action must use a direct action"
        )
    entry.is_default_action = True


def _apply_match(
    spec: TableEntrySpec,
    table: p4info_pb2.Table,
    entry: p4runtime_pb2.TableEntry,
) -> None:
    """校验并编码匹配字段。

    Args:
        spec: 待写入的表项。
        table: 表项的 P4Info 定义。
        entry: 目标 ``TableEntry``，匹配字段会被就地追加。

    Raises:
        ControlPlaneError: 匹配字段不是映射，或存在未知、缺失字段。
    """
    if not isinstance(spec.match, Mapping):
        raise ControlPlaneError(f"table {spec.table}: match must be a mapping")
    fields = {field.name: field for field in table.match_fields}
    provided = set(spec.match)
    unknown = provided.difference(fields)
    if unknown:
        raise ControlPlaneError(
            f"table {spec.table}: unknown match fields {sorted(unknown)}"
        )
    for field in table.match_fields:
        if field.name not in provided and match_type_name(field) != "OPTIONAL":
            raise ControlPlaneError(
                f"table {spec.table}: missing match field {field.name}"
            )
    for name, value in spec.match.items():
        match = build_match_field(fields[name], value)
        if match is not None:
            entry.match.append(match)


def _apply_priority(
    spec: TableEntrySpec,
    table: p4info_pb2.Table,
    entry: p4runtime_pb2.TableEntry,
) -> None:
    """为 TERNARY/RANGE 表写入正整数优先级。

    Raises:
        ControlPlaneError: 表需要优先级但 ``spec.priority`` 缺失或非正。
    """
    needs_priority = any(
        match_type_name(field) in ("TERNARY", "RANGE")
        for field in table.match_fields
    )
    if not needs_priority:
        return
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


def _apply_action_source(
    spec: TableEntrySpec,
    entry: p4runtime_pb2.TableEntry,
    p4info: P4InfoHelper,
    implementation_id: int,
) -> None:
    """编码直接动作或 action profile 引用。

    Args:
        spec: 待写入的表项。
        entry: 目标 ``TableEntry``，动作会被就地写入。
        p4info: P4Info 查询器。
        implementation_id: 表绑定的 action profile id；``0`` 表示未绑定。

    Raises:
        ControlPlaneError: 动作来源不唯一、与 action profile 不匹配，
            或 member/group id 为负数。
    """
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
    uses_profile = (
        spec.action_profile_member_id is not None
        or spec.action_profile_group_id is not None
    )
    if uses_profile and not implementation_id:
        raise ControlPlaneError(
            f"table {spec.table}: does not use an action profile"
        )
    if not uses_profile and implementation_id:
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


def _decode_action(
    action: p4runtime_pb2.Action,
    p4info: P4InfoHelper,
) -> tuple[p4info_pb2.Action, dict[str, Any]]:
    """解码 P4Runtime 动作为 P4Info 定义与参数名映射。

    Args:
        action: 待解码的 ``Action``。
        p4info: P4Info 查询器。

    Returns:
        动作定义和参数名到解码值的映射。

    Raises:
        ControlPlaneError: 动作或参数 id 不在 P4Info 中。
    """
    definition = p4info.action_by_id(action.action_id)
    params: dict[str, Any] = {}
    for param in action.params:
        param_def = p4info.action_param_by_id(definition.preamble.id, param.param_id)
        params[param_def.name] = decode_value(param.value, param_def.bitwidth)
    return definition, params


def view_from_table_entry(
    entry: p4runtime_pb2.TableEntry,
    p4info: P4InfoHelper,
) -> TableEntryView:
    """把 P4Runtime ``TableEntry`` 解码成 ``TableEntryView``。

    Args:
        entry: P4Runtime 返回的表项。
        p4info: P4Info 查询器。

    Returns:
        表名、匹配值、动作与 action profile 引用的视图。

    Raises:
        ControlPlaneError: 表或字段不在 P4Info 中。
    """
    table = p4info.table_by_id(entry.table_id)
    match_values = read_match_fields(entry, entry.table_id, p4info)

    action_name = ""
    params: dict[str, Any] = {}
    member_id: int | None = None
    group_id: int | None = None
    if entry.HasField("action"):
        action_type = entry.action.WhichOneof("type")
        if action_type == "action":
            action, params = _decode_action(entry.action.action, p4info)
            action_name = action.preamble.name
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


def build_action_profile_member(
    member: ActionProfileMemberSpec, p4info: P4InfoHelper
) -> p4runtime_pb2.ActionProfileMember:
    """把 action profile member 编码成 P4Runtime 消息。

    Args:
        member: member 的 action profile、id、动作与参数。
        p4info: P4Info 查询器。

    Returns:
        可直接用于写请求的 ``ActionProfileMember``。

    Raises:
        ControlPlaneError: action profile 或动作不在 P4Info 中。
    """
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
    """把 action profile group 编码成 P4Runtime 消息。

    Args:
        group: group 的 action profile、id、成员与可选最大容量。
        p4info: P4Info 查询器。

    Returns:
        可直接用于写请求的 ``ActionProfileGroup``。

    Raises:
        ControlPlaneError: action profile 不在 P4Info 中。
    """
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
    """把 P4Runtime ``ActionProfileMember`` 解码成视图。

    Args:
        message: P4Runtime 返回的 member。
        p4info: P4Info 查询器。

    Returns:
        action profile 名、member id、动作名与参数。

    Raises:
        ControlPlaneError: action profile、动作或参数 id 不在 P4Info 中。
    """
    profile = p4info.action_profile_by_id(message.action_profile_id)
    action, params = _decode_action(message.action, p4info)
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
    """把 P4Runtime ``ActionProfileGroup`` 解码成视图。

    Args:
        message: P4Runtime 返回的 group。
        p4info: P4Info 查询器。

    Returns:
        action profile 名、group id、成员与最大容量。
        ``max_size`` 为 ``0`` 时映射为 ``None``。

    Raises:
        ControlPlaneError: action profile id 不在 P4Info 中。
    """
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
    "decode_value",
    "encode_int",
    "encode_value",
    "entry_from_dict",
    "entry_to_dict",
    "group_from_dict",
    "group_to_dict",
    "member_from_dict",
    "member_to_dict",
    "parse_lpm",
    "parse_optional",
    "parse_range",
    "parse_ternary",
    "parse_valid",
    "update_from_dict",
    "update_to_dict",
    "view_from_action_profile_group",
    "view_from_action_profile_member",
    "view_from_table_entry",
    "view_to_dict",
]
