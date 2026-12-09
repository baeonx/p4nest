"""mininet-bmv2 builder：端口分配与显式端口优先级。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from p4nest.model.errors import NetworkError
from p4nest.model.plan import ProgramPlan, SwitchPlan, TopologyPlan
from p4nest.model.topology import HostSpec, SwitchSpec, Topology
from p4nest.plugins.mininet_bmv2.builder import (
    MininetNetwork,
    _PlanTopo,
    _resolve_switch_ports,
)


def make_topology(tmp_path: Path, *switches: SwitchSpec) -> Topology:
    (tmp_path / "main.p4").write_text("// p4\n", encoding="utf-8")
    return Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches={switch.name: switch for switch in switches},
        links=(),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )


def make_plan(topology: Topology):
    return SimpleNamespace(topology=topology)


def test_ports_start_from_default_bases_and_skip_explicit_ports(tmp_path):
    topology = make_topology(
        tmp_path,
        SwitchSpec(name="s1", p4_source="main.p4"),
        SwitchSpec(name="s2", p4_source="main.p4", grpc_port=60001),
    )
    plan = make_plan(topology)

    ports = _resolve_switch_ports(plan, {})

    assert ports == {"s1": (50051, 9090), "s2": (60001, 9091)}


def test_ports_use_plugin_option_bases(tmp_path):
    topology = make_topology(
        tmp_path,
        SwitchSpec(name="s1", p4_source="main.p4"),
        SwitchSpec(name="s2", p4_source="main.p4", grpc_port=60001),
    )
    plan = make_plan(topology)

    ports = _resolve_switch_ports(plan, {"grpc_base": 40000, "thrift_base": 40001})

    assert ports == {"s1": (40000, 40001), "s2": (60001, 40002)}


def test_plan_topo_applies_option_bases_and_switch_overrides(tmp_path):
    topology = make_topology(
        tmp_path,
        SwitchSpec(name="s1", p4_source="main.p4"),
        SwitchSpec(
            name="s2",
            p4_source="main.p4",
            bmv2_exe="/opt/custom_switch_grpc",
        ),
    )
    switches = {
        name: SimpleNamespace(
            program=None,
            device_id=index,
            log_file=tmp_path / "logs" / name / "p4.log",
            pcap_dump=tmp_path / "pcaps",
            cpu_port=None,
            priority_queues=None,
        )
        for index, name in enumerate(topology.switches)
    }
    plan = SimpleNamespace(
        topology=topology,
        log_dir=tmp_path / "logs",
        switches=switches,
    )

    topo = _PlanTopo(
        plan,
        {
            "grpc_base": 40000,
            "thrift_base": 40001,
            "bmv2_exe": "/opt/default_switch_grpc",
        },
    )

    nodes = dict(topo.g.nodes(data=True))
    assert nodes["s1"]["sw_path"] == "/opt/default_switch_grpc"
    assert nodes["s1"]["grpc_port"] == 40000
    assert nodes["s1"]["thrift_port"] == 40001
    assert nodes["s2"]["sw_path"] == "/opt/custom_switch_grpc"
    assert nodes["s2"]["grpc_port"] == 40002
    assert nodes["s2"]["thrift_port"] == 40003


def test_plan_topo_without_options_uses_plugin_defaults(tmp_path):
    topology = make_topology(tmp_path, SwitchSpec(name="s1", p4_source="main.p4"))
    switches = {
        "s1": SimpleNamespace(
            program=None,
            device_id=0,
            log_file=tmp_path / "logs" / "s1" / "p4.log",
            pcap_dump=tmp_path / "pcaps",
            cpu_port=None,
            priority_queues=None,
        )
    }
    plan = SimpleNamespace(
        topology=topology,
        log_dir=tmp_path / "logs",
        switches=switches,
    )

    topo = _PlanTopo(plan)

    node = dict(topo.g.nodes(data=True))["s1"]
    assert node["sw_path"] == "simple_switch_grpc"
    assert node["grpc_port"] == 50051
    assert node["thrift_port"] == 9090


def test_duplicate_explicit_ports_are_rejected(tmp_path):
    topology = make_topology(
        tmp_path,
        SwitchSpec(name="s1", p4_source="main.p4", grpc_port=60001),
        SwitchSpec(name="s2", p4_source="main.p4", thrift_port=60001),
    )
    plan = make_plan(topology)

    with pytest.raises(NetworkError, match="duplicate explicit port"):
        _resolve_switch_ports(plan, {})


class _FakeNet:
    """记录 Mininet 启停调用的最小替身。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def start(self) -> None:
        self.calls.append("start")

    def stop(self) -> None:
        self.calls.append("stop")


class _FakeSwitchRuntime:
    """提供 ``run.json`` 所需的交换机运行字段。"""

    grpc_port = 50051
    thrift_port = 9090
    device_id = 0
    process_pid = 111

    def stop(self) -> None:
        pass


def make_runtime_plan(tmp_path: Path) -> TopologyPlan:
    """构造含一台交换机的完整运行计划。"""
    topology = make_topology(tmp_path, SwitchSpec(name="s1", p4_source="main.p4"))
    program = ProgramPlan(
        name="main",
        source=tmp_path / "main.p4",
        json_path=tmp_path / "build" / "main.json",
        p4info_path=tmp_path / "build" / "main.p4info.txtpb",
    )
    switch = SwitchPlan(
        name="s1",
        switch_type="bmv2",
        device_id=0,
        program_plan=program,
        group=None,
        log_file=tmp_path / "logs" / "s1" / "p4.log",
        pcap_dump=tmp_path / "pcaps",
    )
    return TopologyPlan(
        topology=topology,
        switches={"s1": switch},
        programs=(program,),
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
    )


def make_network(monkeypatch, plan, *, write_run_json: bool = True) -> MininetNetwork:
    """构造跳过真实 Mininet 副作用的 ``MininetNetwork``。"""
    network = MininetNetwork(
        plan,
        _FakeNet(),
        {"s1": _FakeSwitchRuntime()},
        {},
        write_run_json=write_run_json,
    )
    monkeypatch.setattr(network, "_preflight", lambda: None)
    monkeypatch.setattr(network, "_claim_active", lambda: None)
    monkeypatch.setattr(network, "_release_active", lambda: None)
    monkeypatch.setattr(network, "_configure_logging", lambda: None)
    monkeypatch.setattr(network, "_teardown_logging", lambda: None)
    return network


def test_network_without_run_json_writer_leaves_file_absent(monkeypatch, tmp_path):
    plan = make_runtime_plan(tmp_path)
    network = make_network(monkeypatch, plan, write_run_json=False)

    network.start()
    network.stop()

    assert not (plan.log_dir / "run.json").exists()


def test_network_run_json_writer_records_started_and_stopped(monkeypatch, tmp_path):
    plan = make_runtime_plan(tmp_path)
    network = make_network(monkeypatch, plan)
    path = plan.log_dir / "run.json"

    network.start()
    assert json.loads(path.read_text(encoding="utf-8"))["status"] == "started"

    network.stop()
    assert json.loads(path.read_text(encoding="utf-8"))["status"] == "stopped"
