"""C12 构建编排包。

Responsibilities:
    - 对外暴露构建管理器与报告。
    - 兼容迁移期的 ``P4Compiler`` 旧路径；实现属于 mininet-bmv2 插件。

Boundaries:
    - 只依赖 ``contracts``、``model`` 与核心错误词汇。
    - 模块导入不加载具体插件；``P4Compiler`` 按需导入。

Thread safety:
    - 模块只包含不可变值对象与无共享状态的管理器。
"""

from __future__ import annotations

from .manager import BuildManager, BuildReport, BuildResult

__all__ = ["BuildManager", "BuildReport", "BuildResult", "P4Compiler"]


def __getattr__(name: str):
    """按需提供迁移期的 ``P4Compiler`` 兼容入口。

    Args:
        name: 请求的属性名。

    Returns:
        插件实现的 ``P4Compiler``。

    Raises:
        AttributeError: 属性不存在。
    """
    if name == "P4Compiler":
        from ..plugins.mininet_bmv2.compiler import P4Compiler

        return P4Compiler
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
