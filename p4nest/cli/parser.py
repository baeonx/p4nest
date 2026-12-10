"""p4nest 命令行参数组合根。

Responsibilities:
    - 按使用顺序组合 validate、build/run、switch 与管理类 parser。
    - 提供顶层 description、示例与 ``--version``。

Boundaries:
    - 只组合参数；不读取拓扑、flows 或 run.json。
    - 不调用 Lab、控制客户端或插件注册表。

Thread safety:
    - 每次调用返回新的 parser；无共享可变状态。
"""

from __future__ import annotations

import argparse

from .. import __version__
from .parsers.admin import (
    add_doctor_parser,
    add_migrate_parser,
    add_plugins_parsers,
    add_validate_parser,
)
from .parsers.lab import add_lab_parsers
from .parsers.switch import add_switch_parsers

_DESCRIPTION = "P4 network emulation and switch toolkit."
_EPILOG = """Examples:
  p4nest validate --topo topology.json
  p4nest build --topo topology.json
  p4nest run --topo topology.json --flows flows.json
  p4nest switch list --run logs/run.json
"""


class _CommandHelpFormatter(argparse.RawDescriptionHelpFormatter):
    """隐藏子命令占位行，只保留命令列表。"""

    def __init__(self, prog: str) -> None:
        super().__init__(prog, max_help_position=32, width=100)

    def _format_action(self, action: argparse.Action) -> str:
        if isinstance(action, argparse._SubParsersAction):
            return "".join(
                self._format_action(subaction)
                for subaction in self._iter_indented_subactions(action)
            )
        return super()._format_action(action)


def _build_parser() -> argparse.ArgumentParser:
    """构造完整的 ``p4nest`` 参数解析器。"""
    parser = argparse.ArgumentParser(
        prog="p4nest",
        description=_DESCRIPTION,
        epilog=_EPILOG,
        formatter_class=_CommandHelpFormatter,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(
        dest="command",
        metavar="COMMAND",
        title="commands",
    )

    add_validate_parser(subparsers)
    add_lab_parsers(subparsers)
    add_switch_parsers(subparsers)
    add_plugins_parsers(subparsers)
    add_doctor_parser(subparsers)
    add_migrate_parser(subparsers)

    return parser


__all__ = ["_build_parser"]
