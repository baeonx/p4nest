from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping

from ..errors import FlowError
from ..p4rt.action_profile import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    GroupMember,
)
from ..p4rt.entry import TableEntrySpec
from .config import FlowConfig
from .match import Lpm, OptionalMatch, Range, Ternary, ValidMatch, serialize_match_value


def _nonempty(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise FlowError(f"{field} must be a non-empty string")
    return value


def _mapping(value: Any, field: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise FlowError(f"{field} must be a mapping")
    return dict(value)


def _priority(value: Any, *, required: bool) -> int | None:
    if value is None:
        if required:
            raise FlowError("priority is required")
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise FlowError("priority must be a positive integer")
    return value


class FlowBuilder:
    def __init__(self) -> None:
        self._entries: dict[str, list[TableEntrySpec]] = {}
        self._members: dict[str, list[ActionProfileMemberSpec]] = {}
        self._groups: dict[str, list[ActionProfileGroupSpec]] = {}

    def _append(self, switch: str, entry: TableEntrySpec) -> "FlowBuilder":
        self._entries.setdefault(switch, []).append(entry)
        return self

    def _match(
        self,
        match: Mapping[str, Any] | None,
        field: str,
        value: Any,
    ) -> dict[str, Any]:
        result = _mapping(match, "match")
        if field in result:
            raise FlowError(f"match field {field} is specified twice")
        result[field] = serialize_match_value(value)
        return result

    def add(
        self,
        switch: str,
        *,
        table: str,
        match: Mapping[str, Any] | None = None,
        action: str | None = None,
        params: Mapping[str, Any] | None = None,
        priority: int | None = None,
        default_action: bool = False,
        member_id: int | None = None,
        group_id: int | None = None,
    ) -> "FlowBuilder":
        switch = _nonempty(switch, "switch")
        table = _nonempty(table, "table")
        if action is not None:
            action = _nonempty(action, "action")
        if not isinstance(default_action, bool):
            raise FlowError("default_action must be bool")
        match_map = _mapping(match, "match")
        if default_action and match_map:
            raise FlowError("default action must not have match fields")
        if default_action and priority is not None:
            raise FlowError("default action must not have priority")
        if default_action and action is None:
            raise FlowError("default action requires action")
        selected = [action is not None, member_id is not None, group_id is not None]
        if sum(selected) != 1:
            raise FlowError(
                "exactly one of action, member_id, group_id is required"
            )
        for label, value in (("member_id", member_id), ("group_id", group_id)):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise FlowError(f"{label} must be a non-negative integer")
        params_map = _mapping(params, "params") if action is not None else {}
        if action is None and params_map:
            raise FlowError("params are only valid with action")
        match_map = {
            key: serialize_match_value(value) for key, value in match_map.items()
        }
        entry = TableEntrySpec(
            table=table,
            match=match_map,
            action=action,
            params=params_map,
            priority=_priority(priority, required=False),
            default_action=default_action,
            action_profile_member_id=member_id,
            action_profile_group_id=group_id,
        )
        return self._append(switch, entry)

    def add_member(
        self,
        switch: str,
        *,
        action_profile: str,
        member_id: int,
        action: str,
        params: Mapping[str, Any] | None = None,
    ) -> "FlowBuilder":
        switch = _nonempty(switch, "switch")
        member = ActionProfileMemberSpec(
            action_profile=action_profile,
            member_id=member_id,
            action=action,
            params=_mapping(params, "params"),
        )
        self._members.setdefault(switch, []).append(member)
        return self

    def add_group(
        self,
        switch: str,
        *,
        action_profile: str,
        group_id: int,
        members: Iterable[int],
        weights: Iterable[int] | None = None,
        max_size: int | None = None,
    ) -> "FlowBuilder":
        switch = _nonempty(switch, "switch")
        member_ids = list(members)
        weight_values = [1] * len(member_ids) if weights is None else list(weights)
        if len(weight_values) != len(member_ids):
            raise FlowError("weights must match members length")
        group = ActionProfileGroupSpec(
            action_profile=action_profile,
            group_id=group_id,
            members=tuple(
                GroupMember(member_id=member_id, weight=weight)
                for member_id, weight in zip(member_ids, weight_values)
            ),
            max_size=max_size,
        )
        self._groups.setdefault(switch, []).append(group)
        return self

    def add_spec(self, switch: str, entry: TableEntrySpec) -> "FlowBuilder":
        switch = _nonempty(switch, "switch")
        if not isinstance(entry, TableEntrySpec):
            raise FlowError("entry must be a TableEntrySpec")
        if not entry.table:
            raise FlowError("table must not be empty")
        selected = [
            entry.action is not None,
            entry.action_profile_member_id is not None,
            entry.action_profile_group_id is not None,
        ]
        if sum(selected) != 1:
            raise FlowError(
                "exactly one of action, member_id, group_id is required"
            )
        if entry.default_action and entry.action is None:
            raise FlowError("default action requires action")
        if entry.default_action and entry.match:
            raise FlowError("default action must not have match fields")
        if entry.default_action and entry.priority is not None:
            raise FlowError("default action must not have priority")
        normalized = TableEntrySpec(
            table=entry.table,
            match={
                key: serialize_match_value(value)
                for key, value in _mapping(entry.match, "match").items()
            },
            action=entry.action,
            params=_mapping(entry.params, "params"),
            priority=_priority(entry.priority, required=False),
            default_action=entry.default_action,
            action_profile_member_id=entry.action_profile_member_id,
            action_profile_group_id=entry.action_profile_group_id,
        )
        return self._append(switch, normalized)

    def add_exact(
        self,
        switch: str,
        *,
        table: str,
        match: Mapping[str, Any],
        action: str,
        params: Mapping[str, Any] | None = None,
    ) -> "FlowBuilder":
        if not isinstance(match, Mapping) or not match:
            raise FlowError("exact match must be a non-empty mapping")
        return self.add(
            switch,
            table=table,
            match=match,
            action=action,
            params=params,
        )

    def add_lpm(
        self,
        switch: str,
        *,
        table: str,
        field: str,
        network: str | tuple[str, int] | Lpm,
        action: str,
        params: Mapping[str, Any] | None = None,
        match: Mapping[str, Any] | None = None,
    ) -> "FlowBuilder":
        field = _nonempty(field, "field")
        if isinstance(network, Lpm):
            lpm = network
        elif isinstance(network, str):
            lpm = Lpm.from_prefix(network)
        elif isinstance(network, (tuple, list)) and len(network) == 2:
            lpm = Lpm(network[0], network[1])
        else:
            raise FlowError("network must be 'ip/prefix', (ip, prefix), or Lpm")
        return self.add(
            switch,
            table=table,
            match=self._match(match, field, lpm),
            action=action,
            params=params,
        )

    def add_ternary(
        self,
        switch: str,
        *,
        table: str,
        field: str,
        value: Any,
        mask: Any,
        priority: int,
        action: str,
        params: Mapping[str, Any] | None = None,
        match: Mapping[str, Any] | None = None,
    ) -> "FlowBuilder":
        field = _nonempty(field, "field")
        return self.add(
            switch,
            table=table,
            match=self._match(match, field, Ternary(value, mask)),
            action=action,
            params=params,
            priority=priority,
        )

    def add_range(
        self,
        switch: str,
        *,
        table: str,
        field: str,
        low: Any,
        high: Any,
        priority: int,
        action: str,
        params: Mapping[str, Any] | None = None,
        match: Mapping[str, Any] | None = None,
    ) -> "FlowBuilder":
        field = _nonempty(field, "field")
        return self.add(
            switch,
            table=table,
            match=self._match(match, field, Range(low, high)),
            action=action,
            params=params,
            priority=priority,
        )

    def add_optional(
        self,
        switch: str,
        *,
        table: str,
        field: str,
        value: Any | None,
        action: str,
        params: Mapping[str, Any] | None = None,
        match: Mapping[str, Any] | None = None,
    ) -> "FlowBuilder":
        field = _nonempty(field, "field")
        return self.add(
            switch,
            table=table,
            match=self._match(match, field, OptionalMatch(value)),
            action=action,
            params=params,
        )

    def add_valid(
        self,
        switch: str,
        *,
        table: str,
        field: str,
        value: bool,
        action: str,
        params: Mapping[str, Any] | None = None,
        match: Mapping[str, Any] | None = None,
    ) -> "FlowBuilder":
        field = _nonempty(field, "field")
        return self.add(
            switch,
            table=table,
            match=self._match(match, field, ValidMatch(value)),
            action=action,
            params=params,
        )

    def add_default(
        self,
        switch: str,
        *,
        table: str,
        action: str,
        params: Mapping[str, Any] | None = None,
    ) -> "FlowBuilder":
        return self.add(
            switch,
            table=table,
            action=action,
            params=params,
            default_action=True,
        )

    def extend(
        self, switch: str, entries: Iterable[TableEntrySpec]
    ) -> "FlowBuilder":
        for entry in entries:
            self.add_spec(switch, entry)
        return self

    def build(self) -> FlowConfig:
        switches = set(self._entries) | set(self._members) | set(self._groups)
        return FlowConfig(
            {switch: tuple(self._entries.get(switch, ())) for switch in switches},
            {switch: tuple(self._members.get(switch, ())) for switch in switches if self._members.get(switch)},
            {switch: tuple(self._groups.get(switch, ())) for switch in switches if self._groups.get(switch)},
        )

    def to_dict(self) -> dict[str, Any]:
        return self.build().to_dict()

    def save(self, path: Path) -> None:
        self.build().save(path)
