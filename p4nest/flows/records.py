"""``flows.json`` 与控制协议中的记录读写。

Responsibilities:
    - 把表项、member、group 值对象与 JSON 记录互相转换。
    - 保持旧格式的字段名、默认权重与可选字段。

Boundaries:
    - 只处理纯字典，不解析文件、不连接交换机。
    - 不依赖 protobuf、具体控制器或 Mininet。

Thread safety:
    - 纯函数，无共享状态。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..model.errors import ControlPlaneError
from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    GroupMember,
    TableEntrySpec,
    TableEntryView,
    TableUpdate,
)


def entry_to_dict(entry: TableEntrySpec) -> dict[str, Any]:
    """把一条表项转成运行时控制记录。

    Args:
        entry: 要序列化的表项。

    Returns:
        含表名、匹配、动作与 action profile 引用的字典。

    Raises:
        ControlPlaneError: ``entry`` 不是 :class:`TableEntrySpec`。
    """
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
    """从运行时控制记录解析一条表项。

    Args:
        data: 待解析的映射。

    Returns:
        校验后的表项值对象。

    Raises:
        ControlPlaneError: 字段类型、必填字段或引用值不合法。
    """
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
    """把一次表项更新转成运行时控制记录。

    Args:
        update: 要序列化的更新。

    Returns:
        含 ``type`` 与 ``entry`` 的字典。
    """
    return {"type": update.kind, "entry": entry_to_dict(update.entry)}


def update_from_dict(data: Any) -> TableUpdate:
    """从运行时控制记录解析一次表项更新。

    Args:
        data: 待解析的映射。

    Returns:
        校验后的更新值对象。

    Raises:
        ControlPlaneError: 更新类型未知或表项记录不合法。
    """
    if not isinstance(data, Mapping):
        raise ControlPlaneError("update must be a mapping")
    kind = data.get("type")
    if kind not in ("insert", "modify", "delete"):
        raise ControlPlaneError(f"unsupported update type: {kind!r}")
    entry = entry_from_dict(data.get("entry"))
    return TableUpdate(kind, entry)


def view_to_dict(view: TableEntryView) -> dict[str, Any]:
    """把设备读回的只读视图转成运行时控制记录。

    Args:
        view: 设备返回的表项视图。

    Returns:
        含 ``default`` 与 action profile 引用的字典。
    """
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


def member_to_dict(member: ActionProfileMemberSpec) -> dict[str, Any]:
    """把一个 member 转成 ``flows.json`` 记录。

    Args:
        member: 要序列化的 member。

    Returns:
        含 ``type``、``action_profile``、``member_id`` 与动作字段的字典。
    """
    return {
        "type": "member",
        "action_profile": member.action_profile,
        "member_id": member.member_id,
        "action": member.action,
        "params": dict(member.params),
    }


def member_from_dict(data: Any) -> ActionProfileMemberSpec:
    """从 ``flows.json`` 记录解析一个 member。

    Args:
        data: 待解析的映射。

    Returns:
        校验后的 member 值对象。

    Raises:
        ControlPlaneError: 记录类型、字段类型或必填字段不合法。
    """
    if not isinstance(data, Mapping):
        raise ControlPlaneError("member must be a mapping")
    member_type = data.get("type", "member")
    if member_type != "member":
        raise ControlPlaneError(f"expected member record, got {member_type!r}")
    profile = data.get("action_profile")
    member_id = data.get("member_id")
    action = data.get("action")
    params = data.get("params", {})
    if not isinstance(params, Mapping):
        raise ControlPlaneError("member params must be a mapping")
    return ActionProfileMemberSpec(
        action_profile=profile,
        member_id=member_id,
        action=action,
        params=dict(params),
    )


def group_to_dict(group: ActionProfileGroupSpec) -> dict[str, Any]:
    """把一个 group 转成 ``flows.json`` 记录。

    权重全为 1 时省略 ``weights``，未设置 ``max_size`` 时省略该字段，
    以保持旧文件的最小形态。

    Args:
        group: 要序列化的 group。

    Returns:
        含 ``type``、``action_profile``、``group_id`` 与成员字段的字典。
    """
    record: dict[str, Any] = {
        "type": "group",
        "action_profile": group.action_profile,
        "group_id": group.group_id,
        "members": [member.member_id for member in group.members],
    }
    weights = [member.weight for member in group.members]
    if any(weight != 1 for weight in weights):
        record["weights"] = weights
    if group.max_size is not None:
        record["max_size"] = group.max_size
    return record


def group_from_dict(data: Any) -> ActionProfileGroupSpec:
    """从 ``flows.json`` 记录解析一个 group。

    Args:
        data: 待解析的映射。

    Returns:
        校验后的 group 值对象；缺失权重时默认为 1。

    Raises:
        ControlPlaneError: 记录类型、成员列表或权重不合法。
    """
    if not isinstance(data, Mapping):
        raise ControlPlaneError("group must be a mapping")
    group_type = data.get("type", "group")
    if group_type != "group":
        raise ControlPlaneError(f"expected group record, got {group_type!r}")
    profile = data.get("action_profile")
    group_id = data.get("group_id")
    raw_members = data.get("members", [])
    raw_weights = data.get("weights")
    max_size = data.get("max_size")
    if not isinstance(raw_members, list) or not all(
        isinstance(item, int) and not isinstance(item, bool) for item in raw_members
    ):
        raise ControlPlaneError("group members must be a list of member ids")
    if raw_weights is None:
        weights = [1] * len(raw_members)
    else:
        if not isinstance(raw_weights, list) or len(raw_weights) != len(raw_members):
            raise ControlPlaneError("group weights must match members length")
        if not all(
            isinstance(item, int) and not isinstance(item, bool) for item in raw_weights
        ):
            raise ControlPlaneError("group weights must be integers")
        weights = list(raw_weights)
    return ActionProfileGroupSpec(
        action_profile=profile,
        group_id=group_id,
        members=tuple(
            GroupMember(member_id=member_id, weight=weight)
            for member_id, weight in zip(raw_members, weights)
        ),
        max_size=max_size,
    )


__all__ = [
    "entry_from_dict",
    "entry_to_dict",
    "group_from_dict",
    "group_to_dict",
    "member_from_dict",
    "member_to_dict",
    "update_from_dict",
    "update_to_dict",
    "view_to_dict",
]
