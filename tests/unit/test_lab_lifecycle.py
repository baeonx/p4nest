"""``Lab`` 生命周期表征测试：锁住 up/stop 的可观察行为。"""

from __future__ import annotations

from pathlib import Path

import pytest

from p4nest.model.errors import ControlPlaneError, NetworkError
from p4nest.model.run import RunStore
from p4nest.session import Lab
from p4nest.topology import HostSpec, SwitchSpec, Topology


class FakeProgram:
    def __init__(self, tmp_path: Path) -> None:
        self.name = "main"
        self.source = None
        self.json_path = tmp_path / "build" / "main.json"
        self.p4info_path = tmp_path / "build" / "main.p4info.txtpb"


class FakeSwitchPlan:
    def __init__(self, program: FakeProgram) -> None:
        self.name = "s1"
        self.switch_type = "bmv2"
        self.device_id = 0
        self.grpc_port = 50051
        self.thrift_port = 9090
        self.program_plan = program
        self.group = None


class FakePlan:
    def __init__(self, tmp_path: Path) -> None:
        self.program = FakeProgram(tmp_path)
        self.switches = {"s1": FakeSwitchPlan(self.program)}
        self.programs = (self.program,)
        self.workdir = tmp_path
        self.log_dir = tmp_path / "logs"
        self.pcap_dir = tmp_path / "pcaps"
        self.build_dir = tmp_path / "build"


class FakeReport:
    def summary(self) -> str:
        return "fake report"


class FakeBuildManager:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def build(self, plan):
        return FakeReport()


class FakeCli:
    def __init__(self) -> None:
        self.opened = False

    def CLI(self) -> None:
        self.opened = True


class FakeSwitchRuntime:
    grpc_port = 50051
    thrift_port = 9090
    device_id = 0
    process_pid = 111
    log_file = None
    console_log = None


class FakeHostRuntime:
    pid = 222

    def defaultIntf(self):
        return None


class FakeNetwork:
    state = "started"

    def __init__(self, events) -> None:
        self.events = events
        self.net = FakeCli()
        self.switches = {"s1": FakeSwitchRuntime()}
        self.hosts = {"h1": FakeHostRuntime()}

    def start(self) -> None:
        self.events.append("network.start")

    def wait_ready(self, timeout) -> None:
        self.events.append(("network.wait_ready", timeout))

    def stop(self) -> None:
        self.events.append("network.stop")


class FakeController:
    def __init__(self, name, address, device_id, request_dump=None) -> None:
        self.name = name
        self.address = address
        self.device_id = device_id
        self.request_dump = request_dump
        self.connected = False
        self.events = []
        self.installed = None

    def connect(self) -> None:
        self.events.append("controller.connect")
        self.connected = True

    def disconnect(self) -> None:
        self.events.append("controller.disconnect")
        self.connected = False

    def install_pipeline(self, p4info, bmv2_json) -> None:
        self.installed = (p4info, bmv2_json)

    def read(self, table=None):
        return {}


class FailingController(FakeController):
    def connect(self) -> None:
        raise ControlPlaneError("cannot connect")


def make_lab(tmp_path, **options) -> Lab:
    topology = Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches={"s1": SwitchSpec(name="s1")},
        links=(),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )
    return Lab(topology, **options)


def prepare(monkeypatch, tmp_path, **lab_options):
    lab = make_lab(tmp_path, **lab_options)
    plan = FakePlan(tmp_path)
    events = []
    network = FakeNetwork(events)

    monkeypatch.setattr(lab, "_make_plan", lambda: plan)
    monkeypatch.setattr(lab, "_preflight", lambda selected: None)
    monkeypatch.setattr("p4nest.session.BuildManager", FakeBuildManager)
    monkeypatch.setattr("p4nest.build.BuildManager", FakeBuildManager)
    monkeypatch.setattr(
        "p4nest.plugins.mininet_bmv2.builder.build_network", lambda plan, **kwargs: network
    )
    monkeypatch.setattr(
        "p4nest.control.server.default_socket_path",
        lambda log_dir: tmp_path / "control.sock",
    )
    monkeypatch.setattr("p4nest.plugins.mininet_bmv2.controller.Bmv2Controller", FakeController)
    return lab, plan, network, events


def test_legacy_connect_uses_runtime_ports(monkeypatch, tmp_path):
    lab, _, network, _ = prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "p4nest.network.build_network", lambda plan, **kwargs: network
    )
    lab.start()
    lab.wait_ready()

    def factory(name, address, device_id, request_dump=None):
        return FakeController(name, address, device_id, request_dump)

    monkeypatch.setattr("p4nest.p4rt.Bmv2Controller", factory)

    lab.connect()

    assert lab.controllers["s1"].address == "127.0.0.1:50051"


def test_legacy_start_passes_backend_options_to_builder(monkeypatch, tmp_path):
    lab, _, network, _ = prepare(monkeypatch, tmp_path)
    seen = {}

    def factory(plan, **kwargs):
        seen.update(kwargs)
        return network

    monkeypatch.setattr("p4nest.plugins.mininet_bmv2.builder.build_network", factory)
    monkeypatch.setattr("p4nest.network.build_network", factory)

    lab.start()

    assert seen["options"]["bmv2_exe"] == lab.bmv2_exe
    assert seen["options"]["grpc_base"] == lab.grpc_base
    assert seen["options"]["thrift_base"] == lab.thrift_base


def test_up_starts_network_connects_and_installs_pipeline(monkeypatch, tmp_path):
    lab, plan, network, events = prepare(monkeypatch, tmp_path)

    lab.up(start_control=False)

    controller = lab.controllers["s1"]
    assert events[:2] == ["network.start", ("network.wait_ready", 10.0)]
    assert controller.events == ["controller.connect"]
    assert controller.installed == (plan.program.p4info_path, plan.program.json_path)
    assert lab.network is network
    assert lab.plan is plan
    assert lab.report.summary() == "fake report"


def test_up_tells_network_not_to_write_run_json(monkeypatch, tmp_path):
    lab, _, network, _ = prepare(monkeypatch, tmp_path)
    seen = {}

    def factory(plan, **kwargs):
        seen.update(kwargs)
        return network

    monkeypatch.setattr("p4nest.plugins.mininet_bmv2.builder.build_network", factory)

    lab.up(start_control=False)

    assert seen["write_run_json"] is False


def test_up_passes_explicit_plugin_options_to_the_plugin(monkeypatch, tmp_path):
    lab, plan, _, _ = prepare(
        monkeypatch, tmp_path, plugin_options={"grpc_base": 60001}
    )
    captured = {}

    def prepare_options(config, plugin):
        captured.update(config.plugin_options)
        return config

    monkeypatch.setattr("p4nest.kernel.prepare_plugin_options", prepare_options)

    lab.up(start_control=False)

    assert captured["grpc_base"] == 60001
    assert captured["bmv2_exe"] == "simple_switch_grpc"
    assert captured["log_dir"] == str(plan.log_dir)


def test_up_writes_kernel_run_json_with_legacy_fields(monkeypatch, tmp_path):
    lab, plan, _, _ = prepare(monkeypatch, tmp_path)

    lab.up(start_control=False)

    record = RunStore(plan.log_dir).load()
    assert record.status == "started"
    assert record.schema_version == 2
    assert record.plugin == "mininet-bmv2"
    assert record.contract_version == "1.1"
    assert record.control_socket == str(tmp_path / "control.sock")
    switch = record.switches["s1"]
    assert switch["grpc_port"] == 50051
    assert switch["thrift_port"] == 9090
    assert switch["device_id"] == 0
    assert switch["program"] == "main"
    assert switch["group"] is None
    assert switch["p4info_path"] == str(plan.program.p4info_path)
    assert switch["json_path"] == str(plan.program.json_path)
    assert switch["pid"] == 111
    assert record.hosts["h1"]["pid"] == 222
    assert record.hosts["h1"]["ip"] == "10.0.0.1/24"

    lab.stop()

    assert RunStore(plan.log_dir).load().status == "stopped"


def test_up_stops_network_when_connect_fails(monkeypatch, tmp_path):
    lab, _, _, events = prepare(monkeypatch, tmp_path)
    monkeypatch.setattr("p4nest.plugins.mininet_bmv2.controller.Bmv2Controller", FailingController)

    with pytest.raises(ControlPlaneError, match="cannot connect"):
        lab.up(start_control=False)

    assert "network.stop" in events
    assert lab._stopped is True


def test_stop_disconnects_controllers_before_stopping_network(monkeypatch, tmp_path):
    lab, _, network, events = prepare(monkeypatch, tmp_path)
    controller = FakeController("s1", "127.0.0.1:50051", 0)
    lab._controllers = {"s1": controller}
    lab._network = network
    lab._started = True

    lab.stop()

    assert controller.events == ["controller.disconnect"]
    assert events == ["network.stop"]


def test_stop_is_idempotent(monkeypatch, tmp_path):
    lab, _, network, events = prepare(monkeypatch, tmp_path)
    lab._network = network
    lab._started = True

    lab.stop()
    lab.stop()

    assert events.count("network.stop") == 1


def test_stop_collects_errors_into_network_error(monkeypatch, tmp_path):
    lab, _, network, events = prepare(monkeypatch, tmp_path)

    class BrokenController(FakeController):
        def disconnect(self) -> None:
            raise NetworkError("disconnect failed")

    lab._controllers = {"s1": BrokenController("s1", "127.0.0.1:50051", 0)}
    lab._network = network
    lab._started = True

    with pytest.raises(NetworkError, match="errors while stopping Lab"):
        lab.stop()

    assert "network.stop" in events


def test_up_starts_control_when_requested(monkeypatch, tmp_path):
    lab, _, _, _ = prepare(monkeypatch, tmp_path)
    called = []
    monkeypatch.setattr(lab, "start_control", lambda: called.append(True))

    lab.up(start_control=True)

    assert called == [True]


def test_up_translates_contract_dataplane_error(monkeypatch, tmp_path):
    from p4nest.contracts.errors import DataPlaneError as ContractDataPlaneError

    lab, _, _, _ = prepare(monkeypatch, tmp_path)

    def failing(plan, **kwargs):
        raise ContractDataPlaneError("data plane exploded")

    monkeypatch.setattr("p4nest.plugins.mininet_bmv2.builder.build_network", failing)

    with pytest.raises(NetworkError, match="data plane exploded"):
        lab.up(start_control=False)
