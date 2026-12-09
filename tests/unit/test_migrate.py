"""``migrate_runtime``：旧 runtime.json 到 flows.json 的转换。"""

from __future__ import annotations

import json

import pytest

from p4nest.migrate import MigrationReport, migrate_runtime
from p4nest.model.errors import FlowError


def write_topology(tmp_path, *, runtime: dict | None = None):
    runtime_path = tmp_path / "runtime" / "s1.json"
    runtime_path.parent.mkdir()
    runtime_path.write_text(json.dumps(runtime or {}), encoding="utf-8")
    topology = {
        "name": "migrate",
        "switches": {"s1": {"runtime_json": str(runtime_path)}},
    }
    path = tmp_path / "topology.json"
    path.write_text(json.dumps(topology), encoding="utf-8")
    return path


def test_migrate_runtime_converts_entries_and_collects_warnings(tmp_path):
    topology = write_topology(
        tmp_path,
        runtime={
            "target": "bmv2",
            "table_entries": [
                {
                    "table_name": "ipv4_lpm",
                    "action_name": "forward",
                    "match": {"ipv4_dst": "10.0.0.0/24"},
                    "action_params": {"port": 1},
                    "priority": 10,
                }
            ],
            "multicast_group_entries": [{"group_id": 1}],
        },
    )

    report = migrate_runtime(topology, workdir=tmp_path)

    assert report.entries == 1
    assert report.switches == ("s1",)
    assert "target=bmv2" in report.references[0]
    assert "multicast_group_entries is not migrated" in report.warnings[0]
    flows = json.loads(report.output.read_text(encoding="utf-8"))
    assert flows["s1"][0] == {
        "table": "ipv4_lpm",
        "match": {"ipv4_dst": "10.0.0.0/24"},
        "action": "forward",
        "params": {"port": 1},
        "priority": 10,
    }


def test_migrate_runtime_refuses_to_overwrite_without_force(tmp_path):
    topology = write_topology(
        tmp_path,
        runtime={"table_entries": [{"table": "t", "action": "a"}]},
    )
    output = tmp_path / "flows.json"
    output.write_text("{}", encoding="utf-8")

    with pytest.raises(FlowError, match="output already exists"):
        migrate_runtime(topology, workdir=tmp_path)

    report = migrate_runtime(topology, workdir=tmp_path, force=True)
    assert report.output == output
    assert json.loads(output.read_text(encoding="utf-8"))["s1"][0]["table"] == "t"


def test_migrate_runtime_reports_missing_entry_fields(tmp_path):
    topology = write_topology(
        tmp_path,
        runtime={"table_entries": [{"action": "a"}]},
    )

    with pytest.raises(FlowError, match="missing table name"):
        migrate_runtime(topology, workdir=tmp_path)


def test_migrate_runtime_resolves_relative_output_under_workdir(tmp_path):
    topology = write_topology(
        tmp_path,
        runtime={"table_entries": [{"table": "t", "action": "a"}]},
    )

    report = migrate_runtime(
        topology,
        workdir=tmp_path,
        output="custom/flows.json",
    )

    assert report.output == (tmp_path / "custom" / "flows.json").resolve()
    assert report.output.is_file()


def test_migration_report_summary_lists_counts_references_and_warnings(tmp_path):
    report = MigrationReport(
        output=tmp_path / "flows.json",
        entries=2,
        switches=("s1", "s2"),
        references=("s1: target=bmv2",),
        warnings=("s2: clone_session_entries is not migrated",),
    )

    assert report.summary().splitlines() == [
        f"flows: {tmp_path / 'flows.json'}",
        "switches: 2 entries: 2",
        "reference: s1: target=bmv2",
        "warning: s2: clone_session_entries is not migrated",
    ]
