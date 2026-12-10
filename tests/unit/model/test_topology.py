import json

import pytest

from p4nest.model.errors import PathResolutionError, TopologyError
from p4nest.model.topology import Endpoint, HostSpec, LinkSpec, SwitchSpec, Topology


def write_topology(tmp_path, payload, name="topology.json"):
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def minimal_payload():
    return {
        "name": "t",
        "hosts": {"h1": {"ip": "10.0.0.1/24"}},
        "switches": {"s1": {}},
        "links": [["h1", "s1-p1"]],
    }


def make_topology(tmp_path, *, hosts=None, switches=None, links=()):
    return Topology(
        name="t",
        hosts=hosts or {"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches=switches or {"s1": SwitchSpec(name="s1")},
        links=tuple(links),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )



def test_from_file_parses_minimal_topology(tmp_path):
    path = write_topology(tmp_path, minimal_payload())

    topology = Topology.from_file(path, workdir=tmp_path)

    assert topology.name == "t"
    assert set(topology.hosts) == {"h1"}
    assert set(topology.switches) == {"s1"}
    assert len(topology.links) == 1
    assert topology.source == path.resolve()
    assert topology.workdir == tmp_path.resolve()


def test_from_file_rejects_missing_file(tmp_path):
    with pytest.raises(PathResolutionError, match="does not exist"):
        Topology.from_file(tmp_path / "missing.json")


def test_from_file_rejects_invalid_json(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{", encoding="utf-8")

    with pytest.raises(TopologyError, match="invalid JSON"):
        Topology.from_file(path)


def test_validate_rejects_host_to_host_link(tmp_path):
    payload = minimal_payload()
    payload["hosts"]["h2"] = {"ip": "10.0.0.2/24"}
    payload["links"] = [["h1", "h2"]]
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="host-to-host"):
        Topology.from_file(path)


def test_validate_rejects_duplicate_switch_port(tmp_path):
    payload = minimal_payload()
    payload["hosts"]["h2"] = {"ip": "10.0.0.2/24"}
    payload["links"] = [["h1", "s1-p1"], ["h2", "s1-p1"]]
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="port 1"):
        Topology.from_file(path)


def test_validate_rejects_unknown_switch(tmp_path):
    payload = minimal_payload()
    payload["links"] = [["h1", "s9-p1"]]
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="unknown switch"):
        Topology.from_file(path)


def test_from_file_parses_all_switch_fields(tmp_path):
    payload = minimal_payload()
    payload["switches"]["s1"] = {
        "switch_type": "bmv2",
        "p4_source": "main.p4",
        "program": "main.json",
        "p4": "alias.json",
        "p4info": "main.p4info.txtpb",
        "bmv2_exe": "/opt/simple_switch_grpc",
        "cpu_port": 255,
        "priority_queues": 8,
        "grpc_port": 50051,
        "thrift_port": 9090,
        "device_id": 3,
        "cli_input": "commands.txt",
    }
    path = write_topology(tmp_path, payload)

    spec = Topology.from_file(path).switches["s1"]

    assert spec == SwitchSpec(
        name="s1",
        switch_type="bmv2",
        p4_source="main.p4",
        program="main.json",
        p4="alias.json",
        p4info="main.p4info.txtpb",
        bmv2_exe="/opt/simple_switch_grpc",
        cpu_port=255,
        priority_queues="8",
        grpc_port=50051,
        thrift_port=9090,
        device_id=3,
        cli_input="commands.txt",
    )


def test_validate_accepts_plugin_specific_switch_type(tmp_path):
    payload = minimal_payload()
    payload["switches"]["s1"] = {"switch_type": "tofino"}
    path = write_topology(tmp_path, payload)

    topology = Topology.from_file(path)

    assert topology.switches["s1"].switch_type == "tofino"


def test_from_file_keeps_missing_switch_type_unresolved(tmp_path):
    topology = Topology.from_file(write_topology(tmp_path, minimal_payload()))

    assert topology.switches["s1"].switch_type is None


def test_validate_rejects_empty_switch_type(tmp_path):
    payload = minimal_payload()
    payload["switches"]["s1"] = {"switch_type": "   "}
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="switch_type"):
        Topology.from_file(path)


def test_validate_rejects_invalid_host_ip(tmp_path):
    payload = minimal_payload()
    payload["hosts"]["h1"]["ip"] = "not-an-ip"
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="invalid ip"):
        Topology.from_file(path)


def test_validate_rejects_invalid_mac(tmp_path):
    payload = minimal_payload()
    payload["hosts"]["h1"]["mac"] = "zz:zz:zz:zz:zz:zz"
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="invalid mac"):
        Topology.from_file(path)


def test_endpoint_parse_switch_port():
    endpoint = Endpoint.parse("s1-p3")

    assert endpoint.kind == "switch"
    assert endpoint.name == "s1"
    assert endpoint.port == 3


def test_endpoint_parse_host():
    endpoint = Endpoint.parse("h1")

    assert endpoint.kind == "host"
    assert endpoint.name == "h1"
    assert endpoint.port is None


def test_link_normalizes_latency_and_bandwidth():
    link = LinkSpec.from_raw(["s1-p1", "s2-p1", 5, 10], 0)

    assert link.latency == "5ms"
    assert link.bandwidth == pytest.approx(10.0)


def test_validate_rejects_empty_topology(tmp_path):
    path = write_topology(tmp_path, {"name": "empty"})

    with pytest.raises(TopologyError) as exc:
        Topology.from_file(path)

    message = str(exc.value)
    assert "no hosts" in message
    assert "no switches" in message


def test_validate_rejects_name_overlap(tmp_path):
    payload = minimal_payload()
    payload["switches"]["h1"] = {}
    payload["links"] = [["h1", "h1-p1"]]
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="both hosts and switches"):
        Topology.from_file(path)


def test_validate_rejects_unknown_host(tmp_path):
    payload = minimal_payload()
    payload["links"] = [["h9", "s1-p1"]]
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="unknown host"):
        Topology.from_file(path)


def test_validate_rejects_out_of_range_grpc_port(tmp_path):
    payload = minimal_payload()
    payload["switches"]["s1"] = {"grpc_port": 70000}
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="grpc_port out of range"):
        Topology.from_file(path)


def test_validate_rejects_negative_device_id(tmp_path):
    payload = minimal_payload()
    payload["switches"]["s1"] = {"device_id": -1}
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="device_id must be >= 0"):
        Topology.from_file(path)


def test_validate_rejects_empty_bmv2_exe(tmp_path):
    payload = minimal_payload()
    payload["switches"]["s1"] = {"bmv2_exe": "   "}
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="bmv2_exe must not be empty"):
        Topology.from_file(path)


def test_validate_rejects_host_without_ip(tmp_path):
    payload = minimal_payload()
    payload["hosts"]["h1"]["ip"] = ""
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="ip is required"):
        Topology.from_file(path)


def test_link_rejects_nonpositive_bandwidth():
    with pytest.raises(TopologyError, match="bandwidth must be > 0"):
        LinkSpec.from_raw(["s1-p1", "s2-p1", "0ms", 0], 0)


def test_commands_must_be_strings(tmp_path):
    payload = minimal_payload()
    payload["hosts"]["h1"]["commands"] = [123]
    path = write_topology(tmp_path, payload)

    with pytest.raises(TopologyError, match="must be a string"):
        Topology.from_file(path)


def test_validate_rejects_switch_endpoint_without_port(tmp_path):
    topology = Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches={"s1": SwitchSpec(name="s1")},
        links=(
            LinkSpec(
                a=Endpoint(kind="switch", name="s1", port=None),
                b=Endpoint(kind="host", name="h1"),
            ),
        ),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )

    with pytest.raises(TopologyError, match="must specify a port"):
        topology.validate()


def test_validate_rejects_host_with_empty_name(tmp_path):
    topology = make_topology(
        tmp_path,
        hosts={"": HostSpec(name="", ip="10.0.0.1/24")},
    )

    with pytest.raises(TopologyError, match="host with empty name"):
        topology.validate()


def test_validate_rejects_non_string_command(tmp_path):
    topology = make_topology(
        tmp_path,
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24", commands=(123,))},
    )

    with pytest.raises(TopologyError, match="command 0 is not a string"):
        topology.validate()


def test_validate_rejects_switch_with_empty_name(tmp_path):
    topology = make_topology(
        tmp_path,
        switches={"": SwitchSpec(name="")},
    )

    with pytest.raises(TopologyError, match="switch with empty name"):
        topology.validate()


def test_validate_rejects_host_endpoint_with_port(tmp_path):
    topology = make_topology(
        tmp_path,
        links=(
            LinkSpec(
                a=Endpoint(kind="host", name="h1", port=1),
                b=Endpoint(kind="switch", name="s1", port=1),
            ),
        ),
    )

    with pytest.raises(TopologyError, match="host endpoint cannot have a port"):
        topology.validate()


def test_validate_rejects_unknown_endpoint_kind(tmp_path):
    topology = make_topology(
        tmp_path,
        links=(
            LinkSpec(
                a=Endpoint(kind="bridge", name="h1"),
                b=Endpoint(kind="switch", name="s1", port=1),
            ),
        ),
    )

    with pytest.raises(TopologyError, match="unknown endpoint kind"):
        topology.validate()


def test_validate_rejects_out_of_range_cpu_port(tmp_path):
    topology = make_topology(
        tmp_path,
        switches={"s1": SwitchSpec(name="s1", cpu_port=70000)},
    )

    with pytest.raises(TopologyError, match="cpu_port out of range"):
        topology.validate()


def test_validate_rejects_out_of_range_thrift_port(tmp_path):
    topology = make_topology(
        tmp_path,
        switches={"s1": SwitchSpec(name="s1", thrift_port=0)},
    )

    with pytest.raises(TopologyError, match="thrift_port out of range"):
        topology.validate()


def test_validate_rejects_empty_latency(tmp_path):
    topology = make_topology(
        tmp_path,
        links=(
            LinkSpec(
                a=Endpoint(kind="host", name="h1"),
                b=Endpoint(kind="switch", name="s1", port=1),
                latency="",
            ),
        ),
    )

    with pytest.raises(TopologyError, match="latency must be a non-empty string"):
        topology.validate()


def test_validate_rejects_nonpositive_bandwidth_direct(tmp_path):
    topology = make_topology(
        tmp_path,
        links=(
            LinkSpec(
                a=Endpoint(kind="host", name="h1"),
                b=Endpoint(kind="switch", name="s1", port=1),
                bandwidth=0.0,
            ),
        ),
    )

    with pytest.raises(TopologyError, match="bandwidth must be > 0"):
        topology.validate()



