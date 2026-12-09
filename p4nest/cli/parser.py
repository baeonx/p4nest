"""p4nest 命令行参数组合根。

Responsibilities:
    - 按命令族组合 build/run、switch 与管理类 parser。
    - 保持顶层子命令顺序与既有 CLI 行为。

Boundaries:
    - 只组合参数；不读取拓扑、flows 或 run.json。
    - 不调用 Lab、控制客户端或插件注册表。

Thread safety:
    - 每次调用返回新的 parser；无共享可变状态。
"""

from __future__ import annotations

import argparse

from .parsers.admin import add_admin_parsers
from .parsers.lab import add_lab_parsers
from .parsers.switch import add_switch_parsers


def _build_parser() -> argparse.ArgumentParser:
    """构造完整的 ``p4nest`` 参数解析器。"""
    parser = argparse.ArgumentParser(prog="p4nest")
    subparsers = parser.add_subparsers(dest="command")

    add_lab_parsers(subparsers)
    add_switch_parsers(subparsers)
    add_admin_parsers(subparsers)

    return parser


__all__ = ["_build_parser"]
