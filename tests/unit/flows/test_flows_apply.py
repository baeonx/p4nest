"""``apply_flows`` 的行为：顺序、更新类型与错误翻译。"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from p4nest.flows.apply import apply_flows
from p4nest.flows.config import FlowConfig
from p4nest.model.errors import ControlPlaneError, FlowError
from p4nest.model.table import (
    ActionProfileGroupSpec,
    ActionProfileMemberSpec,
    TableUpdate,
)


@dataclass
class FakeChannel:
    """记录写入顺序的最小控制通道。"""

    name: str
    events: list[tuple[str, str, object]] = field(default_factory=list)
    failure: str | None = None

    def _maybe_fail(self) -> None:
        if self.failure is not None:
            raise ControlPlaneError(self.failure)

    def write_member(self, member: ActionProfileMemberSpec) -> None:
        self._maybe_fail()
        self.events.append(("member", self.name, member))

    def write_group(self, group: ActionProfileGroupSpec) -> None:
        self._maybe_fail()
        self.events.append(("group", self.name, group))

    def write_batch(self, updates: list[TableUpdate]) -> None:
        self._maybe_fail()
        self.events.append(("batch", self.name, list(updates)))


def test_apply_writes_members_then_groups_then_entries() -> None:
    channel = FakeChannel("s1")
    config = FlowConfig.from_dict(
        {
            "s1": [
                {
                    "table": "t",
                    "match": {"x": 1},
                    "action": "forward",
                },
                {
                    "type": "member",
                    "action_profile": "ap",
                    "member_id": 1,
                    "action": "forward",
                },
                {
                    "type": "group",
                    "action_profile": "ap",
                    "group_id": 1,
                    "members": [1],
                },
            ]
        }
    )

    apply_flows({"s1": channel}, config)

    assert [event[0] for event in channel.events] == ["member", "group", "batch"]


def test_apply_maps_default_action_to_modify() -> None:
    channel = FakeChannel("s1")
    config = FlowConfig.from_dict(
        {
            "s1": [
                {"table": "t", "match": {"x": 1}, "action": "forward"},
                {"table": "t", "action": "drop", "default_action": True},
            ]
        }
    )

    apply_flows({"s1": channel}, config)

    updates = channel.events[-1][2]
    assert [update.kind for update in updates] == ["insert", "modify"]


def test_apply_rejects_unknown_switch_before_writing() -> None:
    channel = FakeChannel("s1")
    config = FlowConfig.from_dict(
        {"s2": [{"table": "t", "match": {"x": 1}, "action": "forward"}]}
    )

    with pytest.raises(FlowError, match="unknown switches"):
        apply_flows({"s1": channel}, config)

    assert channel.events == []


def test_apply_prefixes_channel_errors_with_switch() -> None:
    channel = FakeChannel("s1", failure="boom")
    config = FlowConfig.from_dict(
        {"s1": [{"table": "t", "match": {"x": 1}, "action": "forward"}]}
    )

    with pytest.raises(ControlPlaneError, match="switch s1: boom"):
        apply_flows({"s1": channel}, config)


def test_apply_skips_empty_switch() -> None:
    channel = FakeChannel("s1")

    apply_flows({"s1": channel}, FlowConfig({}))

    assert channel.events == []
