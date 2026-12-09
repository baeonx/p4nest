"""``switch`` 子命令树的参数声明。

Responsibilities:
    - 构造 ``switch`` 及其 list/read/insert/... 子命令。
    - 复用共享的 ``--run`` / ``--timeout`` / ``--json`` 参数组。

Boundaries:
    - 只声明参数；不读取 run.json、不连接控制服务。
"""

from __future__ import annotations

import argparse

from .common import add_json_output


def _add_switch_arg(parser: argparse.ArgumentParser) -> None:
    """添加必填的交换机名参数。"""
    parser.add_argument("--switch", required=True, help="switch name")


def _add_entry_args(parser: argparse.ArgumentParser, label: str) -> None:
    """添加交换机名与表项文件参数。

    Args:
        parser: 目标子命令 parser。
        label: ``--entry`` 的帮助文本，用于区分表项、member 与 group。
    """
    _add_switch_arg(parser)
    parser.add_argument("--entry", required=True, help=label)


def _switch_common_parser() -> argparse.ArgumentParser:
    """构造 ``switch`` 子命令共享的 ``--run/--timeout/--json`` 参数组。"""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--run", required=True, help="path to run.json")
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="request timeout"
    )
    add_json_output(parser)
    return parser


def _add_switch_list_parser(
    switch_sub: argparse._SubParsersAction,
    switch_common: argparse.ArgumentParser,
) -> None:
    """添加 ``switch list``。"""
    parser = switch_sub.add_parser(
        "list", parents=[switch_common], help="list switches"
    )
    parser.set_defaults(switch_command="list")


def _add_switch_entry_parsers(
    switch_sub: argparse._SubParsersAction,
    switch_common: argparse.ArgumentParser,
) -> None:
    """添加表项读取、写入、默认动作与批量应用子命令。"""
    read = switch_sub.add_parser(
        "read", parents=[switch_common], help="read tables"
    )
    _add_switch_arg(read)
    read.add_argument("--table", default=None, help="table name")

    for name in ("insert", "modify", "delete"):
        command = switch_sub.add_parser(
            name, parents=[switch_common], help=f"{name} entry"
        )
        _add_entry_args(command, "entry JSON file")
        command.set_defaults(switch_command=name)

    default = switch_sub.add_parser(
        "default", parents=[switch_common], help="set default action"
    )
    _add_switch_arg(default)
    default.add_argument("--table", required=True, help="table name")
    default.add_argument("--action", required=True, help="action name")
    default.add_argument("--params", default="{}", help="action params JSON")

    apply = switch_sub.add_parser(
        "apply", parents=[switch_common], help="apply updates"
    )
    _add_switch_arg(apply)
    apply.add_argument("--updates", required=True, help="updates JSON file")


def _add_switch_member_group_parsers(
    switch_sub: argparse._SubParsersAction,
    switch_common: argparse.ArgumentParser,
) -> None:
    """添加 ``member`` 与 ``group`` 的读写子命令。"""
    for name in ("member", "group"):
        parent = switch_sub.add_parser(name, help=f"{name} control")
        parent_sub = parent.add_subparsers(dest=f"{name}_command")
        read = parent_sub.add_parser(
            "read", parents=[switch_common], help=f"read {name}"
        )
        _add_switch_arg(read)
        read.add_argument(
            "--action-profile", default=None, help="action profile name"
        )
        for verb in ("insert", "modify", "delete"):
            command = parent_sub.add_parser(
                verb, parents=[switch_common], help=f"{verb} {name}"
            )
            _add_entry_args(command, f"{name} JSON file")


def _add_switch_packet_parser(
    switch_sub: argparse._SubParsersAction,
    switch_common: argparse.ArgumentParser,
) -> None:
    """添加 ``switch packet-out``。"""
    parser = switch_sub.add_parser(
        "packet-out", parents=[switch_common], help="send PacketOut"
    )
    _add_switch_arg(parser)
    parser.add_argument("--payload", required=True, help="payload binary file")
    parser.add_argument("--metadata", default="{}", help="metadata JSON object")


def _add_switch_journal_parsers(
    switch_sub: argparse._SubParsersAction,
    switch_common: argparse.ArgumentParser,
) -> None:
    """添加 ``switch journal list/show``。"""
    journal = switch_sub.add_parser("journal", help="transaction journal")
    journal_sub = journal.add_subparsers(dest="journal_command")
    list_parser = journal_sub.add_parser(
        "list", parents=[switch_common], help="list journals"
    )
    list_parser.add_argument("--switch", default=None, help="filter switch")
    show = journal_sub.add_parser(
        "show", parents=[switch_common], help="show journal"
    )
    show.add_argument("--id", required=True, help="request id")


def _add_switch_recover_parser(
    switch_sub: argparse._SubParsersAction,
    switch_common: argparse.ArgumentParser,
) -> None:
    """添加 ``switch recover``。"""
    parser = switch_sub.add_parser(
        "recover", parents=[switch_common], help="recover transactions"
    )
    parser.set_defaults(switch_command="recover")


def add_switch_parsers(subparsers: argparse._SubParsersAction) -> None:
    """添加 ``switch`` 子命令树。"""
    switch = subparsers.add_parser("switch", help="runtime switch control")
    switch_sub = switch.add_subparsers(dest="switch_command")
    switch_common = _switch_common_parser()

    _add_switch_list_parser(switch_sub, switch_common)
    _add_switch_entry_parsers(switch_sub, switch_common)
    _add_switch_member_group_parsers(switch_sub, switch_common)
    _add_switch_packet_parser(switch_sub, switch_common)
    _add_switch_journal_parsers(switch_sub, switch_common)
    _add_switch_recover_parser(switch_sub, switch_common)


__all__ = ["add_switch_parsers"]
