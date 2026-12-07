"""``ProgramManifest`` 从计划投影的 characterization 测试。"""

from __future__ import annotations

from p4nest.manifest import ProgramManifest
from p4nest.model.plan import ProgramPlan, SwitchPlan, TopologyPlan
from p4nest.model.topology import HostSpec, SwitchSpec, Topology


def make_switch(tmp_path, program, name: str) -> SwitchPlan:
    return SwitchPlan(
        name=name,
        switch_type="bmv2",
        device_id=0,
        grpc_port=50051,
        thrift_port=9090,
        bmv2_exe="simple_switch_grpc",
        program_plan=program,
        group="edge",
        log_file=tmp_path / name / "p4.log",
        pcap_dump=tmp_path / "pcaps",
    )


def make_plan(tmp_path) -> TopologyPlan:
    topology = Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches={"s1": SwitchSpec(name="s1"), "s2": SwitchSpec(name="s2")},
        links=(),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )
    program = ProgramPlan(
        name="main",
        source=tmp_path / "main.p4",
        json_path=tmp_path / "build" / "main.json",
        p4info_path=tmp_path / "build" / "main.p4info.txtpb",
    )
    return TopologyPlan(
        topology=topology,
        switches={
            "s1": make_switch(tmp_path, program, "s1"),
            "s2": make_switch(tmp_path, program, "s2"),
        },
        programs=(program,),
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
    )


def test_from_plan_maps_each_program_to_switches_and_groups(tmp_path):
    plan = make_plan(tmp_path)

    manifest = ProgramManifest.from_plan(plan)

    record = manifest.programs[0]
    assert record.name == "main"
    assert record.switches == ("s1", "s2")
    assert record.groups == ("edge",)
