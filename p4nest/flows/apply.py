"""把 ``flows.json`` 应用到控制通道。

Responsibilities:
    - 校验流表引用的交换机都存在。
    - 按 member → group → 表项的顺序写入。
    - 把后端错误翻译成带交换机名的 ``ControlPlaneError``。

Boundaries:
    - 不解析文件格式细节；由 ``FlowConfig`` 负责。
    - 不依赖 protobuf、具体控制器或 Mininet。

Thread safety:
    - 调用方负责串行化写操作；本模块不共享状态。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import Protocol, runtime_checkable

from ..model.errors import ControlPlaneError, FlowError
from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    TableEntrySpec,
    TableUpdate,
)
from .config import FlowConfig


@runtime_checkable
class FlowChannel(Protocol):
    """flows 应用所需的最小控制通道能力。

    Invariants:
        - 三个方法都必须把后端异常翻译成 ``ControlPlaneError``。
        - ``write_batch`` 按顺序应用更新。
    """

    def write_member(self, member: ActionProfileMemberSpec) -> None:
        """插入或更新一个 action profile member。"""

    def write_group(self, group: ActionProfileGroupSpec) -> None:
        """插入或更新一个 action profile group。"""

    def write_batch(self, updates: Sequence[TableUpdate]) -> None:
        """按顺序应用一批表项更新。"""


def apply_flows(
    channels: Mapping[str, FlowChannel],
    flows: FlowConfig | Path,
) -> None:
    """把流表应用到所有被引用的交换机。

    跨交换机不是原子的；单台交换机内的表项通过一次批量写入提交。

    Args:
        channels: 交换机名到控制通道的映射。
        flows: 已解析的配置或 ``flows.json`` 路径。

    Raises:
        FlowError: 配置引用了未知交换机，或配置校验失败。
        ControlPlaneError: 任一通道拒绝写入；错误带交换机名前缀。
    """
    config = (
        flows if isinstance(flows, FlowConfig) else FlowConfig.from_file(Path(flows))
    )
    referenced = set(config.entries) | set(config.members) | set(config.groups)
    unknown = referenced.difference(channels)
    if unknown:
        raise FlowError(f"flows reference unknown switches: {sorted(unknown)}")
    config.validate()

    for switch in sorted(referenced):
        channel = channels[switch]
        for member in config.members_for_switch(switch):
            _write(switch, partial(channel.write_member, member))
        for group in config.groups_for_switch(switch):
            _write(switch, partial(channel.write_group, group))
        updates = _table_updates(config.for_switch(switch))
        if updates:
            _write(switch, partial(channel.write_batch, updates))


def _table_updates(entries: Sequence[TableEntrySpec]) -> list[TableUpdate]:
    """把表项转换成更新序列；默认动作使用 ``modify``。"""
    return [
        TableUpdate.modify(entry) if entry.default_action else TableUpdate.insert(entry)
        for entry in entries
    ]


def _write(switch: str, action: Callable[[], None]) -> None:
    """执行一次写入，并把 ``ControlPlaneError`` 加上交换机前缀。"""
    try:
        action()
    except ControlPlaneError as exc:
        raise ControlPlaneError(f"switch {switch}: {exc}") from exc


__all__ = ["FlowChannel", "apply_flows"]
