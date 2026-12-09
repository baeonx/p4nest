"""核心公共错误词汇表。

Responsibilities:
    - 定义不依赖后端的稳定错误类型。
    - 给 ``Lab``、核心服务与 CLI 提供统一异常基类。

Boundaries:
    - 不包含插件契约错误；那部分位于 :mod:`p4nest.contracts.errors`。
    - 不翻译 gRPC、Mininet 或 P4Runtime 的原生异常。

Thread safety:
    - 异常类型无状态，可跨线程抛出。
"""

from __future__ import annotations


class P4NestError(Exception):
    """所有 p4nest 异常的基类。"""


class TopologyError(P4NestError):
    """拓扑文档格式或字段不一致。"""


class PathResolutionError(P4NestError):
    """引用的文件无法定位。"""


class PlanError(P4NestError):
    """交换机运行参数无法安全规划。"""


class BuildError(P4NestError):
    """P4 编译或产物处理失败。"""


class NetworkError(P4NestError):
    """Mininet 或 BMv2 生命周期操作失败。"""


class PrerequisiteError(P4NestError):
    """运行环境不可用。"""


class FlowError(P4NestError):
    """``flows.json`` 格式或字段不一致。"""


class ControlPlaneError(P4NestError):
    """P4Runtime 控制面操作失败。"""


class TrafficError(P4NestError):
    """测试报文构造、抓包或注入失败。"""


__all__ = [
    "BuildError",
    "ControlPlaneError",
    "FlowError",
    "NetworkError",
    "P4NestError",
    "PathResolutionError",
    "PlanError",
    "PrerequisiteError",
    "TopologyError",
    "TrafficError",
]
