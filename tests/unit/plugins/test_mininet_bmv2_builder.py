"""mininet-bmv2 builder：端口分配与显式端口优先级。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from p4nest.errors import NetworkError
from p4nest.plugins.mininet_bmv2.builder import _PlanTopo, _resolve_switch_ports
from p4nest.topology import HostSpec, SwitchSpec, Topology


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


def test_plan_topo_without_options_uses_plan_ports(tmp_path):
    topology = make_topology(tmp_path, SwitchSpec(name="s1", p4_source="main.p4"))
    switches = {
        "s1": SimpleNamespace(
            program=None,
            device_id=0,
            grpc_port=51000,
            thrift_port=9100,
            bmv2_exe="/opt/legacy_switch_grpc",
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
    assert node["sw_path"] == "/opt/legacy_switch_grpc"
    assert node["grpc_port"] == 51000
    assert node["thrift_port"] == 9100


def test_duplicate_explicit_ports_are_rejected(tmp_path):
    topology = make_topology(
        tmp_path,
        SwitchSpec(name="s1", p4_source="main.p4", grpc_port=60001),
        SwitchSpec(name="s2", p4_source="main.p4", thrift_port=60001),
    )
    plan = make_plan(topology)

    with pytest.raises(NetworkError, match="duplicate explicit port"):
        _resolve_switch_ports(plan, {})
