from __future__ import annotations

from dataclasses import FrozenInstanceError, fields
from pathlib import Path

import pytest

from p4nest.contracts.compiler import (
    CompileRequest,
    CompileResult,
    PipelineArtifacts,
)
from p4nest.contracts.dataplane import DataPlaneInfo, DataPlaneRequest
from p4nest.contracts.probe import ProbeContext
from p4nest.contracts.traffic import CaptureRequest, Packet, PacketFilter


def artifacts() -> PipelineArtifacts:
    return PipelineArtifacts(
        kind="bmv2",
        primary=Path("main.json"),
        p4info=Path("main.p4info.txt"),
        auxiliary={},
        fingerprint="abc123",
    )


def test_compile_request_is_frozen() -> None:
    request = CompileRequest(
        program="main",
        source=Path("main.p4"),
        output_dir=Path("out"),
        switch_type="bmv2",
        options={},
    )

    with pytest.raises(FrozenInstanceError):
        request.program = "other"  # type: ignore[misc]


def test_compile_result_defaults_to_no_diagnostics() -> None:
    result = CompileResult(artifacts=artifacts())

    assert result.diagnostics == ()
    assert result.compiler_version is None
    assert result.duration_s is None


def test_pipeline_artifacts_requires_primary_output() -> None:
    result = artifacts()

    assert result.primary == Path("main.json")
    assert result.p4info == Path("main.p4info.txt")


def test_data_plane_info_defaults_to_empty_metadata() -> None:
    info = DataPlaneInfo(switches={}, hosts={})

    assert info.metadata == {}


def test_data_plane_request_keeps_optional_paths() -> None:
    request = DataPlaneRequest(
        plan=object(),
        run_dir=Path("run"),
        log_dir=Path("log"),
        pcap_dir=Path("pcap"),
        flows_path=None,
        control_socket=None,
        options={},
    )

    assert request.flows_path is None
    assert request.control_socket is None


def test_probe_context_carries_hosts_not_endpoints() -> None:
    context = ProbeContext(
        run_dir=Path("run"),
        log_dir=Path("log"),
        pcap_dir=Path("pcap"),
        hosts={},
        options={},
    )

    assert context.pcap_dir == Path("pcap")
    assert context.hosts == {}
    assert [field.name for field in fields(ProbeContext)] == [
        "run_dir",
        "log_dir",
        "pcap_dir",
        "hosts",
        "options",
    ]


def test_capture_request_defaults_are_stable() -> None:
    request = CaptureRequest(host="h1", filter="ip")

    assert request.count == 1
    assert request.timeout == 2.0
    assert request.pcap_path is None


@pytest.mark.parametrize("count", [0, -1])
def test_capture_request_rejects_non_positive_count(count: int) -> None:
    with pytest.raises(ValueError):
        CaptureRequest(host="h1", filter="ip", count=count)


def test_capture_request_rejects_non_positive_timeout() -> None:
    with pytest.raises(ValueError):
        CaptureRequest(host="h1", filter="ip", timeout=0)


def test_packet_rejects_empty_bytes() -> None:
    with pytest.raises(ValueError):
        Packet(raw=b"")


def test_packet_from_bytes_round_trips() -> None:
    packet = Packet.from_bytes(b"\x00\x01")

    assert packet.raw == b"\x00\x01"


def test_packet_filter_stringifies_to_expression() -> None:
    assert str(PacketFilter("ip and udp")) == "ip and udp"
