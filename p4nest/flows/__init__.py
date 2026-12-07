"""流表组件：解析、校验、持久化并应用 ``flows.json``。

Responsibilities:
    - 提供 ``FlowConfig``、``FlowBuilder``、``FlowStore`` 与匹配值对象。
    - 复用 ``model.table`` 中的表项与 action profile 值对象。

Boundaries:
    - 不 import ``p4rt``、protobuf、Mininet 或具体控制器。
    - 不拥有运行记录与控制服务；它们分别属于 ``model.run`` 与 ``control``。

Thread safety:
    - 值对象不可变；``FlowStore`` 的写操作由调用方串行化。
"""

from __future__ import annotations

from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    ActionProfileUpdate,
    GroupMember,
)
from .apply import apply_flows
from .builder import FlowBuilder
from .config import FlowConfig
from .match import Lpm, OptionalMatch, Range, Ternary, ValidMatch
from .store import FlowStore

__all__ = [
    "ActionProfileGroupSpec",
    "ActionProfileGroupView",
    "ActionProfileMemberSpec",
    "ActionProfileMemberView",
    "ActionProfileUpdate",
    "FlowBuilder",
    "FlowConfig",
    "FlowStore",
    "GroupMember",
    "Lpm",
    "OptionalMatch",
    "Range",
    "Ternary",
    "ValidMatch",
    "apply_flows",
]
