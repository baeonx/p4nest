import json

import pytest

from p4nest.model.run import SCHEMA_VERSION, RunRecord, RunRecordError, RunStore


def record(**overrides):
    values = {
        "topology": "/tmp/topology.json",
        "topology_name": "t",
        "run_id": "run-1",
        "status": "planned",
        "plugin": "mininet-bmv2",
        "contract_version": "1.0",
        "started_at": "2026-12-07T00:00:00+00:00",
    }
    values.update(overrides)
    return RunRecord(**values)


def test_record_round_trips_through_dict():
    original = record(
        switches={
            "s1": {
                "device_id": 0,
                "control": {"kind": "p4runtime-grpc", "address": "127.0.0.1:50051"},
            }
        },
        hosts={"h1": {"pid": 123, "interface": "h1-eth0"}},
    )

    restored = RunRecord.from_dict(original.to_dict())

    assert restored == original


def test_record_defaults_match_the_run_json_schema():
    value = record()

    assert value.schema_version == SCHEMA_VERSION == 2
    assert value.switches == {}
    assert value.hosts == {}
    assert value.finished_at is None
    assert value.error is None


def test_to_dict_exposes_the_documented_schema():
    payload = record(
        workdir="/tmp",
        build_dir="/tmp/build",
        log_dir="/tmp/logs",
        pcap_dir="/tmp/pcaps",
        flows_path="/tmp/flows.json",
        control_socket="/tmp/control.sock",
        switches={"s1": {"device_id": 0}},
        hosts={"h1": {"pid": 1}},
    ).to_dict()

    assert set(payload) == {
        "schema_version",
        "plugin",
        "contract_version",
        "topology",
        "topology_name",
        "run_id",
        "status",
        "started_at",
        "finished_at",
        "workdir",
        "build_dir",
        "log_dir",
        "pcap_dir",
        "flows_path",
        "control_socket",
        "error",
        "switches",
        "hosts",
    }
    assert payload["schema_version"] == 2
    assert payload["plugin"] == "mininet-bmv2"
    assert payload["contract_version"] == "1.0"
    assert payload["switches"] == {"s1": {"device_id": 0}}
    assert payload["hosts"] == {"h1": {"pid": 1}}


def test_record_rejects_unknown_status():
    with pytest.raises(RunRecordError, match="invalid run status"):
        record(status="running")


def test_record_rejects_empty_topology():
    with pytest.raises(RunRecordError, match="topology"):
        record(topology="")


def test_switch_and_host_mappings_are_read_only():
    value = record(switches={"s1": {"device_id": 0}}, hosts={"h1": {}})

    with pytest.raises(TypeError):
        value.switches["s2"] = {}
    with pytest.raises(TypeError):
        value.hosts["h2"] = {}


def test_save_writes_json_and_leaves_no_temp_file(tmp_path):
    store = RunStore(tmp_path)

    store.save(record(status="started"))

    payload = json.loads(store.path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 2
    assert payload["status"] == "started"
    assert [path.name for path in tmp_path.iterdir()] == ["run.json"]


def test_save_replaces_an_existing_record(tmp_path):
    store = RunStore(tmp_path)
    store.save(record(status="planned"))

    store.save(record(status="stopped"))

    assert store.load().status == "stopped"
    assert json.loads(store.path.read_text(encoding="utf-8"))["status"] == "stopped"


def test_load_missing_file_raises(tmp_path):
    with pytest.raises(RunRecordError, match="cannot read"):
        RunStore(tmp_path).load()


def test_try_load_returns_none_when_missing(tmp_path):
    assert RunStore(tmp_path).try_load() is None


def test_load_corrupt_json_raises(tmp_path):
    (tmp_path / "run.json").write_text("{", encoding="utf-8")

    with pytest.raises(RunRecordError, match="invalid run.json"):
        RunStore(tmp_path).load()


def test_load_accepts_legacy_records_without_schema_version(tmp_path):
    path = tmp_path / "run.json"
    path.write_text(
        json.dumps(
            {
                "topology": "/tmp/topology.json",
                "run_id": "legacy-1",
                "status": "started",
                "extra": 1,
            }
        ),
        encoding="utf-8",
    )

    loaded = RunStore(tmp_path).load()

    assert loaded.schema_version == SCHEMA_VERSION
    assert loaded.status == "started"
    assert loaded.topology == "/tmp/topology.json"


def test_load_rejects_non_object_documents(tmp_path):
    (tmp_path / "run.json").write_text("[]", encoding="utf-8")

    with pytest.raises(RunRecordError, match="must contain an object"):
        RunStore(tmp_path).load()
