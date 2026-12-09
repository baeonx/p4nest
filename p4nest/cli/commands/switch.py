"""``switch`` 子命令：运行时表项、成员与事务控制。"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path

from ...model.errors import P4NestError
from ..common import print_json, read_json
from ..render import print_journal_result, print_switch_result


def run(args: argparse.Namespace) -> int:
    """按 ``switch_command`` 分派到具体处理函数。

    Args:
        args: 已解析的命令行参数。

    Returns:
        进程退出码。

    Raises:
        P4NestError: 缺少子命令或命令未知。
    """
    command = args.switch_command
    if command is None:
        raise P4NestError("switch command is required")
    handler = _HANDLERS.get(command)
    if handler is None:
        raise P4NestError(f"unknown switch command: {command}")
    return handler(args)


def _list(args: argparse.Namespace) -> int:
    """打印 ``run.json`` 中的交换机摘要。"""
    data = read_json(args.run, "run.json")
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
        print_json(payload)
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


def _journal(args: argparse.Namespace) -> int:
    """查询事务日志。"""
    from ...control.client import ControlClient

    subcommand = getattr(args, "journal_command", None)
    if subcommand is None:
        raise P4NestError("journal command is required")
    with ControlClient.from_run(Path(args.run), timeout=args.timeout) as client:
        if subcommand == "list":
            result = client.journal_list()
        else:
            result = client.journal_show(args.id)
    print_journal_result(result, as_json=args.json)
    return 0


def _recover(args: argparse.Namespace) -> int:
    """恢复 ``IN_DOUBT`` 事务。"""
    from ...control.client import ControlClient

    with ControlClient.from_run(Path(args.run), timeout=args.timeout) as client:
        result = client.recover()
    print_journal_result(result, as_json=args.json)
    return 0


def _member_group(args: argparse.Namespace, kind: str) -> int:
    """执行 member/group 的读或写命令。"""
    from ...control.client import ControlClient
    from ...p4rt.action_profile import group_from_dict, member_from_dict

    subcommand = getattr(args, f"{kind}_command", None)
    if subcommand is None:
        raise P4NestError(f"{kind} command is required")
    with ControlClient.from_run(Path(args.run), timeout=args.timeout) as client:
        switch = client.switch(args.switch)
        if subcommand == "read":
            result = (
                switch.member_read(args.action_profile)
                if kind == "member"
                else switch.group_read(args.action_profile)
            )
        else:
            parser = member_from_dict if kind == "member" else group_from_dict
            value = parser(read_json(args.entry, kind))
            if subcommand == "insert":
                result = (
                    switch.member_insert(value)
                    if kind == "member"
                    else switch.group_insert(value)
                )
            elif subcommand == "modify":
                result = (
                    switch.member_modify(value)
                    if kind == "member"
                    else switch.group_modify(value)
                )
            else:
                result = (
                    switch.member_delete(value)
                    if kind == "member"
                    else switch.group_delete(value)
                )
    print_switch_result(result, as_json=args.json)
    return 0


def _packet_out(args: argparse.Namespace) -> int:
    """读取 payload/metadata 并发送 PacketOut。"""
    from ...control.client import ControlClient

    try:
        payload = Path(args.payload).read_bytes()
    except OSError as exc:
        raise P4NestError(
            f"cannot read payload {args.payload}: {exc}"
        ) from exc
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
    with ControlClient.from_run(Path(args.run), timeout=args.timeout) as client:
        result = client.switch(args.switch).packet_out(payload, decoded)
    print_switch_result(result, as_json=args.json)
    return 0


def _read(args: argparse.Namespace) -> int:
    """读取表项。"""
    from ...control.client import ControlClient

    with ControlClient.from_run(Path(args.run), timeout=args.timeout) as client:
        result = client.switch(args.switch).read(args.table)
    print_switch_result(result, as_json=args.json)
    return 0


def _write(args: argparse.Namespace) -> int:
    """插入、修改或删除一条表项。"""
    from ...control.client import ControlClient
    from ...p4rt.entry import entry_from_dict

    with ControlClient.from_run(Path(args.run), timeout=args.timeout) as client:
        switch = client.switch(args.switch)
        entry = entry_from_dict(read_json(args.entry, "entry"))
        if args.switch_command == "insert":
            result = switch.insert(entry)
        elif args.switch_command == "modify":
            result = switch.modify(entry)
        else:
            result = switch.delete(entry)
    print_switch_result(result, as_json=args.json)
    return 0


def _default(args: argparse.Namespace) -> int:
    """设置表的默认动作。"""
    from ...control.client import ControlClient

    with ControlClient.from_run(Path(args.run), timeout=args.timeout) as client:
        switch = client.switch(args.switch)
        try:
            params = json.loads(args.params)
        except json.JSONDecodeError as exc:
            raise P4NestError(f"invalid --params JSON: {exc}") from exc
        if not isinstance(params, dict):
            raise P4NestError("--params must be a JSON object")
        result = switch.set_default(args.table, args.action, params)
    print_switch_result(result, as_json=args.json)
    return 0


def _apply(args: argparse.Namespace) -> int:
    """批量应用更新。"""
    from ...control.client import ControlClient
    from ...p4rt.entry import update_from_dict

    with ControlClient.from_run(Path(args.run), timeout=args.timeout) as client:
        switch = client.switch(args.switch)
        data = read_json(args.updates, "updates")
        raw = data.get("updates") if isinstance(data, dict) else data
        if not isinstance(raw, list) or not raw:
            raise P4NestError(
                "updates file must contain a non-empty updates list"
            )
        result = switch.apply([update_from_dict(item) for item in raw])
    print_switch_result(result, as_json=args.json)
    return 0


_HANDLERS = {
    "list": _list,
    "journal": _journal,
    "recover": _recover,
    "packet-out": _packet_out,
    "read": _read,
    "insert": _write,
    "modify": _write,
    "delete": _write,
    "default": _default,
    "apply": _apply,
    "member": lambda args: _member_group(args, "member"),
    "group": lambda args: _member_group(args, "group"),
}


__all__ = ["run"]
