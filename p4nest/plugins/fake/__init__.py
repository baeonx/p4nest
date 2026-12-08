"""假环境插件包。

Responsibilities:
    - 提供无外部依赖的编译、数据面与控制面实现。
    - 让内核、flows 与运行时控制可以在没有 Mininet/BMv2 时端到端测试。

Boundaries:
    - 不导入 Mininet、gRPC、P4Runtime 或 p4c。
    - 不模拟真实交换机的转发行为。
"""

from __future__ import annotations

from .compiler import FakeCompiler
from .controlplane import FakeChannel, FakeControlPlane
from .dataplane import FakeDataPlane, FakeHandle
from .plugin import MANIFEST, FakePlugin, plugin

__all__ = [
    "MANIFEST",
    "FakeChannel",
    "FakeCompiler",
    "FakeControlPlane",
    "FakeDataPlane",
    "FakeHandle",
    "FakePlugin",
    "plugin",
]
