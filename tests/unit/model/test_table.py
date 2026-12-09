"""M2 characterization tests for the table value objects."""

from __future__ import annotations

import pytest

from p4nest.model.errors import ControlPlaneError
from p4nest.model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    ActionProfileUpdate,
    GroupMember,
    TableEntrySpec,
    TableUpdate,
)


def test_table_update_insert_records_kind_and_entry():
    entry = TableEntrySpec(table="ipv4_lpm")

    update = TableUpdate.insert(entry)

    assert update.kind == "insert"
    assert update.entry is entry


def test_table_update_rejects_unknown_kind():
    with pytest.raises(ControlPlaneError, match="unsupported table update kind"):
        TableUpdate("upsert", TableEntrySpec(table="ipv4_lpm"))


def test_table_update_rejects_non_entry():
    with pytest.raises(ControlPlaneError, match="must be a TableEntrySpec"):
        TableUpdate("insert", object())


def test_member_spec_copies_params():
    params = {"port": 1}

    spec = ActionProfileMemberSpec(
        action_profile="ecmp",
        member_id=1,
        action="forward",
        params=params,
    )

    params["port"] = 2
    assert spec.params == {"port": 1}


def test_member_spec_rejects_empty_action_profile():
    with pytest.raises(ControlPlaneError, match="action_profile must be"):
        ActionProfileMemberSpec(
            action_profile="",
            member_id=1,
            action="forward",
        )


def test_group_member_rejects_non_positive_weight():
    with pytest.raises(ControlPlaneError, match="weight must be a positive integer"):
        GroupMember(member_id=1, weight=0)


def test_group_spec_freezes_members():
    members = [GroupMember(member_id=1)]

    spec = ActionProfileGroupSpec(
        action_profile="ecmp",
        group_id=1,
        members=members,
    )

    members.append(GroupMember(member_id=2))
    assert spec.members == (GroupMember(member_id=1),)


def test_action_profile_update_requires_exactly_one_target():
    with pytest.raises(ControlPlaneError, match="requires exactly one member"):
        ActionProfileUpdate("member_insert")
