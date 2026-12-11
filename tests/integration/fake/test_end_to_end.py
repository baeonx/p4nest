"""无 Mininet 的端到端：fake 插件驱动真实内核、构建与流表服务。"""

from __future__ import annotations

import json

from p4nest.build import BuildManager
from p4nest.contracts.compiler import PipelineArtifacts
from p4nest.flows.apply import apply_flows
from p4nest.flows.config import FlowConfig
from p4nest.kernel import (
    ExperimentKernel,
    LabConfig,
    PluginRegistry,
    prepare_plugin_options,
)
from p4nest.model.plan import PlanBuilder
from p4nest.model.run import RunStore
from p4nest.model.table import TableEntrySpec
from p4nest.model.topology import Topology


def write_topology(tmp_path) -> Topology:
    (tmp_path / "main.p4").write_text("// fake program\n", encoding="utf-8")
    payload = {
        "name": "fake-e2e",
        "hosts": {"h1": {"ip": "10.0.0.1/24"}},
        "switches": {"s1": {"switch_type": "fake", "p4_source": "main.p4"}},
        "links": [["h1", "s1-p1"]],
    }
    path = tmp_path / "topology.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return Topology.from_file(path, workdir=tmp_path)


def test_fake_plugin_drives_the_kernel_end_to_end(tmp_path):
    topology = write_topology(tmp_path)
    plan = PlanBuilder(
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
    ).build(topology)
    plugin = PluginRegistry(entry_points=lambda: ()).resolve("fake")
    config = prepare_plugin_options(
        LabConfig(
            plugin="fake",
            workdir=tmp_path,
            log_dir=str(tmp_path / "logs"),
            pcap_dir=str(tmp_path / "pcaps"),
            build_dir=str(tmp_path / "build"),
            timeout=1.0,
        ),
        plugin,
    )

    report = BuildManager(plugin.compiler({}), mode="always").build(plan)
    program = plan.programs[0]
    pipeline = PipelineArtifacts(
        kind="fake",
        primary=program.json_path,
        p4info=program.p4info_path,
        auxiliary={},
        fingerprint="e2e",
    )
    artifacts = {name: pipeline for name in plan.switches}
    store = RunStore(tmp_path / "logs")
    kernel = ExperimentKernel(plugin, config, topology=topology, run_store=store)

    kernel.bind_plan(topology, plan)
    kernel.mark_built(report, artifacts)
    kernel.start()
    kernel.wait_ready(1.0)
    kernel.connect()
    kernel.install()
    flow_config = FlowConfig(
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
    kernel.apply(lambda channels: apply_flows(channels, flow_config))

    assert report.compiled_count == 1
    assert (tmp_path / "build" / "main.json").is_file()
    assert kernel.channels["s1"].read("ipv4_lpm")[0].params == {"port": 1}

    kernel.stop()
    record = store.load()

    assert record.schema_version == 2
    assert record.plugin == "fake"
    assert record.contract_version == "1.1"
    assert record.status == "stopped"
    assert record.topology == str(topology.source)
    assert record.topology_name == "fake-e2e"
    assert record.run_id == "logs"
    assert record.workdir == str(tmp_path)
    assert record.build_dir == str(tmp_path / "build")
    assert record.log_dir == str(tmp_path / "logs")
    assert record.pcap_dir == str(tmp_path / "pcaps")
    assert record.flows_path is None
    assert record.control_socket is None
    assert record.started_at is not None
    assert record.finished_at is not None
    assert record.error is None
    assert record.switches["s1"]["switch_type"] == "fake"
    assert record.switches["s1"]["device_id"] == 0
    assert record.switches["s1"]["control"] == {
        "kind": "fake",
        "address": "fake://s1",
        "device_id": 0,
    }
    assert record.switches["s1"]["pid"] is None
    assert record.switches["s1"]["log_file"] == str(plan.switches["s1"].log_file)
    assert record.hosts["h1"]["pid"] is None
    assert record.hosts["h1"]["interface"] == "h1-eth0"
    assert record.hosts["h1"]["ip"] == "10.0.0.1/24"
    assert kernel.state.value == "stopped"
