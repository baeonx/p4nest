from pathlib import Path
from types import SimpleNamespace

import pytest

from p4nest.contracts.dataplane import DataPlaneInfo
from p4nest.contracts.errors import ControlPlaneError, DataPlaneError
from p4nest.contracts.plugin import PluginManifest
from p4nest.kernel.config import LabConfig
from p4nest.kernel.errors import (
    CapabilityError,
    ExperimentBusyError,
    InvalidStateTransition,
    UnsupportedSwitchTypeError,
)
from p4nest.kernel.experiment import ExperimentKernel
from p4nest.kernel.state import ExperimentState
from p4nest.model.run import RunStore
from p4nest.model.runtime import ControlEndpoint, HostRuntime, SwitchRuntime
from p4nest.model.topology import HostSpec, SwitchSpec, Topology


class FakeHandle:
    state = "started"

    def __init__(self, info, events, *, fail_ready=False):
        self.info = info
        self.events = events
        self.fail_ready = fail_ready

    def wait_ready(self, timeout):
        self.events.append("dataplane.wait_ready")
        if self.fail_ready:
            raise DataPlaneError("switch did not become ready")

    def serve(self):
        self.events.append("dataplane.serve")

    def cli(self):
        self.events.append("dataplane.cli")

    def stop(self):
        self.events.append("dataplane.stop")


class FakeChannel:
    def __init__(self, endpoint, events, *, fail_install=False):
        self.endpoint = endpoint
        self.events = events
        self.fail_install = fail_install
        self.connected = False
        self.installed = None

    def connect(self):
        self.events.append(f"channel.connect:{self.endpoint.switch}")
        self.connected = True

    def close(self):
        self.events.append(f"channel.close:{self.endpoint.switch}")

    def install_pipeline(self, artifacts):
        self.installed = artifacts
        self.events.append(f"channel.install:{self.endpoint.switch}")
        if self.fail_install:
            raise ControlPlaneError("pipeline rejected")

    def write(self, entry):
        return None

    def delete(self, entry):
        return None

    def write_batch(self, updates):
        return None

    def read(self, table=None):
        return []

    def write_member(self, member):
        return None

    def write_group(self, group):
        return None

    def read_members(self, action_profile=None):
        return []

    def read_groups(self, action_profile=None):
        return []

    def packet_out(self, payload, metadata):
        return None


class FakeDataPlane:
    def __init__(self, handle, events):
        self.handle = handle
        self.events = events

    def check(self, request):
        return []

    def start(self, request):
        self.events.append("dataplane.start")
        return self.handle


class FakeControlPlane:
    def __init__(self, events, *, fail_install=False):
        self.events = events
        self.fail_install = fail_install

    def check(self, endpoints, options):
        return []

    def open(self, endpoint, options):
        self.events.append(f"controlplane.open:{endpoint.switch}")
        return FakeChannel(endpoint, self.events, fail_install=self.fail_install)


class FakePlugin:
    def __init__(self, events, *, fail_ready=False, fail_install=False, controlplane=True):
        self.manifest = PluginManifest(
            name="fake",
            version="0.1.0",
            contract_version="1.0",
            switch_types=("fake",),
            capabilities=frozenset({"dataplane", "controlplane", "probe"}),
        )
        self.events = events
        info = DataPlaneInfo(
            switches={
                "s1": SwitchRuntime(
                    name="s1",
                    control=ControlEndpoint(
                        switch="s1",
                        kind="p4runtime-grpc",
                        address="127.0.0.1:50051",
                        device_id=0,
                    ),
                    metadata={"switch_type": "fake"},
                )
            },
            hosts={"h1": HostRuntime(name="h1", pid=123, interface="h1-eth0")},
        )
        self._handle = FakeHandle(info, events, fail_ready=fail_ready)
        self._dataplane = FakeDataPlane(self._handle, events)
        self._controlplane = (
            FakeControlPlane(events, fail_install=fail_install) if controlplane else None
        )

    def validate_options(self, options):
        return dict(options)

    def preflight(self, topology, options):
        return []

    def compiler(self):
        return None

    def dataplane(self):
        return self._dataplane

    def controlplane(self):
        return self._controlplane

    def probe(self):
        return None


def topology():
    return Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches={"s1": SwitchSpec(name="s1")},
        links=(),
        source=Path("/tmp/topology.json"),
        workdir=Path("/tmp"),
    )


def make_kernel(tmp_path, events, *, fail_ready=False, fail_install=False, controlplane=True):
    log_dir = tmp_path / "run-1"
    config = LabConfig(workdir=tmp_path, log_dir=str(log_dir))
    plugin = FakePlugin(
        events,
        fail_ready=fail_ready,
        fail_install=fail_install,
        controlplane=controlplane,
    )
    return ExperimentKernel(
        plugin,
        config,
        topology=topology(),
        run_store=RunStore(log_dir),
    )


def test_bind_plan_rejects_switch_type_outside_plugin_manifest(tmp_path):
    kernel = make_kernel(tmp_path, [])
    plan = SimpleNamespace(
        switches={"s1": SimpleNamespace(switch_type="bmv2")}
    )

    with pytest.raises(UnsupportedSwitchTypeError, match="bmv2"):
        kernel.bind_plan(topology(), plan=plan)

    assert kernel.busy is False


def drive_to_ready(kernel):
    kernel.bind_plan(topology(), plan=object())
    kernel.mark_built(report=object(), artifacts=object())
    kernel.start()
    kernel.wait_ready(5.0)


def test_success_path_transitions_and_writes_run_json(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events)
    store = kernel.run_store

    drive_to_ready(kernel)
    kernel.connect()
    kernel.install()
    kernel.apply(lambda channels: events.append("flows.apply"))
    kernel.serve()
    kernel.stop()

    assert events == [
        "dataplane.start",
        "dataplane.wait_ready",
        "controlplane.open:s1",
        "channel.connect:s1",
        "channel.install:s1",
        "flows.apply",
        "dataplane.serve",
        "channel.close:s1",
        "dataplane.stop",
    ]
    assert kernel.state is ExperimentState.STOPPED
    assert store.load().status == "stopped"


def test_run_json_status_follows_each_step(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events)
    store = kernel.run_store

    kernel.bind_plan(topology(), plan=object())
    assert store.load().status == "planned"

    kernel.mark_built(report=object(), artifacts=object())
    assert store.load().status == "built"

    kernel.start()
    assert store.load().status == "starting"

    kernel.wait_ready(5.0)
    assert store.load().status == "started"


def test_readiness_failure_rolls_back_and_records_error(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events, fail_ready=True)

    kernel.bind_plan(topology(), plan=object())
    kernel.mark_built(report=object(), artifacts=object())
    kernel.start()

    with pytest.raises(DataPlaneError, match="did not become ready"):
        kernel.wait_ready(1.0)

    assert kernel.state is ExperimentState.STOPPED
    assert "did not become ready" in kernel.error
    assert events[-1] == "dataplane.stop"
    record = kernel.run_store.load()
    assert record.status == "error"
    assert "did not become ready" in record.error


def test_install_failure_closes_channels_before_stopping_dataplane(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events, fail_install=True)

    drive_to_ready(kernel)
    kernel.connect()

    with pytest.raises(ControlPlaneError, match="pipeline rejected"):
        kernel.install()

    assert events[-2:] == ["channel.close:s1", "dataplane.stop"]
    assert kernel.state is ExperimentState.STOPPED
    assert kernel.run_store.load().status == "error"


def test_install_uses_the_artifacts_for_each_switch(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events)
    artifacts = object()
    kernel.bind_plan(topology(), plan=object())
    kernel.mark_built(report=object(), artifacts={"s1": artifacts})
    kernel.start()
    kernel.wait_ready(5.0)
    kernel.connect()

    kernel.install()

    assert kernel.channels["s1"].installed is artifacts


def test_install_skips_switches_without_artifacts(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events)
    kernel.bind_plan(topology(), plan=object())
    kernel.mark_built(report=object(), artifacts={})
    kernel.start()
    kernel.wait_ready(5.0)
    kernel.connect()

    kernel.install()

    assert "channel.install:s1" not in events
    assert kernel.state is ExperimentState.INSTALLED


def test_stop_is_idempotent(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events)
    drive_to_ready(kernel)

    kernel.stop()
    kernel.stop()

    assert events.count("dataplane.stop") == 1


def test_second_experiment_is_rejected_while_active(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events)
    kernel.bind_plan(topology(), plan=object())

    with pytest.raises(ExperimentBusyError):
        kernel.bind_plan(topology(), plan=object())

    kernel.stop()


def test_missing_controlplane_port_is_reported(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events, controlplane=False)
    drive_to_ready(kernel)

    with pytest.raises(CapabilityError, match="controlplane"):
        kernel.connect()

    assert kernel.state is ExperimentState.STOPPED
    assert "controlplane" in kernel.error


def test_connect_without_started_dataplane_is_an_invalid_transition(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events)

    with pytest.raises(InvalidStateTransition, match="cannot transition"):
        kernel.connect()


def test_run_json_records_switch_and_host_facts(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events)
    drive_to_ready(kernel)

    record = kernel.run_store.load()

    assert record.plugin == "fake"
    assert record.switches["s1"]["device_id"] == 0
    assert record.switches["s1"]["switch_type"] == "fake"
    assert record.switches["s1"]["control"]["address"] == "127.0.0.1:50051"
    assert record.hosts["h1"]["pid"] == 123
    assert record.hosts["h1"]["interface"] == "h1-eth0"
    assert record.hosts["h1"]["ip"] == "10.0.0.1/24"


def test_serve_can_be_stopped_from_another_thread(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events)
    drive_to_ready(kernel)
    kernel.connect()
    kernel.install()
    kernel.apply(lambda channels: None)

    def blocking_serve():
        events.append("dataplane.serve")
        kernel.stop()

    kernel.handle.serve = blocking_serve

    kernel.serve()

    assert kernel.state is ExperimentState.STOPPED
    assert kernel.run_store.load().status == "stopped"


def test_apply_passes_channels_to_the_core_service(tmp_path):
    events = []
    kernel = make_kernel(tmp_path, events)
    drive_to_ready(kernel)
    kernel.connect()
    kernel.install()
    seen = {}

    kernel.apply(lambda channels: seen.update(channels))

    assert set(seen) == {"s1"}
    assert seen["s1"].endpoint.switch == "s1"
    assert kernel.state is ExperimentState.FLOWS_APPLIED
