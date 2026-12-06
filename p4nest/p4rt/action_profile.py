from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from p4.v1 import p4runtime_pb2

from ..errors import ControlPlaneError
from .codec import decode_value
from .entry import build_action
from .p4info import P4InfoHelper


def _positive_id(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ControlPlaneError(f"{label} must be a non-negative integer")
    return value


@dataclass(frozen=True)
class ActionProfileMemberSpec:
    action_profile: str
    member_id: int
    action: str
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.action_profile, str) or not self.action_profile:
            raise ControlPlaneError("action_profile must be a non-empty string")
        _positive_id(self.member_id, "member_id")
        if not isinstance(self.action, str) or not self.action:
            raise ControlPlaneError("member action must be a non-empty string")
        if not isinstance(self.params, Mapping):
            raise ControlPlaneError("member params must be a mapping")
        object.__setattr__(self, "params", dict(self.params))


@dataclass(frozen=True)
class GroupMember:
    member_id: int
    weight: int = 1

    def __post_init__(self) -> None:
        _positive_id(self.member_id, "member_id")
        if (
            isinstance(self.weight, bool)
            or not isinstance(self.weight, int)
            or self.weight <= 0
        ):
            raise ControlPlaneError("group weight must be a positive integer")


@dataclass(frozen=True)
class ActionProfileGroupSpec:
    action_profile: str
    group_id: int
    members: Sequence[GroupMember] = field(default_factory=tuple)
    max_size: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.action_profile, str) or not self.action_profile:
            raise ControlPlaneError("action_profile must be a non-empty string")
        _positive_id(self.group_id, "group_id")
        members = tuple(self.members)
        if not all(isinstance(member, GroupMember) for member in members):
            raise ControlPlaneError("group members must be GroupMember objects")
        object.__setattr__(self, "members", members)
        if self.max_size is not None and (
            isinstance(self.max_size, bool)
            or not isinstance(self.max_size, int)
            or self.max_size <= 0
        ):
            raise ControlPlaneError("max_size must be a positive integer")


@dataclass(frozen=True)
class ActionProfileMemberView:
    action_profile: str
    member_id: int
    action: str
    params: Mapping[str, Any]


@dataclass(frozen=True)
class ActionProfileGroupView:
    action_profile: str
    group_id: int
    members: tuple[GroupMember, ...]
    max_size: int | None = None


@dataclass(frozen=True)
class ActionProfileUpdate:
    kind: str
    member: ActionProfileMemberSpec | None = None
    group: ActionProfileGroupSpec | None = None

    def __post_init__(self) -> None:
        kinds = {
            "member_insert",
            "member_modify",
            "member_delete",
            "group_insert",
            "group_modify",
            "group_delete",
        }
        if self.kind not in kinds:
            raise ControlPlaneError(f"unsupported action profile update: {self.kind!r}")
        if self.kind.startswith("member_"):
            if self.member is None or self.group is not None:
                raise ControlPlaneError("member update requires exactly one member")
        else:
            if self.group is None or self.member is not None:
                raise ControlPlaneError("group update requires exactly one group")

    @classmethod
    def member_insert(cls, member: ActionProfileMemberSpec) -> "ActionProfileUpdate":
        return cls("member_insert", member=member)

    @classmethod
    def member_modify(cls, member: ActionProfileMemberSpec) -> "ActionProfileUpdate":
        return cls("member_modify", member=member)

    @classmethod
    def member_delete(cls, member: ActionProfileMemberSpec) -> "ActionProfileUpdate":
        return cls("member_delete", member=member)

    @classmethod
    def group_insert(cls, group: ActionProfileGroupSpec) -> "ActionProfileUpdate":
        return cls("group_insert", group=group)

    @classmethod
    def group_modify(cls, group: ActionProfileGroupSpec) -> "ActionProfileUpdate":
        return cls("group_modify", group=group)

    @classmethod
    def group_delete(cls, group: ActionProfileGroupSpec) -> "ActionProfileUpdate":
        return cls("group_delete", group=group)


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
