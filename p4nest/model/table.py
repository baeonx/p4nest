"""表项与 action profile 值对象。

Responsibilities:
    - 描述控制面要写入或读出的表项、批量更新与 action profile 记录。
    - 在构造时校验明显非法字段，让后端只处理合法输入。

Boundaries:
    - 不编码 protobuf，也不连接交换机；编码属于控制面实现。
    - 不依赖 gRPC、P4Runtime 或 Mininet。

Thread safety:
    - 值对象不可变；可变容器在构造时复制。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..model.errors import ControlPlaneError


def _positive_id(value: Any, label: str) -> int:
    """确认 ``value`` 是非负整数，否则抛出 ``ControlPlaneError``。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ControlPlaneError(f"{label} must be a non-negative integer")
    return value


@dataclass(frozen=True)
class TableEntrySpec:
    """一条待写入交换机的表项。

    Attributes:
        table: 表名，必须与 P4Info 中的表名一致。
        match: 匹配字段名到值的映射。
        action: 要执行的动作名；默认动作时为 ``None``。
        params: 动作参数名到值的映射。
        priority: 三元匹配表项的优先级。
        default_action: 是否为默认表项。
        action_profile_member_id: 指向的 member ID。
        action_profile_group_id: 指向的 group ID。
    """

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
    """从交换机读出的一条表项。

    Attributes:
        table: 表名。
        match: 匹配字段名到值的映射。
        action: 动作名。
        params: 动作参数名到值的映射。
        priority: 三元匹配表项的优先级。
        default: 是否为默认表项。
        action_profile_member_id: 指向的 member ID。
        action_profile_group_id: 指向的 group ID。
    """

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
    """一次表项写入操作。

    Attributes:
        kind: ``"insert"``、``"modify"`` 或 ``"delete"``。
        entry: 被操作的 :class:`TableEntrySpec`。

    Invariants:
        - ``kind`` 只能是三种受支持的操作之一。
    """

    kind: str
    entry: TableEntrySpec

    def __post_init__(self) -> None:
        """校验操作类型与表项类型。

        Raises:
            ControlPlaneError: ``kind`` 未知，或 ``entry`` 不是
                :class:`TableEntrySpec`。
        """
        if self.kind not in ("insert", "modify", "delete"):
            raise ControlPlaneError(
                f"unsupported table update kind: {self.kind!r}"
            )
        if not isinstance(self.entry, TableEntrySpec):
            raise ControlPlaneError("update entry must be a TableEntrySpec")

    @classmethod
    def insert(cls, entry: TableEntrySpec) -> TableUpdate:
        """构造插入操作。"""
        return cls("insert", entry)

    @classmethod
    def modify(cls, entry: TableEntrySpec) -> TableUpdate:
        """构造修改操作。"""
        return cls("modify", entry)

    @classmethod
    def delete(cls, entry: TableEntrySpec) -> TableUpdate:
        """构造删除操作。"""
        return cls("delete", entry)


@dataclass(frozen=True)
class ActionProfileMemberSpec:
    """一个 action profile member。

    Attributes:
        action_profile: action profile 名。
        member_id: member ID，必须非负。
        action: 动作名。
        params: 动作参数；构造时复制为独立字典。
    """

    action_profile: str
    member_id: int
    action: str
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """校验字段并复制参数映射。

        Raises:
            ControlPlaneError: 名称为空、ID 为负或参数不是映射。
        """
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
    """action profile group 中的一个成员及其权重。

    Attributes:
        member_id: 引用的 member ID。
        weight: 选择权重，必须为正整数。
    """

    member_id: int
    weight: int = 1

    def __post_init__(self) -> None:
        """校验 member ID 与权重。

        Raises:
            ControlPlaneError: ID 为负或权重不是正整数。
        """
        _positive_id(self.member_id, "member_id")
        if (
            isinstance(self.weight, bool)
            or not isinstance(self.weight, int)
            or self.weight <= 0
        ):
            raise ControlPlaneError("group weight must be a positive integer")


@dataclass(frozen=True)
class ActionProfileGroupSpec:
    """一个 action profile group。

    Attributes:
        action_profile: action profile 名。
        group_id: group ID，必须非负。
        members: 成员元组；构造时冻结。
        max_size: 可选的最大成员数。
    """

    action_profile: str
    group_id: int
    members: Sequence[GroupMember] = field(default_factory=tuple)
    max_size: int | None = None

    def __post_init__(self) -> None:
        """校验字段并把成员冻结为元组。

        Raises:
            ControlPlaneError: 名称为空、ID 非法、成员类型错误或
                ``max_size`` 不是正整数。
        """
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
    """从交换机读出的一个 action profile member。

    Attributes:
        action_profile: action profile 名。
        member_id: member ID。
        action: 动作名。
        params: 动作参数。
    """

    action_profile: str
    member_id: int
    action: str
    params: Mapping[str, Any]


@dataclass(frozen=True)
class ActionProfileGroupView:
    """从交换机读出的一个 action profile group。

    Attributes:
        action_profile: action profile 名。
        group_id: group ID。
        members: 成员及其权重。
        max_size: 可选的最大成员数。
    """

    action_profile: str
    group_id: int
    members: tuple[GroupMember, ...]
    max_size: int | None = None


@dataclass(frozen=True)
class ActionProfileUpdate:
    """一次 action profile 写入操作。

    Attributes:
        kind: member/group 的 insert、modify 或 delete。
        member: member 更新时指向的记录。
        group: group 更新时指向的记录。

    Invariants:
        - member 类操作只带 ``member``，group 类操作只带 ``group``。
    """

    kind: str
    member: ActionProfileMemberSpec | None = None
    group: ActionProfileGroupSpec | None = None

    def __post_init__(self) -> None:
        """校验操作类型与目标记录。

        Raises:
            ControlPlaneError: ``kind`` 未知，或 member/group 组合不合法。
        """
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
    def member_insert(cls, member: ActionProfileMemberSpec) -> ActionProfileUpdate:
        """构造 member 插入操作。"""
        return cls("member_insert", member=member)

    @classmethod
    def member_modify(cls, member: ActionProfileMemberSpec) -> ActionProfileUpdate:
        """构造 member 修改操作。"""
        return cls("member_modify", member=member)

    @classmethod
    def member_delete(cls, member: ActionProfileMemberSpec) -> ActionProfileUpdate:
        """构造 member 删除操作。"""
        return cls("member_delete", member=member)

    @classmethod
    def group_insert(cls, group: ActionProfileGroupSpec) -> ActionProfileUpdate:
        """构造 group 插入操作。"""
        return cls("group_insert", group=group)

    @classmethod
    def group_modify(cls, group: ActionProfileGroupSpec) -> ActionProfileUpdate:
        """构造 group 修改操作。"""
        return cls("group_modify", group=group)

    @classmethod
    def group_delete(cls, group: ActionProfileGroupSpec) -> ActionProfileUpdate:
        """构造 group 删除操作。"""
        return cls("group_delete", group=group)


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
]
