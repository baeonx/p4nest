"""``build`` 与 ``run`` 的参数声明。

Responsibilities:
    - 为生命周期命令构造 parser。
    - 复用 common 中的拓扑、插件、构建与旧参数组。

Boundaries:
    - 只声明参数；不读取拓扑、flows 或 run.json。
"""

from __future__ import annotations

import argparse

from .common import (
    add_allow_external_outputs,
    add_bmv2_legacy_args,
    add_build_args,
    add_p4c_args,
    add_plugin_args,
    add_topology_args,
)


def add_build_parser(subparsers: argparse._SubParsersAction) -> None:
    """添加 ``build`` 子命令。"""
    build = subparsers.add_parser("build", help="compile P4 programs")
    add_topology_args(build)
    add_plugin_args(build)
    build.add_argument("--p4-source", default=None, help="default P4 source")
    add_build_args(build)
    add_p4c_args(build)
    add_allow_external_outputs(build)


def add_run_parser(subparsers: argparse._SubParsersAction) -> None:
    """添加 ``run`` 子命令。"""
    run = subparsers.add_parser(
        "run", help="build, start, connect and apply flows"
    )
    add_topology_args(run)
    add_plugin_args(run)
    run.add_argument("--program", default=None, help="default BMv2 JSON")
    run.add_argument("--p4info", default=None, help="default P4Info")
    run.add_argument("--p4-source", default=None, help="default P4 source")
    run.add_argument("--flows", default=None, help="flows JSON")
    add_build_args(run)
    add_p4c_args(run)
    add_allow_external_outputs(run)
    add_bmv2_legacy_args(run)
    run.add_argument("--log-dir", default=None, help="log directory")
    run.add_argument("--pcap-dir", default=None, help="pcap directory")
    run.add_argument(
        "--no-cli", action="store_true", help="do not enter Mininet CLI"
    )
    run.add_argument(
        "--read-only",
        action="store_true",
        help="apply flows, read back and stop without CLI",
    )
    run.add_argument(
        "--control",
        action="store_true",
        help="start runtime control service while the Mininet CLI is running",
    )
    run.add_argument("--quiet", action="store_true", help="suppress info logs")


def add_lab_parsers(subparsers: argparse._SubParsersAction) -> None:
    """按既有顺序添加 ``build`` 与 ``run``。"""
    add_build_parser(subparsers)
    add_run_parser(subparsers)


__all__ = ["add_build_parser", "add_lab_parsers", "add_run_parser"]
