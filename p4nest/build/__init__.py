"""C12 构建编排包。

Responsibilities:
    - 对外暴露构建管理器与报告。

Boundaries:
    - 只依赖 ``contracts``、``model`` 与核心错误词汇。
    - 模块导入不加载具体插件或编译器实现。

Thread safety:
    - 模块只包含不可变值对象与无共享状态的管理器。
"""

from __future__ import annotations

from .manager import BuildManager, BuildReport, BuildResult

__all__ = ["BuildManager", "BuildReport", "BuildResult"]
