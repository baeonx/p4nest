"""CLI 选择 fake 插件：不依赖 Mininet 跑通一次 run。"""

from __future__ import annotations

import json

from p4nest.cli import main
from p4nest.model.run import RunStore


def write_topology(tmp_path) -> str:
    (tmp_path / "main.p4").write_text("// fake program\n", encoding="utf-8")
    payload = {
        "name": "cli-fake",
        "hosts": {"h1": {"ip": "10.0.0.1/24"}},
        "switches": {"s1": {"p4_source": "main.p4"}},
        "links": [["h1", "s1-p1"]],
    }
    path = tmp_path / "topology.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


def test_run_with_fake_plugin_writes_a_stopped_record(tmp_path):
    topology = write_topology(tmp_path)

    assert (
        main(
            [
                "run",
                "--topo",
                topology,
                "--workdir",
                str(tmp_path),
                "--plugin",
                "fake",
                "--no-cli",
            ]
        )
        == 0
    )

    record = RunStore(tmp_path / "logs").load()
    assert record.status == "stopped"
    assert record.plugin == "fake"
