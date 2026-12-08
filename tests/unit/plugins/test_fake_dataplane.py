"""fake 数据面：从计划投影出运行记录。"""

from __future__ import annotations

from p4nest.contracts.dataplane import DataPlane, DataPlaneHandle, DataPlaneRequest
from p4nest.model.plan import ProgramPlan, SwitchPlan, TopologyPlan
from p4nest.model.topology import HostSpec, SwitchSpec, Topology
from p4nest.plugins.fake.dataplane import FakeDataPlane, FakeHandle


def make_topology(tmp_path) -> Topology:
    return Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24", mac="aa:bb:cc:dd:ee:ff")},
        switches={"s1": SwitchSpec(name="s1")},
        links=(),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )


def make_plan(tmp_path) -> TopologyPlan:
    topology = make_topology(tmp_path)
    program = ProgramPlan(
        name="main",
        source=tmp_path / "main.p4",
        json_path=tmp_path / "build" / "main.json",
        p4info_path=tmp_path / "build" / "main.p4info.txtpb",
    )
    switch = SwitchPlan(
        name="s1",
        switch_type="bmv2",
        device_id=3,
        grpc_port=50051,
        thrift_port=9090,
        bmv2_exe="simple_switch_grpc",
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


def make_request(tmp_path) -> DataPlaneRequest:
    return DataPlaneRequest(
        plan=make_plan(tmp_path),
        run_dir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        flows_path=None,
        control_socket=None,
        options={},
    )


def test_start_projects_switches_and_hosts(tmp_path):
    handle = FakeDataPlane().start(make_request(tmp_path))

    info = handle.info
    assert info.switches["s1"].control.kind == "fake"
    assert info.switches["s1"].control.address == "fake://s1"
    assert info.switches["s1"].control.device_id == 3
    assert info.switches["s1"].pid is None
    assert info.switches["s1"].metadata == {"switch_type": "bmv2"}
    assert info.hosts["h1"].interface == "h1-eth0"
    assert info.hosts["h1"].pid is None


def test_start_creates_log_and_pcap_directories(tmp_path):
    FakeDataPlane().start(make_request(tmp_path))

    assert (tmp_path / "logs").is_dir()
    assert (tmp_path / "pcaps").is_dir()


def test_handle_state_and_stop_are_idempotent(tmp_path):
    handle = FakeDataPlane().start(make_request(tmp_path))

    assert isinstance(handle, FakeHandle)
    assert handle.state == "started"
    handle.stop()
    handle.stop()

    assert handle.state == "stopped"


def test_wait_ready_does_not_block(tmp_path):
    handle = FakeDataPlane().start(make_request(tmp_path))

    handle.wait_ready(1.0)

    assert handle.state == "started"


def test_check_returns_no_diagnostics(tmp_path):
    assert FakeDataPlane().check(make_request(tmp_path)) == ()


def test_dataplane_and_handle_match_the_contract_protocols(tmp_path):
    plane = FakeDataPlane()
    handle = plane.start(make_request(tmp_path))

    assert isinstance(plane, DataPlane)
    assert isinstance(handle, DataPlaneHandle)
