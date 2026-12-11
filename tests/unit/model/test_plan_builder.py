"""计划构建：switch_type 由调用方补全，计划本身保持具体类型。"""

from __future__ import annotations

from pathlib import Path

import pytest

from p4nest.model.errors import PlanError
from p4nest.model.plan import PlanBuilder
from p4nest.model.topology import HostSpec, SwitchSpec, Topology


def make_topology(tmp_path: Path, *, switch_type: str | None = None) -> Topology:
    (tmp_path / "main.p4").write_text("// p4\n", encoding="utf-8")
    return Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches={
            "s1": SwitchSpec(
                name="s1",
                switch_type=switch_type,
                p4_source="main.p4",
            )
        },
        links=(),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )


def build_plan(tmp_path: Path, *, default_switch_type: str | None):
    return PlanBuilder(
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
        default_switch_type=default_switch_type,
    ).build(make_topology(tmp_path))


def test_plan_fills_missing_switch_type_from_default(tmp_path):
    plan = build_plan(tmp_path, default_switch_type="fake")

    assert plan.switches["s1"].switch_type == "fake"


def test_plan_keeps_explicit_switch_type(tmp_path):
    plan = PlanBuilder(
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
        default_switch_type="fake",
    ).build(make_topology(tmp_path, switch_type="tofino"))

    assert plan.switches["s1"].switch_type == "tofino"


def test_plan_requires_switch_type_without_default(tmp_path):
    with pytest.raises(PlanError, match="switch_type"):
        build_plan(tmp_path, default_switch_type=None)


def test_plan_assigns_device_ids_from_base_in_topology_order(tmp_path):
    (tmp_path / "main.p4").write_text("// p4\n", encoding="utf-8")
    switches = {
        name: SwitchSpec(name=name, p4_source="main.p4")
        for name in ("s1", "s2", "s3")
    }
    topology = Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches=switches,
        links=(),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )
    plan = PlanBuilder(
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
        default_switch_type="fake",
        device_id_base=7,
    ).build(topology)

    assert [plan.switches[name].device_id for name in ("s1", "s2", "s3")] == [
        7,
        8,
        9,
    ]
