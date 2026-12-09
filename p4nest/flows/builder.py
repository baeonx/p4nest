"""链式构造 ``flows.json`` 的构建器。

Responsibilities:
    - 用方法链拼装表项、member 与 group。
    - 在加入时校验字段并归一化匹配值。

Boundaries:
    - 不读写文件；持久化属于 ``FlowConfig``/``FlowStore``。
    - 不连接交换机，也不依赖 protobuf。

Thread safety:
    - 构建器可变，只应在单线程内使用。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from ..model.errors import FlowError
from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    GroupMember,
    TableEntrySpec,
)
from .config import FlowConfig
from .match import Lpm, OptionalMatch, Range, Ternary, ValidMatch, serialize_match_value


def _nonempty(value: Any, field: str) -> str:
    """确认字段是非空字符串。"""
    if not isinstance(value, str) or not value:
        raise FlowError(f"{field} must be a non-empty string")
    return value


def _mapping(value: Any, field: str) -> dict[str, Any]:
    """把可选映射复制成字典；``None`` 视为空映射。"""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise FlowError(f"{field} must be a mapping")
    return dict(value)


def _priority(value: Any, *, required: bool) -> int | None:
    """校验优先级；``required`` 为真时不允许缺省。"""
    if value is None:
        if required:
            raise FlowError("priority is required")
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise FlowError("priority must be a positive integer")
    return value


class FlowBuilder:
    """用链式调用构造 ``FlowConfig``。

    Invariants:
        - 每次 ``add*`` 都会立即校验字段，非法输入不会进入内部列表。
        - ``build()`` 返回新的不可变配置，构建器仍可继续追加。
    """

    def __init__(self) -> None:
        """创建一个空的构建器。"""
        self._entries: dict[str, list[TableEntrySpec]] = {}
        self._members: dict[str, list[ActionProfileMemberSpec]] = {}
        self._groups: dict[str, list[ActionProfileGroupSpec]] = {}

    def _append(self, switch: str, entry: TableEntrySpec) -> FlowBuilder:
        """把表项追加到交换机并返回自身。"""
        self._entries.setdefault(switch, []).append(entry)
        return self

    def _match(
        self,
        match: Mapping[str, Any] | None,
        field: str,
        value: Any,
    ) -> dict[str, Any]:
        """复制匹配映射并加入一个字段，重复字段报错。"""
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
    ) -> FlowBuilder:
        """加入一条表项。

        Args:
            switch: 交换机名。
            table: 表名。
            match: 匹配字段映射。
            action: 动作名；与 ``member_id``/``group_id`` 三选一。
            params: 动作参数。
            priority: 三元匹配优先级。
            default_action: 是否为默认表项。
            member_id: 指向的 action profile member。
            group_id: 指向的 action profile group。

        Returns:
            构建器自身，便于链式调用。

        Raises:
            FlowError: 字段为空、动作来源不是恰好一个，或默认动作带匹配。
        """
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
    ) -> FlowBuilder:
        """加入一个 action profile member。

        Args:
            switch: 交换机名。
            action_profile: action profile 名。
            member_id: member ID。
            action: 动作名。
            params: 动作参数。

        Returns:
            构建器自身。

        Raises:
            FlowError: 交换机名为空或 member 字段不合法。
        """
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
    ) -> FlowBuilder:
        """加入一个 action profile group。

        Args:
            switch: 交换机名。
            action_profile: action profile 名。
            group_id: group ID。
            members: 成员 ID 序列。
            weights: 可选的权重序列；缺省全部为 1。
            max_size: 可选的最大成员数。

        Returns:
            构建器自身。

        Raises:
            FlowError: 交换机名为空、权重数量不匹配或 group 字段不合法。
        """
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

    def add_spec(self, switch: str, entry: TableEntrySpec) -> FlowBuilder:
        """加入一个已构造的 ``TableEntrySpec``，并归一化其字段。

        Args:
            switch: 交换机名。
            entry: 待加入的表项。

        Returns:
            构建器自身。

        Raises:
            FlowError: 表项类型或字段不合法。
        """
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
    ) -> FlowBuilder:
        """加入一条精确匹配表项。

        Args:
            switch: 交换机名。
            table: 表名。
            match: 非空的精确匹配映射。
            action: 动作名。
            params: 动作参数。

        Returns:
            构建器自身。

        Raises:
            FlowError: 匹配为空或表项字段不合法。
        """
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
    ) -> FlowBuilder:
        """加入一条 LPM 表项。

        Args:
            switch: 交换机名。
            table: 表名。
            field: 匹配字段名。
            network: ``ip/prefix`` 字符串、``(ip, prefix)`` 元组或 ``Lpm``。
            action: 动作名。
            params: 动作参数。
            match: 其他匹配字段。

        Returns:
            构建器自身。

        Raises:
            FlowError: 字段为空、网络格式非法或字段重复。
        """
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
    ) -> FlowBuilder:
        """加入一条三元匹配表项。

        Args:
            switch: 交换机名。
            table: 表名。
            field: 匹配字段名。
            value: 匹配值。
            mask: 掩码。
            priority: 优先级，必须为正整数。
            action: 动作名。
            params: 动作参数。
            match: 其他匹配字段。

        Returns:
            构建器自身。

        Raises:
            FlowError: 字段为空、优先级非法或字段重复。
        """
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
    ) -> FlowBuilder:
        """加入一条范围匹配表项。

        Args:
            switch: 交换机名。
            table: 表名。
            field: 匹配字段名。
            low: 下界。
            high: 上界。
            priority: 优先级，必须为正整数。
            action: 动作名。
            params: 动作参数。
            match: 其他匹配字段。

        Returns:
            构建器自身。

        Raises:
            FlowError: 字段为空、边界非法或字段重复。
        """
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
    ) -> FlowBuilder:
        """加入一条 optional 匹配表项。

        Args:
            switch: 交换机名。
            table: 表名。
            field: 匹配字段名。
            value: 匹配值；``None`` 表示通配。
            action: 动作名。
            params: 动作参数。
            match: 其他匹配字段。

        Returns:
            构建器自身。

        Raises:
            FlowError: 字段为空或字段重复。
        """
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
    ) -> FlowBuilder:
        """加入一条 valid 匹配表项。

        Args:
            switch: 交换机名。
            table: 表名。
            field: 匹配字段名。
            value: 期望的有效性。
            action: 动作名。
            params: 动作参数。
            match: 其他匹配字段。

        Returns:
            构建器自身。

        Raises:
            FlowError: 字段为空、值不是 bool 或字段重复。
        """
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
    ) -> FlowBuilder:
        """加入一条默认动作表项。

        Args:
            switch: 交换机名。
            table: 表名。
            action: 动作名。
            params: 动作参数。

        Returns:
            构建器自身。

        Raises:
            FlowError: 表项字段不合法。
        """
        return self.add(
            switch,
            table=table,
            action=action,
            params=params,
            default_action=True,
        )

    def extend(
        self, switch: str, entries: Iterable[TableEntrySpec]
    ) -> FlowBuilder:
        """批量加入已构造的表项。

        Args:
            switch: 交换机名。
            entries: 待加入的表项序列。

        Returns:
            构建器自身。

        Raises:
            FlowError: 任一条表项不合法。
        """
        for entry in entries:
            self.add_spec(switch, entry)
        return self

    def build(self) -> FlowConfig:
        """构建不可变配置。

        Returns:
            当前已加入记录的快照；校验失败时抛 ``FlowError``。
        """
        switches = set(self._entries) | set(self._members) | set(self._groups)
        return FlowConfig(
            {switch: tuple(self._entries.get(switch, ())) for switch in switches},
            {switch: tuple(self._members.get(switch, ())) for switch in switches if self._members.get(switch)},
            {switch: tuple(self._groups.get(switch, ())) for switch in switches if self._groups.get(switch)},
        )

    def to_dict(self) -> dict[str, Any]:
        """返回 ``flows.json`` 形式的字典。"""
        return self.build().to_dict()

    def save(self, path: Path) -> None:
        """构建并原子写入 ``flows.json``。

        Args:
            path: 目标文件路径。

        Raises:
            FlowError: 构建或写入失败。
        """
        self.build().save(path)


__all__ = ["FlowBuilder"]
