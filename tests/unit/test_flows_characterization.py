"""M0 characterization tests for flows.json parsing.

These tests pin the accepted record shapes, legacy aliases and validation
errors of ``FlowConfig`` before ``flows/`` is switched to the neutral table
model.
"""

from __future__ import annotations

import pytest

from p4nest.errors import FlowError
from p4nest.flows.config import FlowConfig


def test_empty_object_has_no_entries():
    config = FlowConfig.from_dict({})

    assert config.for_switch("s1") == ()


def test_legacy_action_aliases_are_normalized():
    config = FlowConfig.from_dict(
        {
            "s1": [
                {
                    "table": "t",
                    "match": {"x": 1},
                    "action_name": "forward",
                    "action_params": {"port": 2},
                }
            ]
        }
    )

    entry = config.for_switch("s1")[0]
    assert entry.action == "forward"
    assert entry.params == {"port": 2}


def test_unknown_entry_field_is_rejected():
    with pytest.raises(FlowError, match="has unknown fields"):
        FlowConfig.from_dict(
            {"s1": [{"table": "t", "action": "a", "bogus": True}]}
        )


def test_entry_requires_exactly_one_action_source():
    with pytest.raises(FlowError, match="exactly one of action, member_id, group_id"):
        FlowConfig.from_dict({"s1": [{"table": "t", "match": {"x": 1}}]})


def test_member_record_is_parsed():
    config = FlowConfig.from_dict(
        {
            "s1": [
                {
                    "type": "member",
                    "action_profile": "ap",
                    "member_id": 3,
                    "action": "forward",
                    "params": {"port": 1},
                }
            ]
        }
    )

    member = config.members_for_switch("s1")[0]
    assert (member.action_profile, member.member_id) == ("ap", 3)


def test_group_referencing_unknown_member_is_rejected():
    with pytest.raises(FlowError, match="references unknown member"):
        FlowConfig.from_dict(
            {
                "s1": [
                    {
                        "type": "group",
                        "action_profile": "ap",
                        "group_id": 1,
                        "members": [9],
                    }
                ]
            }
        )


def test_duplicate_json_key_is_rejected(tmp_path):
    path = tmp_path / "flows.json"
    path.write_text('{"s1": [], "s1": []}', encoding="utf-8")

    with pytest.raises(FlowError, match="duplicate JSON key: s1"):
        FlowConfig.from_file(path)


def test_save_then_load_preserves_records(tmp_path):
    config = FlowConfig.from_dict(
        {
            "s1": [
                {
                    "table": "t",
                    "match": {"x": 1},
                    "action": "a",
                    "params": {"p": 1},
                    "priority": 5,
                }
            ]
        }
    )
    path = tmp_path / "flows.json"

    config.save(path)
    loaded = FlowConfig.from_file(path)

    assert loaded.to_dict() == config.to_dict()


def test_save_rejects_directory_path(tmp_path):
    config = FlowConfig.from_dict({})

    with pytest.raises(FlowError, match="flows path is a directory"):
        config.save(tmp_path)
