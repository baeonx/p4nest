from pathlib import Path
from types import SimpleNamespace

import pytest

from p4nest.contracts.plugin import PluginManifest
from p4nest.flows.config import FlowConfig
from p4nest.kernel.capabilities import (
    RequirementSet,
    ensure_capabilities,
    ensure_switch_types,
    infer_requirements,
    negotiate,
)
from p4nest.kernel.errors import CapabilityError, UnsupportedSwitchTypeError
from p4nest.model.topology import Endpoint, HostSpec, LinkSpec, SwitchSpec, Topology


def topology(*, switches=None, hosts=None, links=()):
    return Topology(
        name="t",
        hosts=hosts
        or {"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches=switches or {"s1": SwitchSpec(name="s1")},
        links=tuple(links),
        source=Path("/tmp/topology.json"),
        workdir=Path("/tmp"),
    )


def manifest(*capabilities):
    return PluginManifest(
        name="fake",
        version="0.1.0",
        contract_version="1.0",
        switch_types=("fake",),
        capabilities=frozenset(capabilities),
    )


def test_lifecycle_always_requires_dataplane():
    requirements = infer_requirements(topology())

    assert requirements.capabilities == frozenset({"dataplane"})
    assert "experiment" in " ".join(requirements.reasons["dataplane"])


def test_p4_source_requires_compiler_and_controlplane():
    requirements = infer_requirements(
        topology(switches={"s1": SwitchSpec(name="s1", p4_source="main.p4")})
    )

    assert requirements.capabilities >= {"compiler", "controlplane"}


def test_precompiled_program_requires_controlplane_only():
    requirements = infer_requirements(
        topology(switches={"s1": SwitchSpec(name="s1", program="main.json")})
    )

    assert "controlplane" in requirements
    assert "compiler" not in requirements


def test_flows_require_table_write_and_controlplane():
    flows = FlowConfig.from_dict(
        {"s1": [{"table": "t", "match": {"x": 1}, "action": "a", "params": {}}]}
    )

    requirements = infer_requirements(topology(), flows)

    assert requirements.capabilities >= {"controlplane", "table_write"}


def test_action_profiles_are_required_by_member_records():
    flows = FlowConfig.from_dict(
        {
            "s1": [
                {
                    "type": "member",
                    "action_profile": "ap",
                    "member_id": 1,
                    "action": "a",
                    "params": {},
                }
            ]
        }
    )

    requirements = infer_requirements(topology(), flows)

    assert "action_profile" in requirements


def test_cpu_port_requires_packet_out():
    requirements = infer_requirements(
        topology(switches={"s1": SwitchSpec(name="s1", cpu_port=255)})
    )

    assert "packet_out" in requirements


def test_host_commands_require_host_exec():
    requirements = infer_requirements(
        topology(hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24", commands=("ip link",))})
    )

    assert "host_exec" in requirements


@pytest.mark.parametrize("latency", ["2ms", "1s"])
def test_non_zero_latency_requires_qos(latency):
    link = LinkSpec(
        a=Endpoint(kind="host", name="h1"),
        b=Endpoint(kind="switch", name="s1", port=1),
        latency=latency,
    )

    assert "qos" in infer_requirements(topology(links=(link,)))


def test_bandwidth_requires_qos():
    link = LinkSpec(
        a=Endpoint(kind="host", name="h1"),
        b=Endpoint(kind="switch", name="s1", port=1),
        bandwidth=10.0,
    )

    assert "qos" in infer_requirements(topology(links=(link,)))


def test_ensure_switch_types_accepts_supported_types():
    plan = SimpleNamespace(
        switches={"s1": SimpleNamespace(switch_type="fake")}
    )

    ensure_switch_types(plan, manifest("dataplane"))


def test_ensure_switch_types_rejects_unsupported_types():
    plan = SimpleNamespace(
        switches={"s1": SimpleNamespace(switch_type="bmv2")}
    )

    with pytest.raises(UnsupportedSwitchTypeError, match="bmv2"):
        ensure_switch_types(plan, manifest("dataplane"))


def test_mixed_switch_types_require_multi_switch_type():
    requirements = infer_requirements(
        topology(
            switches={
                "s1": SwitchSpec(name="s1", switch_type="bmv2"),
                "s2": SwitchSpec(name="s2", switch_type="tofino"),
            }
        )
    )

    assert "multi_switch_type" in requirements


def test_probe_requires_probe_and_pcap():
    requirements = infer_requirements(topology(), probe=True)

    assert requirements.capabilities >= {"probe", "pcap"}


def test_interactive_cli_is_an_explicit_requirement():
    requirements = infer_requirements(topology(), interactive_cli=True)

    assert "interactive_cli" in requirements


def test_negotiate_reports_each_missing_capability_with_reasons():
    requirements = infer_requirements(
        topology(switches={"s1": SwitchSpec(name="s1", p4_source="main.p4")})
    )

    diagnostics = negotiate(requirements, manifest("dataplane"))

    assert {item.code for item in diagnostics} == {"missing-capability"}
    assert {item.level for item in diagnostics} == {"error"}
    messages = " ".join(item.message for item in diagnostics)
    assert "compiler" in messages
    assert "main.p4" in messages


def test_ensure_capabilities_raises_with_missing_tuple():
    requirements = infer_requirements(topology(), probe=True)

    with pytest.raises(CapabilityError) as raised:
        ensure_capabilities(requirements, manifest("dataplane"))

    assert raised.value.missing == ("pcap", "probe")


def test_capability_error_is_raised_only_when_something_is_missing():
    requirements = infer_requirements(topology())

    ensure_capabilities(requirements, manifest("dataplane"))


def test_requirement_set_rejects_unknown_capabilities():
    with pytest.raises(ValueError, match="unknown capability"):
        RequirementSet({"teleport": ("nowhere",)})
