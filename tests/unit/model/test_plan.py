"""M2 characterization tests for the plan value objects."""

from __future__ import annotations

import pytest

from p4nest.model.plan import ProgramPlan, SwitchPlan, TopologyPlan
from p4nest.model.topology import HostSpec, SwitchSpec, Topology


def make_topology(tmp_path) -> Topology:
    return Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches={"s1": SwitchSpec(name="s1")},
        links=(),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )


def make_switch_plan(
    tmp_path, program_plan=None, *, name: str = "s1", group: str | None = None
) -> SwitchPlan:
    return SwitchPlan(
        name=name,
        switch_type="bmv2",
        device_id=0,
        grpc_port=50051,
        thrift_port=9090,
        bmv2_exe="simple_switch_grpc",
        program_plan=program_plan,
        group=group,
        log_file=tmp_path / name / "p4.log",
        pcap_dump=tmp_path / "pcaps",
    )


def make_program_plan(tmp_path) -> ProgramPlan:
    return ProgramPlan(
        name="main",
        source=tmp_path / "main.p4",
        json_path=tmp_path / "build" / "main.json",
        p4info_path=tmp_path / "build" / "main.p4info.txtpb",
    )


def test_switch_plan_exposes_program_paths(tmp_path):
    program = make_program_plan(tmp_path)

    plan = make_switch_plan(tmp_path, program_plan=program)

    assert plan.program == program.json_path
    assert plan.p4info == program.p4info_path
    assert plan.p4_source == program.source


def test_switch_plan_without_program_returns_none(tmp_path):
    plan = make_switch_plan(tmp_path)

    assert plan.program is None
    assert plan.p4info is None
    assert plan.p4_source is None


def test_topology_plan_freezes_switches_and_programs(tmp_path):
    switch = make_switch_plan(tmp_path)

    plan = TopologyPlan(
        topology=make_topology(tmp_path),
        switches={"s1": switch},
        programs=(),
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
    )

    assert plan.programs == ()
    with pytest.raises(TypeError):
        plan.switches["s2"] = switch


def test_topology_plan_resolves_directories_against_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    plan = TopologyPlan(
        topology=make_topology(tmp_path),
        switches={},
        programs=[],
        workdir=tmp_path,
        log_dir="logs",
        pcap_dir="pcaps",
        build_dir="build",
    )

    assert plan.workdir == tmp_path.resolve()
    assert plan.log_dir == (tmp_path / "logs").resolve()
    assert plan.pcap_dir == (tmp_path / "pcaps").resolve()
    assert plan.build_dir == (tmp_path / "build").resolve()


def test_topology_plan_summary_lists_programs_and_switches(tmp_path):
    program = make_program_plan(tmp_path)
    plan = TopologyPlan(
        topology=make_topology(tmp_path),
        switches={"s1": make_switch_plan(tmp_path, program_plan=program)},
        programs=(program,),
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
    )

    summary = plan.summary()

    assert "programs: 1" in summary
    assert "main: source=" in summary
    assert "s1 device_id=0 grpc=50051 thrift=9090 program=main" in summary


def test_switches_for_returns_switches_using_the_program(tmp_path):
    program = make_program_plan(tmp_path)
    other = ProgramPlan(
        name="other",
        source=None,
        json_path=tmp_path / "build" / "other.json",
        p4info_path=tmp_path / "build" / "other.p4info.txtpb",
    )
    plan = TopologyPlan(
        topology=make_topology(tmp_path),
        switches={
            "s1": make_switch_plan(tmp_path, program, name="s1"),
            "s2": make_switch_plan(tmp_path, program, name="s2"),
            "s3": make_switch_plan(tmp_path, other, name="s3"),
        },
        programs=(program, other),
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
    )

    assert plan.switches_for(program) == ("s1", "s2")


def test_groups_for_dedupes_in_switch_order(tmp_path):
    program = make_program_plan(tmp_path)
    plan = TopologyPlan(
        topology=make_topology(tmp_path),
        switches={
            "s1": make_switch_plan(tmp_path, program, name="s1", group="edge"),
            "s2": make_switch_plan(tmp_path, program, name="s2", group="edge"),
            "s3": make_switch_plan(tmp_path, program, name="s3", group="core"),
        },
        programs=(program,),
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
    )

    assert plan.groups_for(program) == ("edge", "core")
