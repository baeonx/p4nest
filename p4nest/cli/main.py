"""CLI 主入口与命令分派。"""

from __future__ import annotations

import sys

from ..model.errors import P4NestError
from .commands import doctor, lab, plugins, switch
from .parser import _build_parser


def _doctor(_args: object) -> int:
    """适配无参数子命令。"""
    return doctor.run()


_COMMANDS = {
    "build": lab.build,
    "run": lab.run,
    "validate": lab.validate,
    "migrate-runtime": lab.migrate,
    "switch": switch.run,
    "plugins": plugins.run,
    "doctor": _doctor,
}


def main(argv: list[str] | None = None) -> int:
    """解析参数并执行对应子命令。

    Args:
        argv: 命令行参数；``None`` 表示使用 ``sys.argv``。

    Returns:
        进程退出码。

    Raises:
        SystemExit: argparse 在参数非法时退出。
    """
    parser = _build_parser()
    args = parser.parse_args(argv)
    handler = _COMMANDS.get(args.command)
    if handler is None:
        parser.print_help()
        return 2

    try:
        return handler(args)
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 1
    except P4NestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


__all__ = ["main"]
