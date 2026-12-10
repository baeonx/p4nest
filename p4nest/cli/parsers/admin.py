"""管理类命令的参数声明：validate / migrate-runtime / plugins / doctor。

Responsibilities:
    - 构造不参与实验生命周期的命令 parser。
    - 保持既有参数名、顺序与帮助文本。

Boundaries:
    - 只声明参数；不执行迁移、插件解析或环境检查。
"""

from __future__ import annotations

import argparse

from .common import add_json_output, add_topology_args


def add_migrate_parser(subparsers: argparse._SubParsersAction) -> None:
    """添加 ``migrate-runtime`` 子命令。"""
    migrate = subparsers.add_parser(
        "migrate-runtime", help="convert legacy runtime.json"
    )
    migrate.add_argument("--topo", required=True, help="path to topology JSON")
    migrate.add_argument("--workdir", default=None, help="working directory")
    migrate.add_argument(
        "--output", default=None, help="output flows JSON (default: workdir/flows.json)"
    )
    migrate.add_argument(
        "--force", action="store_true", help="overwrite an existing output file"
    )


def add_validate_parser(subparsers: argparse._SubParsersAction) -> None:
    """添加 ``validate`` 子命令。"""
    validate = subparsers.add_parser("validate", help="validate topology JSON")
    add_topology_args(validate)


def add_plugins_parsers(subparsers: argparse._SubParsersAction) -> None:
    """添加 ``plugins list/show`` 子命令。"""
    plugins = subparsers.add_parser(
        "plugins", help="inspect environment plugins"
    )
    plugins_sub = plugins.add_subparsers(dest="plugins_command")
    plugins_list = plugins_sub.add_parser("list", help="list plugins")
    add_json_output(plugins_list)
    plugins_show = plugins_sub.add_parser("show", help="show one plugin")
    plugins_show.add_argument("name", help="plugin name")
    add_json_output(plugins_show)


def add_doctor_parser(subparsers: argparse._SubParsersAction) -> None:
    """添加无参数的 ``doctor`` 子命令。"""
    subparsers.add_parser("doctor", help="check runtime dependencies")


def add_admin_parsers(subparsers: argparse._SubParsersAction) -> None:
    """按既有顺序添加管理类子命令。"""
    add_migrate_parser(subparsers)
    add_validate_parser(subparsers)
    add_plugins_parsers(subparsers)
    add_doctor_parser(subparsers)


__all__ = [
    "add_admin_parsers",
    "add_doctor_parser",
    "add_migrate_parser",
    "add_plugins_parsers",
    "add_validate_parser",
]
