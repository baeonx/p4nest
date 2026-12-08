"""单台交换机的控制会话：把控制请求翻译成 ``ControlChannel`` 调用。

Responsibilities:
    - 为表项、action profile 与 packet-out 提供统一入口。
    - 把控制请求的语义映射到契约方法，不接触具体后端。

Boundaries:
    - 不维护 flows 或事务日志；这些属于 ``ControlService``。
    - 不导入 protobuf、gRPC 或具体控制器。

Thread safety:
    - 会话本身无锁；由 ``ControlService`` 的 worker 串行调用。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..contracts.controlplane import ControlChannel
from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    TableEntrySpec,
    TableEntryView,
    TableUpdate,
)


class SwitchSession:
    """一台交换机的控制会话。

    Args:
        name: 逻辑交换机名。
        channel: 已连接的控制通道。

    Invariants:
        - 会话只服务 ``name`` 对应的通道。
        - 不缓存设备状态；每次读写都直达通道。
    """

    def __init__(self, name: str, channel: ControlChannel) -> None:
        """保存交换机名与通道。

        Raises:
            ValueError: ``name`` 为空。
        """
        if not name:
            raise ValueError("switch name must not be empty")
        self.name = name
        self.channel = channel

    def insert(self, entry: TableEntrySpec) -> None:
        """插入一条表项。"""
        self.channel.write_batch([TableUpdate.insert(entry)])

    def modify(self, entry: TableEntrySpec) -> None:
        """修改一条表项。"""
        self.channel.write_batch([TableUpdate.modify(entry)])

    def delete(self, entry: TableEntrySpec) -> None:
        """删除一条表项。"""
        self.channel.delete(entry)

    def set_default(
        self,
        table: str,
        action: str,
        params: dict[str, Any] | None = None,
    ) -> None:
        """设置表的默认动作。

        用 ``write_batch`` 表达，避免为默认动作单独扩展契约。
        """
        entry = TableEntrySpec(
            table=table,
            action=action,
            params=params or {},
            default_action=True,
        )
        self.channel.write_batch([TableUpdate.modify(entry)])

    def apply(self, updates: Sequence[TableUpdate]) -> None:
        """按顺序应用一批表项更新。"""
        self.channel.write_batch(list(updates))

    def read(self, table: str | None = None) -> list[TableEntryView]:
        """读取表项，可限定单张表。"""
        return self.channel.read(table)

    def insert_member(self, member: ActionProfileMemberSpec) -> None:
        """插入或更新一个 member。"""
        self.channel.write_member(member)

    def modify_member(self, member: ActionProfileMemberSpec) -> None:
        """修改一个 member；契约按 upsert 处理。"""
        self.channel.write_member(member)

    def delete_member(self, member: ActionProfileMemberSpec) -> None:
        """删除一个 member。"""
        self.channel.delete_member(member)

    def read_members(
        self, action_profile: str | None = None
    ) -> list[ActionProfileMemberView]:
        """读取 member。"""
        return self.channel.read_members(action_profile)

    def insert_group(self, group: ActionProfileGroupSpec) -> None:
        """插入或更新一个 group。"""
        self.channel.write_group(group)

    def modify_group(self, group: ActionProfileGroupSpec) -> None:
        """修改一个 group；契约按 upsert 处理。"""
        self.channel.write_group(group)

    def delete_group(self, group: ActionProfileGroupSpec) -> None:
        """删除一个 group。"""
        self.channel.delete_group(group)

    def read_groups(
        self, action_profile: str | None = None
    ) -> list[ActionProfileGroupView]:
        """读取 group。"""
        return self.channel.read_groups(action_profile)

    def packet_out(
        self,
        payload: bytes,
        metadata: dict[int, bytes] | None = None,
    ) -> None:
        """通过 packet-out 路径注入报文。"""
        self.channel.packet_out(payload, metadata or {})


__all__ = ["SwitchSession"]
