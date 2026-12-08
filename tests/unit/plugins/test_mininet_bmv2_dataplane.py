"""数据面适配器：把 Mininet 网络投影成契约 DTO。"""

from __future__ import annotations

from pathlib import Path

from p4nest.contracts.dataplane import DataPlaneRequest
from p4nest.plugins.mininet_bmv2.dataplane import MininetDataPlane, MininetHandle


class FakeInterface:
    name = "h1-eth0"


class FakeHost:
    pid = 123

    def defaultIntf(self):
        return FakeInterface()


class FakeSwitch:
    grpc_port = 50051
    thrift_port = 9090
    device_id = 7
    process_pid = 456
    log_file = Path("/logs/s1/p4.log")
    console_log = Path("/logs/s1/console.log")


class FakeCli:
    def __init__(self) -> None:
        self.opened = False

    def CLI(self) -> None:
        self.opened = True


class FakeNetwork:
    state = "started"

    def __init__(self) -> None:
        self.switches = {"s1": FakeSwitch()}
        self.hosts = {"h1": FakeHost()}
        self.net = FakeCli()
        self.log_dir = Path("/logs")
        self.calls = []

    def start(self) -> None:
        self.calls.append("start")

    def wait_ready(self, timeout) -> None:
        self.calls.append(("wait_ready", timeout))

    def wait_forever(self) -> None:
        self.calls.append("serve")

    def stop(self) -> None:
        self.calls.append("stop")


def make_request(tmp_path, plan=None, options=None) -> DataPlaneRequest:
    return DataPlaneRequest(
        plan=plan or object(),
        run_dir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        flows_path=None,
        control_socket=None,
        options=options or {},
    )


def test_handle_info_projects_switches_and_hosts():
    handle = MininetHandle(FakeNetwork())

    info = handle.info

    assert info.switches["s1"].control.address == "127.0.0.1:50051"
    assert info.switches["s1"].control.device_id == 7
    assert info.switches["s1"].pid == 456
    assert info.switches["s1"].metadata == {
        "switch_type": "bmv2",
        "grpc_port": 50051,
        "thrift_port": 9090,
    }
    assert info.hosts["h1"].pid == 123
    assert info.hosts["h1"].interface == "h1-eth0"
    assert info.hosts["h1"].log_file == Path("/logs/hosts/h1.log")


def test_handle_wait_ready_and_serve_delegate():
    network = FakeNetwork()
    handle = MininetHandle(network)

    handle.wait_ready(3.0)
    handle.serve()

    assert network.calls == [("wait_ready", 3.0), "serve"]


def test_handle_cli_enters_mininet_cli():
    network = FakeNetwork()
    handle = MininetHandle(network)

    handle.cli()

    assert network.net.opened is True


def test_dataplane_start_builds_and_starts_network(tmp_path):
    network = FakeNetwork()
    seen = {}

    def factory(plan, *, flows_path, control_socket, options, write_run_json):
        seen["plan"] = plan
        seen["flows_path"] = flows_path
        seen["control_socket"] = control_socket
        seen["options"] = options
        seen["write_run_json"] = write_run_json
        return network

    plan = object()
    request = make_request(tmp_path, plan=plan, options={"grpc_base": 60001})

    handle = MininetDataPlane(factory).start(request)

    assert seen["plan"] is plan
    assert seen["flows_path"] is None
    assert seen["control_socket"] is None
    assert seen["options"] == {"grpc_base": 60001}
    assert seen["write_run_json"] is False
    assert network.calls == ["start"]
    assert handle.network is network


def test_dataplane_can_keep_network_run_json_writer(tmp_path):
    network = FakeNetwork()
    seen = {}

    def factory(plan, *, flows_path, control_socket, options, write_run_json):
        seen["write_run_json"] = write_run_json
        return network

    request = make_request(tmp_path)

    MininetDataPlane(factory, write_run_json=True).start(request)

    assert seen["write_run_json"] is True


def test_dataplane_check_returns_no_diagnostics(tmp_path):
    assert MininetDataPlane().check(make_request(tmp_path)) == ()


def test_dataplane_start_uses_control_socket_option(tmp_path):
    network = FakeNetwork()
    seen = {}

    def factory(plan, *, flows_path, control_socket, options, write_run_json):
        seen["control_socket"] = control_socket
        return network

    socket = tmp_path / "control.sock"
    request = make_request(tmp_path, options={"control_socket": str(socket)})

    MininetDataPlane(factory).start(request)

    assert seen["control_socket"] == socket


def test_default_factory_uses_the_plugin_builder(monkeypatch, tmp_path):
    network = FakeNetwork()
    seen = {}

    def factory(plan, *, flows_path, control_socket, options, write_run_json):
        seen["plan"] = plan
        seen["flows_path"] = flows_path
        seen["control_socket"] = control_socket
        seen["options"] = options
        seen["write_run_json"] = write_run_json
        return network

    monkeypatch.setattr(
        "p4nest.plugins.mininet_bmv2.builder.build_network", factory
    )
    plan = object()
    request = make_request(tmp_path, plan=plan, options={"grpc_base": 60002})

    handle = MininetDataPlane().start(request)

    assert seen["plan"] is plan
    assert seen["flows_path"] is None
    assert seen["control_socket"] is None
    assert seen["options"] == {"grpc_base": 60002}
    assert seen["write_run_json"] is False
    assert handle.network is network
    assert network.calls == ["start"]
