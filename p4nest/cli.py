from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

from .errors import P4NestError
from .session import Lab
from .topology import Topology


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="p4nest")
    subparsers = parser.add_subparsers(dest="command")

    build = subparsers.add_parser("build", help="compile P4 programs")
    build.add_argument("--topo", required=True, help="path to topology JSON")
    build.add_argument("--workdir", default=None, help="working directory")
    build.add_argument("--name", default=None, help="topology name override")
    build.add_argument(
        "--plugin", default=None, help="environment plugin name"
    )
    build.add_argument(
        "--plugin-opt",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help="plugin option; value parsed as JSON when possible",
    )
    build.add_argument("--p4-source", default=None, help="default P4 source")
    build.add_argument(
        "--build",
        choices=("auto", "always", "never"),
        default="auto",
        help="build mode",
    )
    build.add_argument("--build-dir", default=None, help="build directory")
    build.add_argument("--force", action="store_true", help="force recompilation")
    build.add_argument(
        "--p4c",
        default=None,
        help="deprecated: use --plugin-opt p4c=...",
    )
    build.add_argument(
        "--p4c-arg",
        action="append",
        default=None,
        help="deprecated: use --plugin-opt p4c_args=[...]",
    )
    build.add_argument(
        "--allow-external-outputs",
        action="store_true",
        help="allow build outputs outside workdir/build_dir",
    )

    run = subparsers.add_parser("run", help="build, start, connect and apply flows")
    run.add_argument("--topo", required=True, help="path to topology JSON")
    run.add_argument("--workdir", default=None, help="working directory")
    run.add_argument("--name", default=None, help="topology name override")
    run.add_argument(
        "--plugin", default=None, help="environment plugin name"
    )
    run.add_argument(
        "--plugin-opt",
        action="append",
        default=None,
        metavar="KEY=VALUE",
        help="plugin option; value parsed as JSON when possible",
    )
    run.add_argument("--program", default=None, help="default BMv2 JSON")
    run.add_argument("--p4info", default=None, help="default P4Info")
    run.add_argument("--p4-source", default=None, help="default P4 source")
    run.add_argument("--flows", default=None, help="flows JSON")
    run.add_argument(
        "--build",
        choices=("auto", "always", "never"),
        default="auto",
        help="build mode",
    )
    run.add_argument("--build-dir", default=None, help="build directory")
    run.add_argument("--force", action="store_true", help="force recompilation")
    run.add_argument(
        "--p4c",
        default=None,
        help="deprecated: use --plugin-opt p4c=...",
    )
    run.add_argument(
        "--p4c-arg",
        action="append",
        default=None,
        help="deprecated: use --plugin-opt p4c_args=[...]",
    )
    run.add_argument(
        "--allow-external-outputs",
        action="store_true",
        help="allow build outputs outside workdir/build_dir",
    )
    run.add_argument(
        "--bmv2-exe",
        default=None,
        help="deprecated: use --plugin-opt bmv2_exe=...",
    )
    run.add_argument(
        "--grpc-base",
        type=int,
        default=None,
        help="deprecated: use --plugin-opt grpc_base=...",
    )
    run.add_argument(
        "--thrift-base",
        type=int,
        default=None,
        help="deprecated: use --plugin-opt thrift_base=...",
    )
    run.add_argument(
        "--device-id-base",
        type=int,
        default=None,
        help="deprecated: use --plugin-opt device_id_base=...",
    )
    run.add_argument("--log-dir", default=None, help="log directory")
    run.add_argument("--pcap-dir", default=None, help="pcap directory")
    run.add_argument("--no-cli", action="store_true", help="do not enter Mininet CLI")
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

    switch = subparsers.add_parser("switch", help="runtime switch control")
    switch_sub = switch.add_subparsers(dest="switch_command")
    switch_common = argparse.ArgumentParser(add_help=False)
    switch_common.add_argument("--run", required=True, help="path to run.json")
    switch_common.add_argument("--timeout", type=float, default=30.0, help="request timeout")
    switch_common.add_argument("--json", action="store_true", help="JSON output")

    switch_list = switch_sub.add_parser("list", parents=[switch_common], help="list switches")
    switch_list.set_defaults(switch_command="list")

    switch_read = switch_sub.add_parser("read", parents=[switch_common], help="read tables")
    switch_read.add_argument("--switch", required=True, help="switch name")
    switch_read.add_argument("--table", default=None, help="table name")

    for name in ("insert", "modify", "delete"):
        command = switch_sub.add_parser(name, parents=[switch_common], help=f"{name} entry")
        command.add_argument("--switch", required=True, help="switch name")
        command.add_argument("--entry", required=True, help="entry JSON file")
        command.set_defaults(switch_command=name)

    switch_default = switch_sub.add_parser("default", parents=[switch_common], help="set default action")
    switch_default.add_argument("--switch", required=True, help="switch name")
    switch_default.add_argument("--table", required=True, help="table name")
    switch_default.add_argument("--action", required=True, help="action name")
    switch_default.add_argument("--params", default="{}", help="action params JSON")

    switch_apply = switch_sub.add_parser("apply", parents=[switch_common], help="apply updates")
    switch_apply.add_argument("--switch", required=True, help="switch name")
    switch_apply.add_argument("--updates", required=True, help="updates JSON file")

    for name in ("member", "group"):
        parent = switch_sub.add_parser(name, help=f"{name} control")
        parent_sub = parent.add_subparsers(dest=f"{name}_command")
        read = parent_sub.add_parser("read", parents=[switch_common], help=f"read {name}")
        read.add_argument("--switch", required=True, help="switch name")
        read.add_argument("--action-profile", default=None, help="action profile name")
        for verb in ("insert", "modify", "delete"):
            command = parent_sub.add_parser(verb, parents=[switch_common], help=f"{verb} {name}")
            command.add_argument("--switch", required=True, help="switch name")
            command.add_argument("--entry", required=True, help=f"{name} JSON file")

    switch_packet = switch_sub.add_parser("packet-out", parents=[switch_common], help="send PacketOut")
    switch_packet.add_argument("--switch", required=True, help="switch name")
    switch_packet.add_argument("--payload", required=True, help="payload binary file")
    switch_packet.add_argument("--metadata", default="{}", help="metadata JSON object")

    switch_journal = switch_sub.add_parser("journal", help="transaction journal")
    journal_sub = switch_journal.add_subparsers(dest="journal_command")
    journal_list = journal_sub.add_parser("list", parents=[switch_common], help="list journals")
    journal_list.add_argument("--switch", default=None, help="filter switch")
    journal_show = journal_sub.add_parser("show", parents=[switch_common], help="show journal")
    journal_show.add_argument("--id", required=True, help="request id")

    switch_recover = switch_sub.add_parser("recover", parents=[switch_common], help="recover transactions")
    switch_recover.set_defaults(switch_command="recover")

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
    validate.add_argument("--topo", required=True, help="path to topology JSON")
    validate.add_argument("--workdir", default=None, help="working directory")
    validate.add_argument("--name", default=None, help="topology name override")

    plugins = subparsers.add_parser("plugins", help="inspect environment plugins")
    plugins_sub = plugins.add_subparsers(dest="plugins_command")
    plugins_list = plugins_sub.add_parser("list", help="list plugins")
    plugins_list.add_argument("--json", action="store_true", help="JSON output")
    plugins_show = plugins_sub.add_parser("show", help="show one plugin")
    plugins_show.add_argument("name", help="plugin name")
    plugins_show.add_argument("--json", action="store_true", help="JSON output")

    subparsers.add_parser("doctor", help="check runtime dependencies")
    return parser


def _print_reads(result: object) -> None:
    if not isinstance(result, Mapping):
        return
    for switch, entries in result.items():
        print(f"{switch}:")
        for entry in entries:
            print(
                f"  table={entry.table} match={dict(entry.match)} "
                f"action={entry.action} params={dict(entry.params)} "
                f"priority={entry.priority} default={entry.default}"
            )


def _read_json(path: str, label: str) -> object:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise P4NestError(f"cannot read {label} {path}: {exc}") from exc


def _print_switch_result(value: object, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(value, indent=2, ensure_ascii=False))
        return
    if isinstance(value, list):
        for entry in value:
            if not isinstance(entry, dict):
                print(entry)
                continue
            record_type = entry.get("type", "table")
            if record_type == "member":
                print(
                    f"member action_profile={entry.get('action_profile')} "
                    f"member_id={entry.get('member_id')} action={entry.get('action')} "
                    f"params={entry.get('params')}"
                )
            elif record_type == "group":
                print(
                    f"group action_profile={entry.get('action_profile')} "
                    f"group_id={entry.get('group_id')} members={entry.get('members')} "
                    f"weights={entry.get('weights')} max_size={entry.get('max_size')}"
                )
            else:
                print(
                    f"table={entry.get('table')} match={entry.get('match')} "
                    f"action={entry.get('action')} params={entry.get('params')} "
                    f"member_id={entry.get('action_profile_member_id')} "
                    f"group_id={entry.get('action_profile_group_id')} "
                    f"priority={entry.get('priority')} default={entry.get('default')}"
                )
        return
    print(value)


def _print_journal_result(value: object, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(value, indent=2, ensure_ascii=False))
        return
    if isinstance(value, list):
        for journal in value:
            if not isinstance(journal, dict):
                print(journal)
                continue
            print(
                f"id={journal.get('request_id')} switch={journal.get('switch')} "
                f"state={journal.get('tx_state')} error={journal.get('error')}"
            )
        return
    print(value)


def _switch_main(args: argparse.Namespace) -> int:
    from .control.client import ControlClient
    from .p4rt.action_profile import (
        group_from_dict,
        member_from_dict,
    )
    from .p4rt.entry import entry_from_dict, update_from_dict

    command = args.switch_command
    if command is None:
        raise P4NestError("switch command is required")
    run = Path(args.run)
    if command == "list":
        data = _read_json(str(run), "run.json")
        if not isinstance(data, dict):
            raise P4NestError("run.json must contain an object")
        switches = data.get("switches", {})
        payload = {
            "status": data.get("status"),
            "control_socket": data.get("control_socket"),
            "flows_path": data.get("flows_path"),
            "switches": switches,
        }
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(f"status: {payload['status']}")
            print(f"control_socket: {payload['control_socket']}")
            print(f"flows_path: {payload['flows_path']}")
            for name, switch in switches.items():
                print(
                    f"{name}: grpc={switch.get('grpc_port')} "
                    f"device_id={switch.get('device_id')} "
                    f"p4info={switch.get('p4info_path')}"
                )
        return 0

    if command == "journal":
        subcommand = getattr(args, "journal_command", None)
        if subcommand is None:
            raise P4NestError("journal command is required")
        with ControlClient.from_run(run, timeout=args.timeout) as client:
            if subcommand == "list":
                result = client.journal_list()
            else:
                result = client.journal_show(args.id)
        _print_journal_result(result, as_json=args.json)
        return 0

    if command == "recover":
        with ControlClient.from_run(run, timeout=args.timeout) as client:
            result = client.recover()
        _print_journal_result(result, as_json=args.json)
        return 0

    if command in ("member", "group"):
        subcommand = getattr(args, f"{command}_command", None)
        if subcommand is None:
            raise P4NestError(f"{command} command is required")
        with ControlClient.from_run(run, timeout=args.timeout) as client:
            switch = client.switch(args.switch)
            if subcommand == "read":
                result = (
                    switch.member_read(args.action_profile)
                    if command == "member"
                    else switch.group_read(args.action_profile)
                )
            else:
                parser = member_from_dict if command == "member" else group_from_dict
                value = parser(_read_json(args.entry, command))
                if subcommand == "insert":
                    result = (
                        switch.member_insert(value)
                        if command == "member"
                        else switch.group_insert(value)
                    )
                elif subcommand == "modify":
                    result = (
                        switch.member_modify(value)
                        if command == "member"
                        else switch.group_modify(value)
                    )
                else:
                    result = (
                        switch.member_delete(value)
                        if command == "member"
                        else switch.group_delete(value)
                    )
        _print_switch_result(result, as_json=args.json)
        return 0

    if command == "packet-out":
        try:
            payload = Path(args.payload).read_bytes()
        except OSError as exc:
            raise P4NestError(f"cannot read payload {args.payload}: {exc}") from exc
        try:
            metadata = json.loads(args.metadata)
        except json.JSONDecodeError as exc:
            raise P4NestError(f"invalid --metadata JSON: {exc}") from exc
        if not isinstance(metadata, dict):
            raise P4NestError("--metadata must be a JSON object")
        decoded: dict[int, bytes] = {}
        for key, value in metadata.items():
            if not isinstance(value, str):
                raise P4NestError("metadata values must be base64 strings")
            try:
                decoded[int(key)] = base64.b64decode(value, validate=True)
            except Exception as exc:
                raise P4NestError(f"invalid metadata {key!r}: {exc}") from exc
        with ControlClient.from_run(run, timeout=args.timeout) as client:
            result = client.switch(args.switch).packet_out(payload, decoded)
        _print_switch_result(result, as_json=args.json)
        return 0

    with ControlClient.from_run(run, timeout=args.timeout) as client:
        switch = client.switch(args.switch)
        if command == "read":
            result = switch.read(args.table)
        elif command in ("insert", "modify", "delete"):
            entry = entry_from_dict(_read_json(args.entry, "entry"))
            if command == "insert":
                result = switch.insert(entry)
            elif command == "modify":
                result = switch.modify(entry)
            else:
                result = switch.delete(entry)
        elif command == "default":
            try:
                params = json.loads(args.params)
            except json.JSONDecodeError as exc:
                raise P4NestError(f"invalid --params JSON: {exc}") from exc
            if not isinstance(params, dict):
                raise P4NestError("--params must be a JSON object")
            result = switch.set_default(args.table, args.action, params)
        elif command == "apply":
            data = _read_json(args.updates, "updates")
            raw = data.get("updates") if isinstance(data, dict) else data
            if not isinstance(raw, list) or not raw:
                raise P4NestError("updates file must contain a non-empty updates list")
            result = switch.apply([update_from_dict(item) for item in raw])
        else:
            raise P4NestError(f"unknown switch command: {command}")
    _print_switch_result(result, as_json=args.json)
    return 0


def _parse_plugin_options(items: list[str] | None) -> dict[str, object]:
    """解析 ``--plugin-opt KEY=VALUE`` 列表。

    Args:
        items: 原始 ``KEY=VALUE`` 文本；``None`` 表示没有提供。

    Returns:
        键到值的字典；值优先按 JSON 解析，失败时保留字符串。

    Raises:
        P4NestError: 缺少 ``=`` 或键为空。
    """
    options: dict[str, object] = {}
    for item in items or ():
        key, separator, raw = item.partition("=")
        if not separator or not key.strip():
            raise P4NestError(
                f"invalid --plugin-opt {item!r}; expected KEY=VALUE"
            )
        try:
            value: object = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        options[key.strip()] = value
    return options


def _plugins_main(args: argparse.Namespace) -> int:
    """处理 ``plugins list/show`` 子命令。"""
    from .kernel import PluginRegistry

    registry = PluginRegistry()
    command = args.plugins_command
    if command == "list":
        descriptors = [registry.describe(name) for name in registry.names()]
        payload = [
            {
                "name": descriptor.name,
                "source": descriptor.source,
                "target": descriptor.target,
            }
            for descriptor in descriptors
        ]
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            for descriptor in descriptors:
                print(f"{descriptor.name} ({descriptor.source})")
        return 0

    if command == "show":
        descriptor = registry.describe(args.name)
        manifest = registry.resolve(args.name).manifest
        payload = {
            "name": manifest.name,
            "version": manifest.version,
            "contract_version": manifest.contract_version,
            "source": descriptor.source,
            "target": descriptor.target,
            "switch_types": list(manifest.switch_types),
            "capabilities": sorted(manifest.capabilities),
            "required_commands": list(manifest.required_commands),
            "description": manifest.description,
        }
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
            return 0
        print(f"name: {payload['name']}")
        print(f"version: {payload['version']}")
        print(f"contract: {payload['contract_version']}")
        print(f"source: {payload['source']}")
        print(f"target: {payload['target']}")
        print(f"switch_types: {', '.join(payload['switch_types'])}")
        print(f"capabilities: {', '.join(payload['capabilities'])}")
        print(
            "required_commands: "
            + (", ".join(payload["required_commands"]) or "-")
        )
        print(f"description: {payload['description']}")
        return 0

    raise P4NestError("plugins command is required (list or show)")


def _doctor() -> int:
    checks: list[tuple[str, bool, str]] = []
    checks.append(
        (
            "python",
            sys.version_info >= (3, 10),
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        )
    )
    for module in ("mininet", "grpc", "p4"):
        checks.append((f"module:{module}", importlib.util.find_spec(module) is not None, ""))
    for binary in ("simple_switch_grpc", "p4c-bm2-ss", "tc"):
        path = shutil.which(binary)
        checks.append((f"binary:{binary}", path is not None, path or ""))
    checks.append(("root", hasattr(os, "geteuid") and os.geteuid() == 0, ""))

    failed = False
    for name, ok, detail in checks:
        state = "ok" if ok else "missing"
        if not ok and name != "root":
            failed = True
        suffix = f" ({detail})" if detail else ""
        print(f"[{state}] {name}{suffix}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command not in (
        "build",
        "run",
        "migrate-runtime",
        "validate",
        "doctor",
        "switch",
        "plugins",
    ):
        parser.print_help()
        return 2

    try:
        if args.command == "doctor":
            return _doctor()

        if args.command == "plugins":
            return _plugins_main(args)

        if args.command == "switch":
            return _switch_main(args)

        if args.command == "validate":
            topology = Topology.from_file(
                args.topo, workdir=args.workdir, name=args.name
            )
            topology.validate()
            print(
                f"topology: {topology.name} hosts={len(topology.hosts)} "
                f"switches={len(topology.switches)} links={len(topology.links)}"
            )
            return 0

        if args.command == "migrate-runtime":
            from .migrate import migrate_runtime

            report = migrate_runtime(
                args.topo,
                workdir=args.workdir,
                output=args.output,
                force=args.force,
            )
            print(report.summary())
            return 0

        plugin_options = _parse_plugin_options(
            getattr(args, "plugin_opt", None)
        )
        lab = Lab.from_topology(
            args.topo,
            workdir=args.workdir,
            name=args.name,
            plugin=getattr(args, "plugin", None),
            plugin_options=plugin_options,
            program=getattr(args, "program", None),
            p4info=getattr(args, "p4info", None),
            p4_source=args.p4_source,
            flows=getattr(args, "flows", None),
            build=args.build,
            build_dir=args.build_dir,
            allow_external_outputs=args.allow_external_outputs,
            p4c=args.p4c,
            p4c_args=args.p4c_arg or (),
            bmv2_exe=getattr(args, "bmv2_exe", None),
            grpc_base=getattr(args, "grpc_base", None),
            thrift_base=getattr(args, "thrift_base", None),
            device_id_base=getattr(args, "device_id_base", None),
            log_dir=getattr(args, "log_dir", None),
            pcap_dir=getattr(args, "pcap_dir", None),
            quiet=getattr(args, "quiet", False),
        )

        if args.command == "build":
            report = lab.build(force=args.force)
            print(report.summary())
            return 0

        result = lab.run(
            cli=not args.no_cli and not args.read_only,
            read_only=args.read_only,
            force=args.force,
            control=getattr(args, "control", False),
        )
        if args.read_only:
            _print_reads(result)
        return 0
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 1
    except P4NestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
