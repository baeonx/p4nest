from __future__ import annotations

from pathlib import Path
from typing import Any, Iterator, Mapping

from .errors import PlanError
from .topology import SwitchSpec


class SwitchCollection:
    def __init__(self, switches: Mapping[str, SwitchSpec]) -> None:
        self._switches = dict(switches)

    def names(self) -> tuple[str, ...]:
        return tuple(self._switches)

    def get(self, name: str) -> SwitchSpec:
        try:
            return self._switches[name]
        except KeyError as exc:
            raise PlanError(f"unknown switch: {name}") from exc

    def __getitem__(self, name: str) -> SwitchSpec:
        return self.get(name)

    def __iter__(self) -> Iterator[SwitchSpec]:
        return iter(self._switches.values())

    def __len__(self) -> int:
        return len(self._switches)

    def __contains__(self, name: object) -> bool:
        if isinstance(name, SwitchSpec):
            name = name.name
        return name in self._switches


class SwitchGroup:
    def __init__(self, name: str, lab: Any) -> None:
        self.name = name
        self._lab = lab
        self._switches: list[str] = []
        self.program_source: Path | None = None

    @property
    def switches(self) -> tuple[str, ...]:
        return tuple(self._switches)

    def add(self, *switches: str | SwitchSpec, move: bool = False) -> "SwitchGroup":
        for item in switches:
            name = self._lab._switch_name(item)
            self._lab._add_switch_to_group(self, name, move)
        return self

    def remove(self, *switches: str | SwitchSpec) -> "SwitchGroup":
        for item in switches:
            name = self._lab._switch_name(item)
            self._lab._remove_switch_from_group(self, name)
        return self

    def assign_program(self, source: str | Path) -> "SwitchGroup":
        self._lab._assign_group_program(self, source)
        return self

    def __len__(self) -> int:
        return len(self._switches)

    def __contains__(self, name: object) -> bool:
        if isinstance(name, SwitchSpec):
            name = name.name
        return name in self._switches

    def __repr__(self) -> str:
        return (
            f"SwitchGroup(name={self.name!r}, switches={self.switches!r}, "
            f"program_source={self.program_source!r})"
        )
