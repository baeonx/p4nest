from __future__ import annotations

from typing import Any

from p4.v1 import p4runtime_pb2

from ..flows.records import (
    group_from_dict,
    group_to_dict,
    member_from_dict,
    member_to_dict,
)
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
