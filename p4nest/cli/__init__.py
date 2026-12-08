"""p4nest 命令行入口。

Responsibilities:
    - 暴露 ``main`` 与 ``_build_parser`` 兼容入口。
    - 具体子命令实现位于 ``p4nest.cli.commands``。

Boundaries:
    - 不在包初始化时执行命令或导入具体插件。
"""

from __future__ import annotations

from .main import main
from .parser import _build_parser

__all__ = ["_build_parser", "main"]
