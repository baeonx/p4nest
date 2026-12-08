"""兼容层：``MininetNetwork`` 已移到 mininet-bmv2 插件。"""

from __future__ import annotations

from ..plugins.mininet_bmv2.builder import MininetNetwork, build_network

__all__ = ["MininetNetwork", "build_network"]
