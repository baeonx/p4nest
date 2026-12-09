"""mininet-bmv2 ``entries`` 的 P4Runtime 编解码表征测试。"""

from __future__ import annotations

import pytest
from google.protobuf import text_format
from p4.config.v1 import p4info_pb2

from p4nest.model.errors import ControlPlaneError
from p4nest.model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    GroupMember,
    TableEntrySpec,
)
from p4nest.plugins.mininet_bmv2 import entries
from p4nest.plugins.mininet_bmv2.p4info import P4InfoHelper

P4INFO_TEXT = """
tables {
  preamble { id: 1 name: "ipv4_lpm" }
  match_fields { id: 1 name: "ipv4_dst" bitwidth: 32 match_type: LPM }
  action_refs { id: 10 }
}
tables {
  preamble { id: 2 name: "exact" }
  match_fields { id: 1 name: "dst" bitwidth: 8 match_type: EXACT }
  action_refs { id: 10 }
}
tables {
  preamble { id: 3 name: "acl" }
  match_fields { id: 1 name: "src" bitwidth: 8 match_type: TERNARY }
  match_fields { id: 2 name: "dst" bitwidth: 8 match_type: RANGE }
  match_fields { id: 3 name: "opt" bitwidth: 8 match_type: OPTIONAL }
  match_fields { id: 4 name: "valid" bitwidth: 1 other_match_type: "VALID" }
  action_refs { id: 10 }
}
action_profiles {
  preamble { id: 20 name: "ecmp" }
  table_ids: 4
  size: 64
}
tables {
  preamble { id: 4 name: "ecmp_table" }
  match_fields { id: 1 name: "dst" bitwidth: 8 match_type: EXACT }
  action_refs { id: 10 }
  implementation_id: 20
}
actions {
  preamble { id: 10 name: "forward" }
  params { id: 1 name: "port" bitwidth: 9 }
}
"""


def p4info() -> P4InfoHelper:
    info = p4info_pb2.P4Info()
    text_format.Merge(P4INFO_TEXT, info)
    return P4InfoHelper(info)


def test_encode_int_supports_negative_and_rejects_overflow():
    assert entries.encode_int(-1, 8) == b"\xff"
    assert entries.encode_int(255, 8) == b"\xff"

    with pytest.raises(ControlPlaneError, match="does not fit"):
        entries.encode_int(256, 8)


def test_encode_value_supports_bytes_int_ip_mac_and_ipv6():
    assert entries.encode_value(b"\x01", 8) == b"\x01"
    assert entries.encode_value(7, 8) == b"\x07"
    assert entries.encode_value("10.0.0.1", 32) == b"\n\x00\x00\x01"
    assert entries.encode_value("aa:bb:cc:dd:ee:ff", 48) == bytes.fromhex(
        "aabbccddeeff"
    )
    assert entries.encode_value("::1", 128) == bytes(15) + b"\x01"


def test_encode_value_rejects_unsupported_type():
    with pytest.raises(ControlPlaneError, match="cannot encode value of type"):
        entries.encode_value(1.5, 8)


def test_decode_value_rejects_oversized_data():
    with pytest.raises(ControlPlaneError, match="decoded value uses"):
        entries.decode_value(b"\x00\x01", 8)


def test_parse_lpm_accepts_cidr_and_tuple_and_validates_prefix():
    assert entries.parse_lpm("10.0.0.0/24", 32) == (b"\n\x00\x00\x00", 24)
    assert entries.parse_lpm((1, 8), 8) == (b"\x01", 8)

    with pytest.raises(ControlPlaneError, match="outside"):
        entries.parse_lpm((1, 9), 8)


def test_parse_ternary_range_optional_and_valid():
    assert entries.parse_ternary((1, 2), 8) == (b"\x01", b"\x02")
    assert entries.parse_range((3, 5), 8) == (b"\x03", b"\x05")
    assert entries.parse_optional(None, 8) == b""
    assert entries.parse_optional(7, 8) == b"\x07"
    assert entries.parse_valid(True) == b"\x01"
    assert entries.parse_valid(False) == b"\x00"

    with pytest.raises(ControlPlaneError, match="must be bool"):
        entries.parse_valid(1)


def test_build_action_encodes_params_and_rejects_mismatches():
    action = entries.build_action(
        p4info().action("forward"), {"port": 3}
    )

    assert action.action_id == 10
    assert action.params[0].param_id == 1
    assert action.params[0].value == b"\x00\x03"

    with pytest.raises(ControlPlaneError, match="unknown parameters"):
        entries.build_action(p4info().action("forward"), {"missing": 1})
    with pytest.raises(ControlPlaneError, match="missing parameters"):
        entries.build_action(p4info().action("forward"), {})


def test_build_table_entry_with_exact_match_round_trips():
    entry = entries.build_table_entry(
        TableEntrySpec(
            table="exact",
            match={"dst": 7},
            action="forward",
            params={"port": 2},
        ),
        p4info(),
    )
    view = entries.view_from_table_entry(entry, p4info())

    assert entry.table_id == 2
    assert entry.match[0].exact.value == b"\x07"
    assert view.table == "exact"
    assert view.match == {"dst": 7}
    assert view.action == "forward"
    assert view.params == {"port": 2}


def test_build_table_entry_with_lpm_match_round_trips():
    entry = entries.build_table_entry(
        TableEntrySpec(
            table="ipv4_lpm",
            match={"ipv4_dst": "10.0.0.0/24"},
            action="forward",
            params={"port": 1},
        ),
        p4info(),
    )
    view = entries.view_from_table_entry(entry, p4info())

    assert entry.match[0].lpm.prefix_len == 24
    assert view.match == {"ipv4_dst": (167772160, 24)}


def test_build_table_entry_ternary_and_range_require_positive_priority():
    spec = TableEntrySpec(
        table="acl",
        match={"src": (1, 2), "dst": (3, 5), "valid": True},
        action="forward",
        params={"port": 1},
    )

    with pytest.raises(ControlPlaneError, match="positive priority is required"):
        entries.build_table_entry(spec, p4info())

    with pytest.raises(ControlPlaneError, match="positive priority is required"):
        entries.build_table_entry(
            TableEntrySpec(
                table="acl",
                match={"src": (1, 2), "dst": (3, 5), "valid": True},
                action="forward",
                params={"port": 1},
                priority=0,
            ),
            p4info(),
        )

    entry = entries.build_table_entry(
        TableEntrySpec(
            table="acl",
            match={"src": (1, 2), "dst": (3, 5), "valid": True},
            action="forward",
            params={"port": 1},
            priority=10,
        ),
        p4info(),
    )
    assert entry.priority == 10


def test_build_table_entry_default_action_rejects_match_and_profile():
    with pytest.raises(ControlPlaneError, match="default action must not have match"):
        entries.build_table_entry(
            TableEntrySpec(table="exact", default_action=True, match={"dst": 1}),
            p4info(),
        )

    with pytest.raises(ControlPlaneError, match="default action must use a direct action"):
        entries.build_table_entry(
            TableEntrySpec(
                table="ecmp_table",
                default_action=True,
                action_profile_member_id=1,
            ),
            p4info(),
        )

    entry = entries.build_table_entry(
        TableEntrySpec(
            table="exact",
            default_action=True,
            action="forward",
            params={"port": 1},
        ),
        p4info(),
    )
    assert entry.is_default_action is True


def test_build_table_entry_rejects_unknown_and_missing_match_fields():
    with pytest.raises(ControlPlaneError, match="unknown match fields"):
        entries.build_table_entry(
            TableEntrySpec(
                table="exact",
                match={"missing": 1},
                action="forward",
                params={"port": 1},
            ),
            p4info(),
        )

    with pytest.raises(ControlPlaneError, match="missing match field dst"):
        entries.build_table_entry(
            TableEntrySpec(table="exact", action="forward", params={"port": 1}),
            p4info(),
        )


def test_build_table_entry_requires_exactly_one_action_source():
    shared = TableEntrySpec(
        table="exact",
        match={"dst": 1},
        action="forward",
        params={"port": 1},
        action_profile_member_id=1,
    )
    with pytest.raises(ControlPlaneError, match="exactly one of action"):
        entries.build_table_entry(shared, p4info())

    with pytest.raises(ControlPlaneError, match="exactly one of action"):
        entries.build_table_entry(
            TableEntrySpec(table="exact", match={"dst": 1}),
            p4info(),
        )


def test_build_table_entry_with_action_profile_member_and_group():
    helper = p4info()
    member_entry = entries.build_table_entry(
        TableEntrySpec(
            table="ecmp_table",
            match={"dst": 1},
            action_profile_member_id=2,
        ),
        helper,
    )
    group_entry = entries.build_table_entry(
        TableEntrySpec(
            table="ecmp_table",
            match={"dst": 1},
            action_profile_group_id=3,
        ),
        helper,
    )

    assert member_entry.action.action_profile_member_id == 2
    assert group_entry.action.action_profile_group_id == 3

    with pytest.raises(ControlPlaneError, match="requires action profile member/group"):
        entries.build_table_entry(
            TableEntrySpec(
                table="ecmp_table",
                match={"dst": 1},
                action="forward",
                params={"port": 1},
            ),
            helper,
        )
    with pytest.raises(ControlPlaneError, match="does not use an action profile"):
        entries.build_table_entry(
            TableEntrySpec(
                table="exact",
                match={"dst": 1},
                action_profile_member_id=1,
            ),
            helper,
        )


def test_build_and_view_action_profile_member_round_trip():
    member = ActionProfileMemberSpec(
        action_profile="ecmp",
        member_id=1,
        action="forward",
        params={"port": 3},
    )
    message = entries.build_action_profile_member(member, p4info())

    assert message.action_profile_id == 20
    assert message.member_id == 1
    assert entries.view_from_action_profile_member(message, p4info()) == (
        entries.ActionProfileMemberView(
            action_profile="ecmp",
            member_id=1,
            action="forward",
            params={"port": 3},
        )
    )


def test_build_and_view_action_profile_group_round_trip():
    group = ActionProfileGroupSpec(
        action_profile="ecmp",
        group_id=2,
        members=(GroupMember(member_id=1, weight=5),),
        max_size=16,
    )
    message = entries.build_action_profile_group(group, p4info())

    assert message.action_profile_id == 20
    assert message.group_id == 2
    assert message.max_size == 16
    assert entries.view_from_action_profile_group(message, p4info()) == (
        entries.ActionProfileGroupView(
            action_profile="ecmp",
            group_id=2,
            members=(GroupMember(member_id=1, weight=5),),
            max_size=16,
        )
    )
