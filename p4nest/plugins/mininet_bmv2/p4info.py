"""P4Info 查询器：按名称或 id 解析表、动作与 action profile。

Responsibilities:
    - 建立名称与 id 到 P4Info 条目的索引。
    - 从文本或二进制 P4Info 文件加载定义。
    - 把缺失条目翻译成 ``ControlPlaneError``。

Boundaries:
    - 只读 P4Info；不修改 protobuf，也不访问交换机。
    - 不编码表项；表项编解码位于 ``entries``。

Thread safety:
    - 构造后索引只读，可被多个线程并发查询。
"""

from __future__ import annotations

from pathlib import Path

from google.protobuf import text_format
from p4.config.v1 import p4info_pb2

from ...model.errors import ControlPlaneError


class P4InfoHelper:
    """P4Info 定义的只读查询器。

    Args:
        p4info: 已解析的 ``p4info_pb2.P4Info`` 消息。

    Invariants:
        - 索引在构造时一次建立，之后不再修改。
        - 名称与 id 必须在 P4Info 内唯一；冲突时后写入的条目覆盖先写入的。

    Thread safety:
        构造后只读，可被多个线程并发查询。
    """

    def __init__(self, p4info: p4info_pb2.P4Info) -> None:
        """建立名称与 id 索引。"""
        self.p4info = p4info
        self._tables_by_name = {
            table.preamble.name: table for table in p4info.tables
        }
        self._tables_by_id = {
            table.preamble.id: table for table in p4info.tables
        }
        self._actions_by_name = {
            action.preamble.name: action for action in p4info.actions
        }
        self._actions_by_id = {
            action.preamble.id: action for action in p4info.actions
        }
        self._action_profiles_by_name = {
            profile.preamble.name: profile for profile in p4info.action_profiles
        }
        self._action_profiles_by_id = {
            profile.preamble.id: profile for profile in p4info.action_profiles
        }

    @classmethod
    def from_file(cls, path: Path) -> P4InfoHelper:
        """从文本或二进制 P4Info 文件加载定义。

        Args:
            path: P4Info 文件路径；优先按 UTF-8 文本解析，
                失败后回退到二进制 protobuf。

        Returns:
            建立好索引的查询器。

        Raises:
            ControlPlaneError: 文件不可读、两种格式都无法解析，
                或 P4Info 不含表与动作。
        """
        path = Path(path)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ControlPlaneError(f"cannot read P4Info {path}: {exc}") from exc
        p4info = p4info_pb2.P4Info()
        try:
            text_format.Merge(data.decode("utf-8"), p4info)
        except (UnicodeDecodeError, text_format.ParseError):
            p4info = p4info_pb2.P4Info()
            try:
                p4info.ParseFromString(data)
            except Exception as exc:
                raise ControlPlaneError(f"cannot parse P4Info {path}: {exc}") from exc
        if not p4info.tables and not p4info.actions:
            raise ControlPlaneError(f"P4Info {path} contains no tables or actions")
        return cls(p4info)

    @property
    def tables(self) -> tuple[p4info_pb2.Table, ...]:
        """返回全部表定义。"""
        return tuple(self.p4info.tables)

    @property
    def actions(self) -> tuple[p4info_pb2.Action, ...]:
        """返回全部动作定义。"""
        return tuple(self.p4info.actions)

    @property
    def action_profiles(self) -> tuple[p4info_pb2.ActionProfile, ...]:
        """返回全部 action profile 定义。"""
        return tuple(self.p4info.action_profiles)

    def table(self, name: str) -> p4info_pb2.Table:
        """按名称查找表。

        Args:
            name: P4 表名。

        Returns:
            对应的 ``Table`` 定义。

        Raises:
            ControlPlaneError: 表名不在 P4Info 中。
        """
        try:
            return self._tables_by_name[name]
        except KeyError as exc:
            raise ControlPlaneError(f"unknown P4 table: {name}") from exc

    def table_by_id(self, table_id: int) -> p4info_pb2.Table:
        """按 id 查找表。

        Args:
            table_id: 表的 P4Info id。

        Returns:
            对应的 ``Table`` 定义。

        Raises:
            ControlPlaneError: 表 id 不在 P4Info 中。
        """
        try:
            return self._tables_by_id[table_id]
        except KeyError as exc:
            raise ControlPlaneError(f"unknown P4 table id: {table_id}") from exc

    def action(self, name: str) -> p4info_pb2.Action:
        """按名称查找动作。

        Args:
            name: P4 动作名。

        Returns:
            对应的 ``Action`` 定义。

        Raises:
            ControlPlaneError: 动作名不在 P4Info 中。
        """
        try:
            return self._actions_by_name[name]
        except KeyError as exc:
            raise ControlPlaneError(f"unknown P4 action: {name}") from exc

    def action_by_id(self, action_id: int) -> p4info_pb2.Action:
        """按 id 查找动作。

        Args:
            action_id: 动作的 P4Info id。

        Returns:
            对应的 ``Action`` 定义。

        Raises:
            ControlPlaneError: 动作 id 不在 P4Info 中。
        """
        try:
            return self._actions_by_id[action_id]
        except KeyError as exc:
            raise ControlPlaneError(f"unknown P4 action id: {action_id}") from exc

    def action_profile(self, name: str) -> p4info_pb2.ActionProfile:
        """按名称查找 action profile。

        Args:
            name: action profile 名。

        Returns:
            对应的 ``ActionProfile`` 定义。

        Raises:
            ControlPlaneError: 名称不在 P4Info 中。
        """
        try:
            return self._action_profiles_by_name[name]
        except KeyError as exc:
            raise ControlPlaneError(f"unknown action profile: {name}") from exc

    def action_profile_by_id(
        self, action_profile_id: int
    ) -> p4info_pb2.ActionProfile:
        """按 id 查找 action profile。

        Args:
            action_profile_id: action profile 的 P4Info id。

        Returns:
            对应的 ``ActionProfile`` 定义。

        Raises:
            ControlPlaneError: id 不在 P4Info 中。
        """
        try:
            return self._action_profiles_by_id[action_profile_id]
        except KeyError as exc:
            raise ControlPlaneError(
                f"unknown action profile id: {action_profile_id}"
            ) from exc

    def table_match_fields(
        self, table_name: str
    ) -> dict[str, p4info_pb2.MatchField]:
        """返回表的匹配字段，按字段名索引。

        Args:
            table_name: P4 表名。

        Returns:
            字段名到 ``MatchField`` 的映射。

        Raises:
            ControlPlaneError: 表名不在 P4Info 中。
        """
        table = self.table(table_name)
        return {field.name: field for field in table.match_fields}

    def match_field_by_id(
        self, table_id: int, field_id: int
    ) -> p4info_pb2.MatchField:
        """按表 id 与字段 id 查找匹配字段。

        Args:
            table_id: 表的 P4Info id。
            field_id: 匹配字段 id。

        Returns:
            对应的 ``MatchField``。

        Raises:
            ControlPlaneError: 表或字段 id 不存在。
        """
        table = self.table_by_id(table_id)
        for field in table.match_fields:
            if field.id == field_id:
                return field
        raise ControlPlaneError(
            f"table id {table_id} has no match field id {field_id}"
        )

    def match_field(
        self, table_name: str, field_name: str
    ) -> p4info_pb2.MatchField:
        """按表名与字段名查找匹配字段。

        Args:
            table_name: P4 表名。
            field_name: 匹配字段名。

        Returns:
            对应的 ``MatchField``。

        Raises:
            ControlPlaneError: 表或字段名不存在。
        """
        fields = self.table_match_fields(table_name)
        try:
            return fields[field_name]
        except KeyError as exc:
            raise ControlPlaneError(
                f"table {table_name} has no match field {field_name}"
            ) from exc

    def action_params(
        self, action_name: str
    ) -> dict[str, p4info_pb2.Action.Param]:
        """返回动作参数，按参数名索引。

        Args:
            action_name: P4 动作名。

        Returns:
            参数名到 ``Action.Param`` 的映射。

        Raises:
            ControlPlaneError: 动作名不在 P4Info 中。
        """
        action = self.action(action_name)
        return {param.name: param for param in action.params}

    def action_param_by_id(
        self, action_id: int, param_id: int
    ) -> p4info_pb2.Action.Param:
        """按动作 id 与参数 id 查找动作参数。

        Args:
            action_id: 动作的 P4Info id。
            param_id: 参数 id。

        Returns:
            对应的 ``Action.Param``。

        Raises:
            ControlPlaneError: 动作或参数 id 不存在。
        """
        action = self.action_by_id(action_id)
        for param in action.params:
            if param.id == param_id:
                return param
        raise ControlPlaneError(
            f"action id {action_id} has no parameter id {param_id}"
        )

    def action_param(
        self, action_name: str, param_name: str
    ) -> p4info_pb2.Action.Param:
        """按动作名与参数名查找动作参数。

        Args:
            action_name: P4 动作名。
            param_name: 参数名。

        Returns:
            对应的 ``Action.Param``。

        Raises:
            ControlPlaneError: 动作或参数名不存在。
        """
        params = self.action_params(action_name)
        try:
            return params[param_name]
        except KeyError as exc:
            raise ControlPlaneError(
                f"action {action_name} has no parameter {param_name}"
            ) from exc


__all__ = ["P4InfoHelper"]
