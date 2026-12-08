"""p4nest 的 P4Runtime 工具：DTO、编解码、P4Info 与控制器实现。

Responsibilities:
    - 保留旧 import 路径与 DTO/编解码辅助函数。
    - 控制器实现属于 mininet-bmv2 插件，按需加载。

Boundaries:
    - 本包是迁移期兼容层；核心服务应依赖 ``model``、``contracts`` 与插件。
    - 模块导入不 eager 加载 ``Bmv2Controller`` 插件实现。

Thread safety:
    - 子模块的线程安全由其自身说明。
"""

from __future__ import annotations

from .action_profile import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    ActionProfileUpdate,
    GroupMember,
    build_action_profile_group,
    build_action_profile_member,
    group_from_dict,
    group_to_dict,
    member_from_dict,
    member_to_dict,
    view_from_action_profile_group,
    view_from_action_profile_member,
)
from .entry import (
    TableEntrySpec,
    TableEntryView,
    TableUpdate,
    entry_from_dict,
    entry_to_dict,
    update_from_dict,
    update_to_dict,
    view_to_dict,
)
from .p4info import P4InfoHelper

__all__ = [
    "ActionProfileGroupSpec",
    "ActionProfileGroupView",
    "ActionProfileMemberSpec",
    "ActionProfileMemberView",
    "ActionProfileUpdate",
    "Bmv2Controller",
    "GroupMember",
    "P4InfoHelper",
    "SwitchController",
    "TableEntrySpec",
    "TableEntryView",
    "TableUpdate",
    "build_action_profile_group",
    "build_action_profile_member",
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
    "view_to_dict",
]


def __getattr__(name: str):
    """按需提供迁移期的控制器类型。

    Args:
        name: 请求的属性名。

    Returns:
        ``Bmv2Controller`` 或 ``SwitchController``。

    Raises:
        AttributeError: 属性不存在。
    """
    if name in ("Bmv2Controller", "SwitchController"):
        from .controller import Bmv2Controller, SwitchController

        mapping = {
            "Bmv2Controller": Bmv2Controller,
            "SwitchController": SwitchController,
        }
        return mapping[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
