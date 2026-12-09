"""p4nest 命令行参数定义。

Responsibilities:
    - 构造主 parser 与各子命令 parser。
    - 复用 build/run 的公共参数组，保持选项顺序稳定。

Boundaries:
    - 只声明参数；不读取拓扑、flows 或 run.json。
    - 不调用 ``Lab``、控制客户端或插件注册表。

Thread safety:
    - 每次调用返回新的 parser；无共享可变状态。
"""

from __future__ import annotations

import argparse


def _add_topology_args(parser: argparse.ArgumentParser) -> None:
    """添加拓扑、工作目录与名称参数。"""
    parser.add_argument("--topo", required=True, help="path to topology JSON")
    parser.add_argument("--workdir", default=None, help="working directory")
    parser.add_argument("--name", default=None, help="topology name override")


def _add_plugin_args(parser: argparse.ArgumentParser) -> None:
    """添加插件选择与透传选项。"""
    parser.add_argument("--plugin", default=None, help="environment plugin name")
    parser.add_argument(
        "--plugin-opt",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help="plugin option; value parsed as JSON when possible",
    )


def _add_build_args(parser: argparse.ArgumentParser) -> None:
    """添加构建模式、目录与强制重编参数。"""
    parser.add_argument(
        "--build",
        choices=("auto", "always", "never"),
        default="auto",
        help="build mode",
    )
    parser.add_argument("--build-dir", default=None, help="build directory")
    parser.add_argument("--force", action="store_true", help="force recompilation")


def _add_p4c_args(parser: argparse.ArgumentParser) -> None:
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


def _add_allow_external_outputs(parser: argparse.ArgumentParser) -> None:
    """添加允许工作区外构建产物的开关。"""
    parser.add_argument(
        "--allow-external-outputs",
        action="store_true",
        help="allow build outputs outside workdir/build_dir",
    )


def _add_bmv2_legacy_args(parser: argparse.ArgumentParser) -> None:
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


def _add_json_output(parser: argparse.ArgumentParser) -> None:
    """添加 JSON 输出开关。"""
    parser.add_argument("--json", action="store_true", help="JSON output")


def _switch_common_parser() -> argparse.ArgumentParser:
    """构造 ``switch`` 子命令共享的 ``--run/--timeout/--json`` 参数组。"""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--run", required=True, help="path to run.json")
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="request timeout"
    )
    _add_json_output(parser)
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


def _add_switch_parsers(subparsers: argparse._SubParsersAction) -> None:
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


def _build_parser() -> argparse.ArgumentParser:
    """构造完整的 ``p4nest`` 参数解析器。"""
    parser = argparse.ArgumentParser(prog="p4nest")
    subparsers = parser.add_subparsers(dest="command")

    build = subparsers.add_parser("build", help="compile P4 programs")
    _add_topology_args(build)
    _add_plugin_args(build)
    build.add_argument("--p4-source", default=None, help="default P4 source")
    _add_build_args(build)
    _add_p4c_args(build)
    _add_allow_external_outputs(build)

    run = subparsers.add_parser(
        "run", help="build, start, connect and apply flows"
    )
    _add_topology_args(run)
    _add_plugin_args(run)
    run.add_argument("--program", default=None, help="default BMv2 JSON")
    run.add_argument("--p4info", default=None, help="default P4Info")
    run.add_argument("--p4-source", default=None, help="default P4 source")
    run.add_argument("--flows", default=None, help="flows JSON")
    _add_build_args(run)
    _add_p4c_args(run)
    _add_allow_external_outputs(run)
    _add_bmv2_legacy_args(run)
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

    _add_switch_parsers(subparsers)

    migrate = subparsers.add_parser(
        "migrate-runtime", help="convert legacy runtime.json to flows.json"
    )
    migrate.add_argument("--topo", required=True, help="path to topology JSON")
    migrate.add_argument("--workdir", default=None, help="working directory")
    migrate.add_argument(
        "--output", default=None, help="output flows JSON (default: workdir/flows.json)"
    )
    migrate.add_argument(
        "--force", action="store_true", help="overwrite an existing output file"
    )

    validate = subparsers.add_parser("validate", help="validate topology JSON")
    _add_topology_args(validate)

    plugins = subparsers.add_parser(
        "plugins", help="inspect environment plugins"
    )
    plugins_sub = plugins.add_subparsers(dest="plugins_command")
    plugins_list = plugins_sub.add_parser("list", help="list plugins")
    _add_json_output(plugins_list)
    plugins_show = plugins_sub.add_parser("show", help="show one plugin")
    plugins_show.add_argument("name", help="plugin name")
    _add_json_output(plugins_show)

    subparsers.add_parser("doctor", help="check runtime dependencies")
    return parser


__all__ = ["_build_parser"]
