"""CLI 公共参数组。

Responsibilities:
    - 提供 build/run/switch/admin 共享的参数声明。
    - 保持参数名、顺序、默认值与帮助文本稳定。

Boundaries:
    - 只声明参数；不读取文件、不调用命令。
"""

from __future__ import annotations

import argparse


def add_topology_args(parser: argparse.ArgumentParser) -> None:
    """添加拓扑、工作目录与名称参数。"""
    parser.add_argument("--topo", required=True, help="path to topology JSON")
    parser.add_argument("--workdir", default=None, help="working directory")
    parser.add_argument("--name", default=None, help="topology name override")


def add_plugin_args(parser: argparse.ArgumentParser) -> None:
    """添加插件选择与透传选项。"""
    parser.add_argument("--plugin", default=None, help="environment plugin name")
    parser.add_argument(
        "--plugin-opt",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help="plugin option; value parsed as JSON when possible",
    )


def add_build_args(parser: argparse.ArgumentParser) -> None:
    """添加构建模式、目录与强制重编参数。"""
    parser.add_argument(
        "--build",
        choices=("auto", "always", "never"),
        default="auto",
        help="build mode",
    )
    parser.add_argument("--build-dir", default=None, help="build directory")
    parser.add_argument("--force", action="store_true", help="force recompilation")


def add_p4c_args(parser: argparse.ArgumentParser) -> None:
    """添加已弃用的编译器参数。"""
    parser.add_argument(
        "--p4c",
        default=None,
        help="deprecated: use --plugin-opt p4c=...",
    )
    parser.add_argument(
        "--p4c-arg",
        action="append",
        default=None,
        help="deprecated: use --plugin-opt p4c_args=[...]",
    )


def add_allow_external_outputs(parser: argparse.ArgumentParser) -> None:
    """添加允许工作区外构建产物的开关。"""
    parser.add_argument(
        "--allow-external-outputs",
        action="store_true",
        help="allow build outputs outside workdir/build_dir",
    )


def add_bmv2_legacy_args(parser: argparse.ArgumentParser) -> None:
    """添加已弃用的 BMv2 后端参数。"""
    parser.add_argument(
        "--bmv2-exe",
        default=None,
        help="deprecated: use --plugin-opt bmv2_exe=...",
    )
    parser.add_argument(
        "--grpc-base",
        type=int,
        default=None,
        help="deprecated: use --plugin-opt grpc_base=...",
    )
    parser.add_argument(
        "--thrift-base",
        type=int,
        default=None,
        help="deprecated: use --plugin-opt thrift_base=...",
    )
    parser.add_argument(
        "--device-id-base",
        type=int,
        default=None,
        help="deprecated: use --plugin-opt device_id_base=...",
    )


def add_json_output(parser: argparse.ArgumentParser) -> None:
    """添加 JSON 输出开关。"""
    parser.add_argument("--json", action="store_true", help="JSON output")


__all__ = [
    "add_allow_external_outputs",
    "add_bmv2_legacy_args",
    "add_build_args",
    "add_json_output",
    "add_p4c_args",
    "add_plugin_args",
    "add_topology_args",
]
