"""``Lab`` 插件选择：默认 Mininet 与显式 fake 插件。"""

from __future__ import annotations

import json
import subprocess
import sys
import warnings

import pytest

from p4nest.flows.config import FlowConfig
from p4nest.kernel.errors import ConfigurationError
from p4nest.model.errors import PlanError
from p4nest.model.run import RunStore
from p4nest.model.table import TableEntrySpec
from p4nest.model.topology import Topology
from p4nest.plugins.fake import FakeChannel, FakePlugin
from p4nest.shell.lab import Lab


def write_topology(tmp_path, *, switch_type: str | None = None) -> Topology:
    (tmp_path / "main.p4").write_text("// fake program\n", encoding="utf-8")
    switch: dict[str, object] = {"p4_source": "main.p4"}
    if switch_type is not None:
        switch["switch_type"] = switch_type
    payload = {
        "name": "lab-fake",
        "hosts": {"h1": {"ip": "10.0.0.1/24"}},
        "switches": {"s1": switch},
        "links": [["h1", "s1-p1"]],
    }
    path = tmp_path / "topology.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return Topology.from_file(path, workdir=tmp_path)


def test_default_plugin_is_mininet_bmv2(tmp_path):
    lab = Lab(write_topology(tmp_path))

    assert lab.plugin_name == "mininet-bmv2"


def test_plugin_name_resolves_through_the_registry(tmp_path):
    lab = Lab(write_topology(tmp_path), plugin="fake")

    assert lab.plugin_name == "fake"
    assert isinstance(lab.plugin, FakePlugin)


def test_fake_plugin_does_not_load_mininet_backend_options(tmp_path):
    code = (
        "import sys\n"
        "from p4nest.model.topology import HostSpec, SwitchSpec, Topology\n"
        "from p4nest.shell.lab import Lab\n"
        "topology = Topology(\n"
        "    name='t',\n"
        "    hosts={'h1': HostSpec(name='h1', ip='10.0.0.1/24')},\n"
        "    switches={'s1': SwitchSpec(name='s1')},\n"
        "    links=(),\n"
        "    source=sys.argv[1],\n"
        "    workdir=sys.argv[2],\n"
        ")\n"
        "Lab(topology, plugin='fake')\n"
        "loaded = [\n"
        "    name for name in sys.modules\n"
        "    if name.startswith('p4nest.plugins.mininet_bmv2')\n"
        "]\n"
        "assert not loaded, loaded\n"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            str(tmp_path / "topology.json"),
            str(tmp_path),
        ],
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_explicit_mininet_plugin_keeps_compiler_options(tmp_path):
    lab = Lab(
        write_topology(tmp_path),
        plugin="mininet-bmv2",
        plugin_options={"p4c": "/opt/p4c"},
    )

    assert lab.plugin_name == "mininet-bmv2"
    assert lab.plugin.compiler(lab.plugin_options).executable == "/opt/p4c"


def test_plugin_options_can_configure_the_mininet_compiler(tmp_path):
    lab = Lab(
        write_topology(tmp_path),
        plugin="mininet-bmv2",
        plugin_options={"p4c": "/opt/p4c", "p4c_args": ["-O2"]},
    )

    assert lab.plugin_options["p4c"] == "/opt/p4c"
    assert lab.plugin_options["p4c_args"] == ("-O2",)
    assert lab.plugin.compiler(lab.plugin_options).executable == "/opt/p4c"


def test_legacy_backend_arguments_are_rejected(tmp_path):
    with pytest.raises(TypeError):
        Lab(write_topology(tmp_path), grpc_base=60001)


def test_plugin_options_do_not_emit_a_deprecation_warning(tmp_path):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        Lab(write_topology(tmp_path), plugin_options={"grpc_base": 60001})

    assert caught == []


def test_plugin_instance_bypasses_the_registry(tmp_path):
    instance = FakePlugin()

    lab = Lab(write_topology(tmp_path), plugin=instance)

    assert lab.plugin is instance
    assert lab.plugin_name == "fake"


def test_invalid_plugin_object_is_rejected(tmp_path):
    with pytest.raises(ConfigurationError, match="plugin"):
        Lab(write_topology(tmp_path), plugin=object())


def test_from_topology_accepts_a_plugin_name(tmp_path):
    topology = write_topology(tmp_path)

    lab = Lab.from_topology(
        topology.source,
        workdir=tmp_path,
        plugin="fake",
    )

    assert lab.plugin_name == "fake"


def test_fake_plugin_fills_missing_switch_type(tmp_path):
    lab = Lab(write_topology(tmp_path), plugin="fake")

    lab.build()

    assert lab.plan.switches["s1"].switch_type == "fake"


def test_lab_rejects_switch_type_the_plugin_does_not_support(tmp_path):
    lab = Lab(write_topology(tmp_path, switch_type="bmv2"), plugin="fake")

    with pytest.raises(PlanError, match="bmv2"):
        lab.build()


def test_fake_plugin_builds_with_its_own_compiler(tmp_path):
    lab = Lab(write_topology(tmp_path), plugin="fake")

    report = lab.build()

    assert report.compiled_count == 1
    assert lab.plan.programs[0].json_path.is_file()
    assert lab.plan.programs[0].p4info_path.is_file()


def test_fake_plugin_runs_lab_up_and_writes_run_json(tmp_path):
    lab = Lab(write_topology(tmp_path), plugin="fake")
    flows = FlowConfig(
        {
            "s1": (
                TableEntrySpec(
                    table="ipv4_lpm",
                    match={"ipv4_dst": "10.0.0.0/24"},
                    action="forward",
                    params={"port": 1},
                    priority=10,
                ),
            )
        }
    )

    lab.up(flows=flows)

    assert lab.network is None
    channel = lab.controllers["s1"]
    assert isinstance(channel, FakeChannel)
    assert channel.connected is True
    assert channel.installed is not None
    assert channel.read("ipv4_lpm")[0].params == {"port": 1}
    store = RunStore(lab.plan.log_dir)
    assert store.load().status == "started"
    assert store.load().plugin == "fake"

    lab.stop()

    record = store.load()
    assert record.status == "stopped"
    assert record.plugin == "fake"
    assert record.contract_version == "1.1"
    assert record.switches["s1"]["control"]["kind"] == "fake"
    assert record.hosts["h1"]["ip"] == "10.0.0.1/24"
