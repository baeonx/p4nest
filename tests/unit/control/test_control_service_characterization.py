"""M0 characterization tests for ControlService's device/flows transaction.

These tests lock the current observable behavior before the microkernel
refactor. They describe what the service does today, including the order in
which it touches the device, flows.json and the transaction journal.
"""

from __future__ import annotations

import json

import pytest

from p4nest.control.protocol import ControlRequest
from p4nest.control.service import ControlService
from p4nest.model.errors import FlowError
from p4nest.model.table import TableEntrySpec, TableEntryView, TableUpdate


class FakeController:
    """Controller double that keeps table state in memory.

    Only the methods used by ControlService's entry path are implemented:
    ``read`` and ``write_batch``.
    """

    def __init__(self) -> None:
        self.entries: list[TableEntrySpec] = []
        self.calls: list[list[TableUpdate]] = []
        self.fail_next_write: Exception | None = None

    def read(self, table: str | None = None) -> list[TableEntryView]:
        return [
            TableEntryView(
                table=entry.table,
                match=dict(entry.match),
                action=entry.action or "",
                params=dict(entry.params),
                priority=entry.priority,
                default=entry.default_action,
                action_profile_member_id=entry.action_profile_member_id,
                action_profile_group_id=entry.action_profile_group_id,
            )
            for entry in self.entries
            if table is None or entry.table == table
        ]

    def write_batch(self, updates: list[TableUpdate]) -> None:
        self.calls.append(list(updates))
        if self.fail_next_write is not None:
            error = self.fail_next_write
            self.fail_next_write = None
            raise error
        for update in updates:
            if update.kind == "delete":
                self.entries = [
                    entry
                    for entry in self.entries
                    if entry.table != update.entry.table
                ]
            else:
                self.entries.append(update.entry)


def make_entry(table: str = "ipv4_lpm") -> dict[str, object]:
    return {
        "table": table,
        "match": {"ipv4_dst": "10.0.0.0/24"},
        "action": "forward",
        "params": {"port": 1},
        "priority": 10,
    }


def insert_request(request_id: str = "r1", switch: str = "s1") -> ControlRequest:
    return ControlRequest(
        request_id=request_id,
        op="insert",
        switch=switch,
        payload={"entry": make_entry()},
    )


def make_service(tmp_path, controller: FakeController) -> ControlService:
    return ControlService(
        {"s1": controller},
        flows_path=tmp_path / "flows.json",
        log_dir=tmp_path / "logs",
    )


def journal_files(tmp_path) -> list:
    directory = tmp_path / "logs" / "control" / "journal"
    return sorted(directory.glob("*.json")) if directory.exists() else []


def test_insert_writes_device_and_persists_flows(tmp_path):
    controller = FakeController()
    service = make_service(tmp_path, controller)

    response = service.execute(insert_request())

    assert response.ok is True
    assert response.result == {"switch": "s1", "count": 1}
    assert len(controller.calls) == 1
    assert controller.calls[0][0].kind == "insert"

    flows = json.loads((tmp_path / "flows.json").read_text(encoding="utf-8"))
    entries = flows["s1"]
    assert [entry["table"] for entry in entries] == ["ipv4_lpm"]


def test_insert_removes_journal_after_commit(tmp_path):
    service = make_service(tmp_path, FakeController())

    response = service.execute(insert_request())

    assert response.ok is True
    assert journal_files(tmp_path) == []
    assert service.recovery_required is False


def test_unknown_switch_returns_failed_response(tmp_path):
    service = make_service(tmp_path, FakeController())

    response = service.execute(insert_request(switch="missing"))

    assert response.ok is False
    assert response.error == "unknown switch: missing"


def test_write_without_flows_path_is_rejected(tmp_path):
    controller = FakeController()
    service = ControlService(
        {"s1": controller},
        flows_path=None,
        log_dir=tmp_path / "logs",
    )

    response = service.execute(insert_request())

    assert response.ok is False
    assert response.error == "flows path is not configured"
    assert controller.calls == []


def test_device_failure_leaves_flows_untouched(tmp_path):
    controller = FakeController()
    controller.fail_next_write = RuntimeError("device is down")
    service = make_service(tmp_path, controller)

    response = service.execute(insert_request())

    assert response.ok is False
    assert response.error == "device is down"
    assert (tmp_path / "flows.json").exists() is False
    assert journal_files(tmp_path) == []
    assert service.recovery_required is False


def test_flows_save_failure_rolls_device_back(tmp_path, monkeypatch):
    controller = FakeController()
    service = make_service(tmp_path, controller)

    def fail_save(config):
        raise FlowError("disk is full")

    monkeypatch.setattr(service._store, "save", fail_save)

    response = service.execute(insert_request())

    assert response.ok is False
    assert "switch s1 updated, but flows save failed" in response.error
    kinds = [call[0].kind for call in controller.calls]
    assert kinds == ["insert", "delete"]
    assert controller.entries == []
    assert journal_files(tmp_path) == []


def test_recovery_required_rejects_writes(tmp_path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "control.inflight.json").write_text("{}", encoding="utf-8")
    controller = FakeController()
    service = ControlService(
        {"s1": controller},
        flows_path=tmp_path / "flows.json",
        log_dir=log_dir,
    )

    response = service.execute(insert_request())

    assert service.recovery_required is True
    assert response.ok is False
    assert "recovery_required" in response.error
    assert controller.calls == []


def test_ping_reports_recovery_state(tmp_path):
    service = make_service(tmp_path, FakeController())

    response = service.execute(ControlRequest(request_id="p1", op="ping"))

    assert response.ok is True
    assert response.result == {"status": "ok", "recovery_required": False}


def test_submit_reuses_result_for_same_request_id(tmp_path):
    controller = FakeController()
    service = make_service(tmp_path, controller)
    service.start()
    try:
        first = service.submit(insert_request("same"))
        second = service.submit(insert_request("same"))
    finally:
        service.stop()

    assert first.ok is True
    assert second.ok is True
    assert second.result == first.result
    assert len(controller.calls) == 1


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "entry must be a mapping"),
        ({"entry": {"table": ""}}, "entry table must be a non-empty string"),
    ],
)
def test_invalid_entry_payload_returns_failed_response(tmp_path, payload, message):
    service = make_service(tmp_path, FakeController())

    response = service.execute(
        ControlRequest(request_id="bad", op="insert", switch="s1", payload=payload)
    )

    assert response.ok is False
    assert response.error == message
