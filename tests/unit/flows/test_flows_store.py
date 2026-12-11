"""``FlowStore`` 的增量合并与落盘行为。"""

from __future__ import annotations

import pytest

from p4nest.flows.config import FlowConfig
from p4nest.flows.store import FlowStore
from p4nest.model.errors import FlowError
from p4nest.model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    ActionProfileUpdate,
    GroupMember,
    TableEntrySpec,
    TableUpdate,
)


def entry(table: str = "t", *, value: int = 1) -> TableEntrySpec:
    return TableEntrySpec(table=table, match={"x": value}, action="forward")


def test_load_missing_path_returns_empty_config(tmp_path) -> None:
    store = FlowStore(tmp_path / "missing.json")

    assert store.load().entries == {}


def test_preview_table_inserts_new_entry(tmp_path) -> None:
    store = FlowStore(tmp_path / "flows.json")

    result = store.preview_table("s1", [TableUpdate.insert(entry())])

    assert result.for_switch("s1") == (entry(),)


def test_preview_table_replaces_entry_with_same_match(tmp_path) -> None:
    store = FlowStore(tmp_path / "flows.json")
    store.update("s1", [TableUpdate.insert(entry())])
    replacement = TableEntrySpec(table="t", match={"x": 1}, action="drop")

    result = store.preview_table("s1", [TableUpdate.insert(replacement)])

    assert result.for_switch("s1") == (replacement,)


def test_preview_table_delete_removes_matching_entry(tmp_path) -> None:
    store = FlowStore(tmp_path / "flows.json")
    store.update("s1", [TableUpdate.insert(entry())])

    result = store.preview_table("s1", [TableUpdate.delete(entry())])

    assert result.for_switch("s1") == ()


def test_update_without_save_does_not_touch_disk(tmp_path) -> None:
    path = tmp_path / "flows.json"
    store = FlowStore(path)

    store.update("s1", [TableUpdate.insert(entry())], save=False)

    assert not path.exists()


def test_update_with_save_persists_entry(tmp_path) -> None:
    path = tmp_path / "flows.json"
    store = FlowStore(path)

    store.update("s1", [TableUpdate.insert(entry())])

    assert FlowConfig.from_file(path).for_switch("s1") == (entry(),)


def test_preview_member_inserts_and_deletes(tmp_path) -> None:
    store = FlowStore(tmp_path / "flows.json")
    member = ActionProfileMemberSpec(
        action_profile="ap", member_id=1, action="forward"
    )

    inserted = store.update_member(
        "s1", ActionProfileUpdate.member_insert(member)
    )
    deleted = store.preview_member("s1", ActionProfileUpdate.member_delete(member))

    assert inserted.members_for_switch("s1") == (member,)
    assert deleted.members_for_switch("s1") == ()


def test_preview_group_inserts_and_deletes(tmp_path) -> None:
    store = FlowStore(tmp_path / "flows.json")
    member = ActionProfileMemberSpec(
        action_profile="ap", member_id=1, action="forward"
    )
    group = ActionProfileGroupSpec(
        action_profile="ap", group_id=1, members=(GroupMember(member_id=1),)
    )
    store.update_member("s1", ActionProfileUpdate.member_insert(member))

    inserted = store.update_group("s1", ActionProfileUpdate.group_insert(group))
    deleted = store.preview_group("s1", ActionProfileUpdate.group_delete(group))

    assert inserted.groups_for_switch("s1") == (group,)
    assert deleted.groups_for_switch("s1") == ()


def test_preview_rejects_wrong_update_kind(tmp_path) -> None:
    store = FlowStore(tmp_path / "flows.json")

    with pytest.raises(FlowError, match="member update expected"):
        store.preview_member(
            "s1",
            ActionProfileUpdate.group_insert(
                ActionProfileGroupSpec(action_profile="ap", group_id=1)
            ),
        )
