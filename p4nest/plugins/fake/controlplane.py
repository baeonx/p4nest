"""假控制面：在内存中维护表项与 action profile。

Responsibilities:
    - 实现 ``ControlPlane``/``ControlChannel`` 端口，不连接真实交换机。
    - 记录 pipeline、表项、member/group 与 packet-out，供核心测试断言。

Boundaries:
    - 不解析 P4Info，也不编码 protobuf。
    - 不持久化；状态只存在于进程内。

Thread safety:
    - 由内核或控制服务串行调用；不额外加锁。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from ...contracts.compiler import PipelineArtifacts
from ...contracts.diagnostics import Diagnostic
from ...model.runtime import ControlEndpoint
from ...model.table import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    TableEntrySpec,
    TableEntryView,
    TableUpdate,
)


class FakeChannel:
    """一台假交换机的内存通道。

    Args:
        endpoint: 该通道绑定的控制端点。

    Invariants:
        - ``close`` 幂等。
        - ``write``/``write_member``/``write_group`` 按 upsert 处理。
    """

    def __init__(self, endpoint: ControlEndpoint) -> None:
        """保存端点并初始化空状态。"""
        self._endpoint = endpoint
        self._connected = False
        self._entries: list[TableEntrySpec] = []
        self._members: list[ActionProfileMemberSpec] = []
        self._groups: list[ActionProfileGroupSpec] = []
        self.installed: PipelineArtifacts | None = None
        self.packets: list[tuple[bytes, dict[int, bytes]]] = []

    @property
    def endpoint(self) -> ControlEndpoint:
        """返回该通道绑定的端点。"""
        return self._endpoint

    @property
    def connected(self) -> bool:
        """返回通道是否已连接。"""
        return self._connected

    def connect(self) -> None:
        """标记通道已连接。"""
        self._connected = True

    def close(self) -> None:
        """关闭通道；幂等。"""
        self._connected = False

    def install_pipeline(self, artifacts: PipelineArtifacts) -> None:
        """记录已安装的 pipeline。"""
        self.installed = artifacts

    def write(self, entry: TableEntrySpec) -> None:
        """插入或更新一条表项。"""
        self._upsert_entry(entry)

    def delete(self, entry: TableEntrySpec) -> None:
        """删除一条表项。"""
        self._entries = [
            current for current in self._entries if _entry_key(current) != _entry_key(entry)
        ]

    def write_batch(self, updates: Sequence[TableUpdate]) -> None:
        """按顺序应用一批表项更新。"""
        for update in updates:
            if update.kind == "delete":
                self.delete(update.entry)
            else:
                self.write(update.entry)

    def read(self, table: str | None = None) -> list[TableEntryView]:
        """读取表项视图，可限定单张表。"""
        return [
            TableEntryView(
                table=entry.table,
                match=dict(entry.match),
                action=entry.action or "",
                params=dict(entry.params),
                priority=entry.priority,
                default=entry.default_action,
                action_profile_member_id=entry.action_profile_member_id,
                action_profile_group_id=entry.action_profile_group_id,
            )
            for entry in self._entries
            if table is None or entry.table == table
        ]

    def write_member(self, member: ActionProfileMemberSpec) -> None:
        """插入或更新一个 member。"""
        self._members = [
            current
            for current in self._members
            if (current.action_profile, current.member_id)
            != (member.action_profile, member.member_id)
        ]
        self._members.append(member)

    def delete_member(self, member: ActionProfileMemberSpec) -> None:
        """删除一个 member。"""
        self._members = [
            current
            for current in self._members
            if (current.action_profile, current.member_id)
            != (member.action_profile, member.member_id)
        ]

    def read_members(
        self, action_profile: str | None = None
    ) -> list[ActionProfileMemberView]:
        """读取 member 视图。"""
        return [
            ActionProfileMemberView(
                action_profile=member.action_profile,
                member_id=member.member_id,
                action=member.action,
                params=dict(member.params),
            )
            for member in self._members
            if action_profile is None or member.action_profile == action_profile
        ]

    def write_group(self, group: ActionProfileGroupSpec) -> None:
        """插入或更新一个 group。"""
        self._groups = [
            current
            for current in self._groups
            if (current.action_profile, current.group_id)
            != (group.action_profile, group.group_id)
        ]
        self._groups.append(group)

    def delete_group(self, group: ActionProfileGroupSpec) -> None:
        """删除一个 group。"""
        self._groups = [
            current
            for current in self._groups
            if (current.action_profile, current.group_id)
            != (group.action_profile, group.group_id)
        ]

    def read_groups(
        self, action_profile: str | None = None
    ) -> list[ActionProfileGroupView]:
        """读取 group 视图。"""
        return [
            ActionProfileGroupView(
                action_profile=group.action_profile,
                group_id=group.group_id,
                members=group.members,
                max_size=group.max_size,
            )
            for group in self._groups
            if action_profile is None or group.action_profile == action_profile
        ]

    def packet_out(self, payload: bytes, metadata: Mapping[str, Any]) -> None:
        """记录一次 packet-out。"""
        self.packets.append((bytes(payload), dict(metadata)))

    def _upsert_entry(self, entry: TableEntrySpec) -> None:
        """替换同键表项，没有则追加。"""
        key = _entry_key(entry)
        self._entries = [
            current for current in self._entries if _entry_key(current) != key
        ]
        self._entries.append(entry)


class FakeControlPlane:
    """为每台交换机创建 :class:`FakeChannel`。"""

    def check(
        self,
        endpoints: Mapping[str, ControlEndpoint],
        options: Mapping[str, Any],
    ) -> tuple[Diagnostic, ...]:
        """返回环境诊断；假控制面没有外部依赖。"""
        return ()

    def open(
        self,
        endpoint: ControlEndpoint,
        options: Mapping[str, Any],
    ) -> FakeChannel:
        """为单台交换机创建未连接的通道。"""
        return FakeChannel(endpoint)


def _entry_key(entry: TableEntrySpec) -> tuple[str, str, int | None, bool]:
    """返回表项的规范化比较键。"""
    return (
        entry.table,
        json.dumps(dict(entry.match), sort_keys=True, default=str),
        entry.priority,
        entry.default_action,
    )


__all__ = ["FakeChannel", "FakeControlPlane"]
