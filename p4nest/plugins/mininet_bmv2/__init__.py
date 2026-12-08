"""Mininet + BMv2 环境插件。

Responsibilities:
    - 提供 ``EnvironmentPlugin`` 的 BMv2 实现与 manifest。
    - 把 Mininet 网络与 P4Runtime 控制器包成契约端口。

Boundaries:
    - 只在工厂内部导入 Mininet、gRPC 与 P4Runtime。
    - 不决定生命周期顺序，不写 ``run.json``。
"""

from __future__ import annotations

from .controlplane import Bmv2Channel, Bmv2ControlPlane
from .dataplane import MininetDataPlane, MininetHandle
from .plugin import MANIFEST, MininetBmv2Plugin
from .probe import MininetCaptureHandle, MininetProbe

__all__ = [
    "MANIFEST",
    "Bmv2Channel",
    "Bmv2ControlPlane",
    "MininetBmv2Plugin",
    "MininetCaptureHandle",
    "MininetDataPlane",
    "MininetHandle",
    "MininetProbe",
    "plugin",
]


def plugin() -> MininetBmv2Plugin:
    """返回一个新的 Mininet + BMv2 插件实例。"""
    return MininetBmv2Plugin()
