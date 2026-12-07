from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from p4.v1 import p4runtime_pb2

from ..errors import ControlPlaneError
from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    ActionProfileUpdate,
    GroupMember,
)
from .codec import decode_value
from .entry import build_action
from .p4info import P4InfoHelper


def member_to_dict(member: ActionProfileMemberSpec) -> dict[str, Any]:
    return {
        "type": "member",
        "action_profile": member.action_profile,
        "member_id": member.member_id,
        "action": member.action,
        "params": dict(member.params),
    }


def member_from_dict(data: Any) -> ActionProfileMemberSpec:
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


__all__ = [
    "ActionProfileGroupSpec",
    "ActionProfileGroupView",
    "ActionProfileMemberSpec",
    "ActionProfileMemberView",
    "ActionProfileUpdate",
    "GroupMember",
    "build_action_profile_group",
    "build_action_profile_member",
    "group_from_dict",
    "group_to_dict",
    "member_from_dict",
    "member_to_dict",
    "view_from_action_profile_group",
    "view_from_action_profile_member",
]
