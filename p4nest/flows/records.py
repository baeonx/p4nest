"""``flows.json`` 中 action profile 记录的读写。

Responsibilities:
    - 把 member/group 值对象与 JSON 记录互相转换。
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

from ..errors import ControlPlaneError
from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    GroupMember,
)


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
    "group_from_dict",
    "group_to_dict",
    "member_from_dict",
    "member_to_dict",
]
