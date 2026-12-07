"""C12 构建编排包。

Responsibilities:
    - 对外暴露构建管理器、构建报告与迁移期的 BMv2 编译器。
    - 保持 ``p4nest.build`` 这一既有 import 路径。

Boundaries:
    - 只依赖 ``contracts``、``model`` 与核心错误词汇。
    - 不启动数据面，不连接交换机。

Thread safety:
    - 模块只包含不可变值对象与无共享状态的管理器。
"""

from __future__ import annotations

from .compiler import P4Compiler
from .manager import BuildManager, BuildReport, BuildResult

__all__ = ["BuildManager", "BuildReport", "BuildResult", "P4Compiler"]
