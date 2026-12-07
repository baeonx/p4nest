"""兼容入口：拓扑值对象已迁移到 :mod:`p4nest.model.topology`。

Responsibilities:
    - 保留既有 import 路径 ``p4nest.topology``。

Boundaries:
    - 不在这里新增实现；新代码应直接使用 ``p4nest.model.topology``。
"""

from __future__ import annotations

from .model.topology import (
    Endpoint,
    HostSpec,
    LinkSpec,
    PathLike,
    SwitchSpec,
    Topology,
)

__all__ = [
    "Endpoint",
    "HostSpec",
    "LinkSpec",
    "PathLike",
    "SwitchSpec",
    "Topology",
]
