"""CLI 结果渲染。

Responsibilities:
    - 把流表、表项、成员与事务结果打印成文本或 JSON。

Boundaries:
    - 只负责格式化；不读取文件、不连接交换机。
    - 文本格式保持既有 CLI 输出兼容。

Thread safety:
    - 纯输出函数；依赖调用方的 ``stdout``。
"""

from __future__ import annotations

from collections.abc import Mapping

from .common import print_json


def print_reads(result: object) -> None:
    """打印 ``Lab.read_flows()`` 的返回值。"""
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


def print_switch_result(value: object, *, as_json: bool) -> None:
    """打印表项、成员或 group 查询结果。

    Args:
        value: 控制面返回的结果。
        as_json: 是否输出 JSON。
    """
    if as_json:
        print_json(value)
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


def print_journal_result(value: object, *, as_json: bool) -> None:
    """打印事务日志结果。

    Args:
        value: 控制面返回的结果。
        as_json: 是否输出 JSON。
    """
    if as_json:
        print_json(value)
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


__all__ = ["print_journal_result", "print_reads", "print_switch_result"]
