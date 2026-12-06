from __future__ import annotations

from typing import Any, Sequence

from ..p4rt.action_profile import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
)
from ..p4rt.entry import TableEntrySpec, TableEntryView, TableUpdate


class SwitchSession:
    def __init__(self, name: str, controller: Any) -> None:
        if not name:
            raise ValueError("switch name must not be empty")
        self.name = name
        self.controller = controller

    def insert(self, entry: TableEntrySpec) -> None:
        self.controller.write_batch([TableUpdate.insert(entry)])

    def modify(self, entry: TableEntrySpec) -> None:
        self.controller.write_batch([TableUpdate.modify(entry)])

    def delete(self, entry: TableEntrySpec) -> None:
        self.controller.delete(entry)

    def set_default(
        self,
        table: str,
        action: str,
        params: dict[str, Any] | None = None,
    ) -> None:
        self.controller.write_default(table, action, params)

    def apply(self, updates: Sequence[TableUpdate]) -> None:
        self.controller.write_batch(list(updates))

    def read(self, table: str | None = None) -> list[TableEntryView]:
        return self.controller.read(table)

    def insert_member(self, member: ActionProfileMemberSpec) -> None:
        from p4.v1 import p4runtime_pb2

        self.controller.write_action_profile_member(
            member, p4runtime_pb2.Update.INSERT
        )

    def modify_member(self, member: ActionProfileMemberSpec) -> None:
        from p4.v1 import p4runtime_pb2

        self.controller.write_action_profile_member(
            member, p4runtime_pb2.Update.MODIFY
        )

    def delete_member(self, member: ActionProfileMemberSpec) -> None:
        from p4.v1 import p4runtime_pb2

        self.controller.write_action_profile_member(
            member, p4runtime_pb2.Update.DELETE
        )

    def read_members(
        self, action_profile: str | None = None
    ) -> list[ActionProfileMemberView]:
        return self.controller.read_action_profile_members(action_profile)

    def insert_group(self, group: ActionProfileGroupSpec) -> None:
        from p4.v1 import p4runtime_pb2

        self.controller.write_action_profile_group(
            group, p4runtime_pb2.Update.INSERT
        )

    def modify_group(self, group: ActionProfileGroupSpec) -> None:
        from p4.v1 import p4runtime_pb2

        self.controller.write_action_profile_group(
            group, p4runtime_pb2.Update.MODIFY
        )

    def delete_group(self, group: ActionProfileGroupSpec) -> None:
        from p4.v1 import p4runtime_pb2

        self.controller.write_action_profile_group(
            group, p4runtime_pb2.Update.DELETE
        )

    def read_groups(
        self, action_profile: str | None = None
    ) -> list[ActionProfileGroupView]:
        return self.controller.read_action_profile_groups(action_profile)

    def packet_out(
        self,
        payload: bytes,
        metadata: dict[int, bytes] | None = None,
    ) -> None:
        self.controller.send_packet(payload, metadata=metadata)
