"""``flows.json`` 的解析、校验与序列化。

Responsibilities:
    - 把 ``flows.json`` 解析成 ``FlowConfig``，并归一化旧字段别名。
    - 校验 member/group 引用与表项约束。
    - 以原子替换的方式写回文件。

Boundaries:
    - 不应用表项、不连接交换机；应用属于 ``flows.apply``。
    - 不依赖 protobuf、具体控制器或 Mininet。

Thread safety:
    - ``FlowConfig`` 不可变；``save`` 依赖临时文件与 ``os.replace``。
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..model.errors import FlowError
from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    TableEntrySpec,
)
from .match import serialize_match_value
from .records import (
    group_from_dict,
    group_to_dict,
    member_from_dict,
    member_to_dict,
)

logger = logging.getLogger("p4nest.flows.config")

_ENTRY_FIELDS = {
    "type",
    "table",
    "match",
    "action",
    "action_name",
    "params",
    "action_params",
    "default_action",
    "priority",
    "member_id",
    "group_id",
}


def _object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """把 JSON 键值对转成字典，重复键直接报错。"""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise FlowError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _load_json(path: Path) -> Any:
    """读取并解析 JSON 文件，把 I/O 与语法错误翻译成 ``FlowError``。"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise FlowError(f"cannot read flows file {path}: {exc}") from exc
    try:
        return json.loads(text, object_pairs_hook=_object_pairs)
    except json.JSONDecodeError as exc:
        raise FlowError(f"invalid flows JSON in {path}: {exc}") from exc


def _as_mapping(value: Any, context: str) -> dict[str, Any]:
    """把可选映射复制成字典；``None`` 视为空映射。"""
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise FlowError(f"{context} must be a mapping")
    return dict(value)


def _parse_entry(raw: Any, switch: str, index: int) -> TableEntrySpec:
    """解析并校验一条表项记录，归一化旧字段别名。"""
    context = f"switch {switch} entry {index}"
    if not isinstance(raw, Mapping):
        raise FlowError(f"{context} must be an object")
    unknown = set(raw).difference(_ENTRY_FIELDS)
    if unknown:
        raise FlowError(f"{context} has unknown fields {sorted(unknown)}")

    table = raw.get("table")
    if not isinstance(table, str) or not table:
        raise FlowError(f"{context}: 'table' must be a non-empty string")

    if "action" in raw and "action_name" in raw:
        logger.warning("%s: both action and action_name; using action", context)
    action = raw.get("action", raw.get("action_name"))
    if action is not None and (not isinstance(action, str) or not action):
        raise FlowError(f"{context}: 'action' must be a non-empty string")

    if "params" in raw and "action_params" in raw:
        logger.warning("%s: both params and action_params; using params", context)
    params = _as_mapping(
        raw.get("params", raw.get("action_params")),
        f"{context}.params",
    )

    match = _as_mapping(raw.get("match"), f"{context}.match")
    default_action = raw.get("default_action", False)
    if not isinstance(default_action, bool):
        raise FlowError(f"{context}: 'default_action' must be bool")
    if default_action and match:
        raise FlowError(f"{context}: default action must not have match fields")

    priority = raw.get("priority")
    if priority is not None and (
        isinstance(priority, bool) or not isinstance(priority, int)
    ):
        raise FlowError(f"{context}: 'priority' must be an integer")

    member_id = raw.get("member_id")
    group_id = raw.get("group_id")
    for label, value in (("member_id", member_id), ("group_id", group_id)):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise FlowError(f"{context}: '{label}' must be a non-negative integer")
    selected = [action is not None, member_id is not None, group_id is not None]
    if sum(selected) != 1:
        raise FlowError(
            f"{context}: exactly one of action, member_id, group_id is required"
        )
    if default_action and action is None:
        raise FlowError(f"{context}: default action requires action")

    return TableEntrySpec(
        table=table,
        match=match,
        action=action,
        params=params,
        priority=priority,
        default_action=default_action,
        action_profile_member_id=member_id,
        action_profile_group_id=group_id,
    )


@dataclass(frozen=True)
class FlowConfig:
    """一个 ``flows.json`` 文件的不可变视图。

    Attributes:
        entries: 交换机名到表项的映射。
        members: 交换机名到 action profile member 的映射。
        groups: 交换机名到 action profile group 的映射。

    Invariants:
        - 所有容器在构造时冻结为只读映射。
        - 构造完成后立即校验 member/group 引用。
    """

    entries: Mapping[str, tuple[TableEntrySpec, ...]]
    members: Mapping[str, tuple[ActionProfileMemberSpec, ...]] = field(default_factory=dict)
    groups: Mapping[str, tuple[ActionProfileGroupSpec, ...]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """冻结容器并校验记录类型与引用关系。

        Raises:
            FlowError: 交换机名为空、记录类型错误或引用不存在。
        """
        entry_groups: dict[str, tuple[TableEntrySpec, ...]] = {}
        for switch, entries in self.entries.items():
            if not isinstance(switch, str) or not switch:
                raise FlowError("switch names in flows must be non-empty strings")
            if not all(isinstance(entry, TableEntrySpec) for entry in entries):
                raise FlowError(f"switch {switch}: entries must be TableEntrySpec objects")
            entry_groups[switch] = tuple(entries)
        member_groups: dict[str, tuple[ActionProfileMemberSpec, ...]] = {}
        for switch, members in self.members.items():
            if not isinstance(switch, str) or not switch:
                raise FlowError("switch names in flows must be non-empty strings")
            if not all(isinstance(member, ActionProfileMemberSpec) for member in members):
                raise FlowError(
                    f"switch {switch}: members must be ActionProfileMemberSpec objects"
                )
            member_groups[switch] = tuple(members)
        group_groups: dict[str, tuple[ActionProfileGroupSpec, ...]] = {}
        for switch, groups in self.groups.items():
            if not isinstance(switch, str) or not switch:
                raise FlowError("switch names in flows must be non-empty strings")
            if not all(isinstance(group, ActionProfileGroupSpec) for group in groups):
                raise FlowError(
                    f"switch {switch}: groups must be ActionProfileGroupSpec objects"
                )
            group_groups[switch] = tuple(groups)
        object.__setattr__(self, "entries", MappingProxyType(entry_groups))
        object.__setattr__(self, "members", MappingProxyType(member_groups))
        object.__setattr__(self, "groups", MappingProxyType(group_groups))
        self.validate()

    @classmethod
    def from_file(cls, path: Path) -> FlowConfig:
        """从 ``flows.json`` 文件加载配置。

        Args:
            path: 文件路径。

        Returns:
            解析并校验后的配置。

        Raises:
            FlowError: 文件不可读、JSON 非法或记录不合法。
        """
        path = Path(path)
        data = _load_json(path)
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: Any) -> FlowConfig:
        """从已解析的 JSON 对象构建配置。

        Args:
            data: 交换机名到记录列表的映射。

        Returns:
            解析并校验后的配置。

        Raises:
            FlowError: 顶层不是对象、记录列表非法或记录字段不合法。
        """
        if not isinstance(data, Mapping):
            raise FlowError("flows.json must contain a JSON object")
        entries_by_switch: dict[str, tuple[TableEntrySpec, ...]] = {}
        members_by_switch: dict[str, tuple[ActionProfileMemberSpec, ...]] = {}
        groups_by_switch: dict[str, tuple[ActionProfileGroupSpec, ...]] = {}
        for switch, raw_records in data.items():
            if not isinstance(switch, str) or not switch:
                raise FlowError("switch names in flows must be non-empty strings")
            if not isinstance(raw_records, list):
                raise FlowError(f"switch {switch}: entries must be a list")
            entries: list[TableEntrySpec] = []
            members: list[ActionProfileMemberSpec] = []
            groups: list[ActionProfileGroupSpec] = []
            for index, raw in enumerate(raw_records):
                if not isinstance(raw, Mapping):
                    raise FlowError(f"switch {switch} entry {index} must be an object")
                record_type = raw.get("type", "table")
                try:
                    if record_type == "table":
                        entries.append(_parse_entry(raw, switch, index))
                    elif record_type == "member":
                        members.append(member_from_dict(raw))
                    elif record_type == "group":
                        groups.append(group_from_dict(raw))
                    else:
                        raise FlowError(f"unknown record type: {record_type!r}")
                except FlowError:
                    raise
                except Exception as exc:
                    raise FlowError(
                        f"switch {switch} entry {index}: {exc}"
                    ) from exc
            entries_by_switch[switch] = tuple(entries)
            if members:
                members_by_switch[switch] = tuple(members)
            if groups:
                groups_by_switch[switch] = tuple(groups)
        return cls(entries_by_switch, members_by_switch, groups_by_switch)

    def for_switch(self, name: str) -> tuple[TableEntrySpec, ...]:
        """返回某台交换机的表项；未知交换机返回空元组。"""
        return self.entries.get(name, ())

    def members_for_switch(self, name: str) -> tuple[ActionProfileMemberSpec, ...]:
        """返回某台交换机的 action profile member；未知交换机返回空元组。"""
        return self.members.get(name, ())

    def groups_for_switch(self, name: str) -> tuple[ActionProfileGroupSpec, ...]:
        """返回某台交换机的 action profile group；未知交换机返回空元组。"""
        return self.groups.get(name, ())

    def validate(self) -> None:
        """校验 member/group 的唯一性与表项引用。

        Raises:
            FlowError: member/group ID 重复，或表项引用了不存在的记录。
        """
        switches = set(self.entries) | set(self.members) | set(self.groups)
        for switch in switches:
            members = self.members_for_switch(switch)
            member_keys = {(member.action_profile, member.member_id) for member in members}
            if len(member_keys) != len(members):
                raise FlowError(f"switch {switch}: duplicate action profile member id")
            groups = self.groups_for_switch(switch)
            group_keys = {(group.action_profile, group.group_id) for group in groups}
            if len(group_keys) != len(groups):
                raise FlowError(f"switch {switch}: duplicate action profile group id")
            for group in groups:
                for member in group.members:
                    if (group.action_profile, member.member_id) not in member_keys:
                        raise FlowError(
                            f"switch {switch}: group {group.group_id} references "
                            f"unknown member {member.member_id} in {group.action_profile}"
                        )
            for entry in self.for_switch(switch):
                member_id = entry.action_profile_member_id
                if member_id is not None and not any(
                    member.member_id == member_id for member in members
                ):
                    raise FlowError(
                        f"switch {switch}: table {entry.table} references "
                        f"unknown member {member_id}"
                    )
                group_id = entry.action_profile_group_id
                if group_id is not None and not any(
                    group.group_id == group_id for group in groups
                ):
                    raise FlowError(
                        f"switch {switch}: table {entry.table} references "
                        f"unknown group {group_id}"
                    )

    def to_dict(self) -> dict[str, Any]:
        """把配置转成 ``flows.json`` 的 JSON 对象。

        Returns:
            交换机名到记录列表的字典；记录顺序与构造时一致。
        """
        result: dict[str, Any] = {}
        switches = set(self.entries) | set(self.members) | set(self.groups)
        for switch in switches:
            records: list[dict[str, Any]] = []
            for entry in self.for_switch(switch):
                record: dict[str, Any] = {"table": entry.table}
                if entry.match:
                    record["match"] = {
                        key: serialize_match_value(value)
                        for key, value in entry.match.items()
                    }
                if entry.action is not None:
                    record["action"] = entry.action
                    record["params"] = dict(entry.params)
                if entry.action_profile_member_id is not None:
                    record["member_id"] = entry.action_profile_member_id
                if entry.action_profile_group_id is not None:
                    record["group_id"] = entry.action_profile_group_id
                if entry.priority is not None:
                    record["priority"] = entry.priority
                if entry.default_action:
                    record["default_action"] = True
                records.append(record)
            records.extend(member_to_dict(member) for member in self.members_for_switch(switch))
            records.extend(group_to_dict(group) for group in self.groups_for_switch(switch))
            result[switch] = records
        return result

    def save(self, path: Path) -> None:
        """把配置原子写回 ``flows.json``。

        先写同目录临时文件，再用 ``os.replace`` 覆盖目标，避免半成品。

        Args:
            path: 目标文件路径。

        Raises:
            FlowError: 路径是目录、目录不可创建或写入失败。
        """
        path = Path(path)
        if path.exists() and path.is_dir():
            raise FlowError(f"flows path is a directory: {path}")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise FlowError(f"cannot create flows directory {path.parent}: {exc}") from exc

        text = json.dumps(
            self.to_dict(),
            indent=2,
            sort_keys=False,
            ensure_ascii=False,
        )
        if not text.endswith("\n"):
            text += "\n"

        try:
            fd, name = tempfile.mkstemp(
                prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
            )
        except OSError as exc:
            raise FlowError(f"cannot create temporary flows file for {path}: {exc}") from exc
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            try:
                os.chmod(temporary, 0o644)
            except OSError:
                pass
            os.replace(temporary, path)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise FlowError(f"cannot write flows file {path}: {exc}") from exc
