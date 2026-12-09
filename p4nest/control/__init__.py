"""运行时控制：Unix socket 服务、客户端与事务恢复。

Responsibilities:
    - 串行执行外部控制请求，并维护设备与 ``flows.json`` 的一致性。
    - 通过 ``ControlChannel`` 契约访问交换机，不导入具体后端。

Boundaries:
    - 不解析拓扑，不管理实验生命周期。
    - 模块导入不加载 protobuf、gRPC、Mininet 或具体控制器。

Thread safety:
    - ``ControlService`` 在单个 worker 线程中串行执行设备写操作。
"""

from __future__ import annotations

from ..flows import (
    FlowBuilder,
    FlowConfig,
    FlowStore,
    Lpm,
    OptionalMatch,
    Range,
    Ternary,
    ValidMatch,
    apply_flows,
)
from ..model.table import (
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
from .client import ControlClient, SwitchClient
from .protocol import ControlProtocol, ControlRequest, ControlResponse
from .server import ControlServer
from .service import ControlService
from .switch import SwitchSession

__all__ = [
    "ActionProfileGroupSpec",
    "ActionProfileGroupView",
    "ActionProfileMemberSpec",
    "ActionProfileMemberView",
    "ActionProfileUpdate",
    "Bmv2Controller",
    "ControlClient",
    "ControlProtocol",
    "ControlRequest",
    "ControlResponse",
    "ControlServer",
    "ControlService",
    "FlowBuilder",
    "FlowConfig",
    "FlowStore",
    "GroupMember",
    "Lpm",
    "OptionalMatch",
    "Range",
    "SwitchClient",
    "SwitchController",
    "SwitchSession",
    "TableEntrySpec",
    "TableEntryView",
    "TableUpdate",
    "Ternary",
    "ValidMatch",
    "apply_flows",
]


def __getattr__(name: str):
    """按需提供 legacy 控制器类型，避免模块导入时加载具体控制器。

    Args:
        name: 请求的属性名。

    Returns:
        ``Bmv2Controller`` 或 ``SwitchController``。

    Raises:
        AttributeError: 属性不存在。
    """
    if name in ("Bmv2Controller", "SwitchController"):
        from ..plugins.mininet_bmv2.controller import Bmv2Controller, SwitchController

        mapping = {
            "Bmv2Controller": Bmv2Controller,
            "SwitchController": SwitchController,
        }
        return mapping[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
