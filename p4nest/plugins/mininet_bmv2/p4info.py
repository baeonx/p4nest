from __future__ import annotations

from pathlib import Path

from google.protobuf import text_format
from p4.config.v1 import p4info_pb2

from ...model.errors import ControlPlaneError


class P4InfoHelper:
    def __init__(self, p4info: p4info_pb2.P4Info) -> None:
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
        return tuple(self.p4info.tables)

    @property
    def actions(self) -> tuple[p4info_pb2.Action, ...]:
        return tuple(self.p4info.actions)

    @property
    def action_profiles(self) -> tuple[p4info_pb2.ActionProfile, ...]:
        return tuple(self.p4info.action_profiles)

    def table(self, name: str) -> p4info_pb2.Table:
        try:
            return self._tables_by_name[name]
        except KeyError as exc:
            raise ControlPlaneError(f"unknown P4 table: {name}") from exc

    def table_by_id(self, table_id: int) -> p4info_pb2.Table:
        try:
            return self._tables_by_id[table_id]
        except KeyError as exc:
            raise ControlPlaneError(f"unknown P4 table id: {table_id}") from exc

    def action(self, name: str) -> p4info_pb2.Action:
        try:
            return self._actions_by_name[name]
        except KeyError as exc:
            raise ControlPlaneError(f"unknown P4 action: {name}") from exc

    def action_by_id(self, action_id: int) -> p4info_pb2.Action:
        try:
            return self._actions_by_id[action_id]
        except KeyError as exc:
            raise ControlPlaneError(f"unknown P4 action id: {action_id}") from exc

    def action_profile(self, name: str) -> p4info_pb2.ActionProfile:
        try:
            return self._action_profiles_by_name[name]
        except KeyError as exc:
            raise ControlPlaneError(f"unknown action profile: {name}") from exc

    def action_profile_by_id(self, action_profile_id: int) -> p4info_pb2.ActionProfile:
        try:
            return self._action_profiles_by_id[action_profile_id]
        except KeyError as exc:
            raise ControlPlaneError(
                f"unknown action profile id: {action_profile_id}"
            ) from exc

    def table_match_fields(
        self, table_name: str
    ) -> dict[str, p4info_pb2.MatchField]:
        table = self.table(table_name)
        return {field.name: field for field in table.match_fields}

    def match_field_by_id(
        self, table_id: int, field_id: int
    ) -> p4info_pb2.MatchField:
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
        action = self.action(action_name)
        return {param.name: param for param in action.params}

    def action_param_by_id(
        self, action_id: int, param_id: int
    ) -> p4info_pb2.Action.Param:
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
        params = self.action_params(action_name)
        try:
            return params[param_name]
        except KeyError as exc:
            raise ControlPlaneError(
                f"action {action_name} has no parameter {param_name}"
            ) from exc
