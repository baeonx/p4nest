"""交换机集合与分组操作。

Responsibilities:
    - 提供按名称索引的只读交换机集合。
    - 记录分组、成员交换机与组级程序源。

Boundaries:
    - 不解析拓扑、不分配端口、不启动网络。
    - 分组修改通过 ``Lab`` 的私有回调完成。

Thread safety:
    - 集合本身无锁；由 ``Lab`` 单线程生命周期保护。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from .errors import PlanError
from .topology import SwitchSpec


class SwitchCollection:
    """按名称索引的交换机集合。

    Args:
        switches: 交换机名到拓扑声明的映射。

    Invariants:
        - 构造时复制输入映射，之后不随外部修改变化。
    """

    def __init__(self, switches: Mapping[str, SwitchSpec]) -> None:
        """保存交换机映射副本。"""
        self._switches = dict(switches)

    def names(self) -> tuple[str, ...]:
        """返回按插入顺序排列的交换机名。"""
        return tuple(self._switches)

    def get(self, name: str) -> SwitchSpec:
        """按名称返回交换机。

        Raises:
            PlanError: 交换机未知。
        """
        try:
            return self._switches[name]
        except KeyError as exc:
            raise PlanError(f"unknown switch: {name}") from exc

    def __getitem__(self, name: str) -> SwitchSpec:
        """按名称返回交换机。"""
        return self.get(name)

    def __iter__(self) -> Iterator[SwitchSpec]:
        """按插入顺序迭代交换机。"""
        return iter(self._switches.values())

    def __len__(self) -> int:
        """返回交换机数量。"""
        return len(self._switches)

    def __contains__(self, name: object) -> bool:
        """判断交换机名或声明是否属于集合。"""
        if isinstance(name, SwitchSpec):
            name = name.name
        return name in self._switches


class SwitchGroup:
    """一组共享程序源的交换机。

    Args:
        name: 组名。
        lab: 拥有该组的 ``Lab``；分组修改通过它完成。

    Invariants:
        - ``switches`` 是组内交换机名的只读快照。
        - ``program_source`` 为 ``None`` 表示尚未指定组程序。
    """

    def __init__(self, name: str, lab: Any) -> None:
        """保存组名与所属 ``Lab``。"""
        self.name = name
        self._lab = lab
        self._switches: list[str] = []
        self.program_source: Path | None = None

    @property
    def switches(self) -> tuple[str, ...]:
        """返回组内交换机名。"""
        return tuple(self._switches)

    def add(self, *switches: str | SwitchSpec, move: bool = False) -> SwitchGroup:
        """把一个或多个交换机加入组。"""
        for item in switches:
            name = self._lab._switch_name(item)
            self._lab._add_switch_to_group(self, name, move)
        return self

    def remove(self, *switches: str | SwitchSpec) -> SwitchGroup:
        """把一个或多个交换机移出组。"""
        for item in switches:
            name = self._lab._switch_name(item)
            self._lab._remove_switch_from_group(self, name)
        return self

    def assign_program(self, source: str | Path) -> SwitchGroup:
        """为组指定统一程序源。"""
        self._lab._assign_group_program(self, source)
        return self

    def __len__(self) -> int:
        """返回组内交换机数量。"""
        return len(self._switches)

    def __contains__(self, name: object) -> bool:
        """判断交换机名或声明是否在组内。"""
        if isinstance(name, SwitchSpec):
            name = name.name
        return name in self._switches

    def __repr__(self) -> str:
        """返回调试表示。"""
        return (
            f"SwitchGroup(name={self.name!r}, switches={self.switches!r}, "
            f"program_source={self.program_source!r})"
        )
