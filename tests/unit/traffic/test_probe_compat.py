"""旧 ``PacketProbe`` 入口：保留构造方式与错误类型。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from p4nest.contracts.errors import ProbeError
from p4nest.contracts.probe import CaptureHandle, ProbeContext
from p4nest.contracts.traffic import CaptureRequest, CaptureResult, Packet
from p4nest.traffic import (
    PacketParser,
    PacketProbe,
    TrafficError,
)
from p4nest.traffic import probe as probe_module
from p4nest.traffic import (
    service as service_module,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
ETHERNET_FRAME = bytes.fromhex("00112233445566778899aabb0800")


class FakeProbe:
    """按请求记录抓包与注入的假探针。"""

    def __init__(self) -> None:
        self.requests: list[CaptureRequest] = []
        self.error: Exception | None = None

    def check(self, context: ProbeContext) -> tuple[object, ...]:
        return ()

    def start_capture(
        self, context: ProbeContext, request: CaptureRequest
    ) -> CaptureHandle:
        if self.error is not None:
            raise self.error
        self.requests.append(request)
        assert request.pcap_path is not None
        request.pcap_path.parent.mkdir(parents=True, exist_ok=True)
        request.pcap_path.touch()
        return _Handle(request.pcap_path)

    def send_from_host(
        self, context: ProbeContext, host: str, packet: Packet, timeout: float
    ) -> None:
        if self.error is not None:
            raise self.error


class _Handle:
    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def stop(self) -> CaptureResult:
        return CaptureResult(pcap_path=self._path)


class FakeIntf:
    name = "h1-eth0"


class FakeHost:
    pid = 101

    def defaultIntf(self) -> FakeIntf:
        return FakeIntf()


class FakePlanSwitch:
    grpc_port = 50051
    device_id = 0


class FakePlan:
    def __init__(self, log_dir: Path) -> None:
        self.log_dir = log_dir
        self.switches = {"s1": FakePlanSwitch()}


class FakeNetwork:
    def __init__(self) -> None:
        self.hosts = {"h1": FakeHost()}
        self.switches = {"s1": FakePlanSwitch()}


class FakeLab:
    def __init__(self, log_dir: Path) -> None:
        self.network = FakeNetwork()
        self.plan = FakePlan(log_dir)
        self._control_socket = None


@pytest.fixture
def fake_probe(monkeypatch: pytest.MonkeyPatch) -> FakeProbe:
    probe = FakeProbe()
    monkeypatch.setattr(probe_module, "_default_probe", lambda: probe)
    monkeypatch.setattr(
        service_module, "_default_pcap_reader", lambda path: [ETHERNET_FRAME]
    )
    return probe


def test_package_export_points_to_legacy_module() -> None:
    from p4nest.traffic.probe import PacketProbe as LegacyPacketProbe

    assert PacketProbe is LegacyPacketProbe


def test_from_run_rebuilds_hosts_and_uses_probe(
    fake_probe: FakeProbe, tmp_path: Path
) -> None:
    log_dir = tmp_path / "run"
    run_json = tmp_path / "run.json"
    run_json.write_text(
        json.dumps(
            {
                "status": "started",
                "log_dir": str(log_dir),
                "control_socket": None,
                "hosts": {"h1": {"pid": 101, "interface": "h1-eth0"}},
                "switches": {"s1": {"grpc_port": 50051, "device_id": 0}},
            }
        ),
        encoding="utf-8",
    )

    packet_probe = PacketProbe.from_run(
        run_json, parser=PacketParser().ethernet()
    )
    result = packet_probe.capture("h1")

    assert fake_probe.requests[0].host == "h1"
    assert result.received_count == 1
    assert result.packets[0].interface == "h1-eth0"


def test_from_lab_reads_running_hosts(
    fake_probe: FakeProbe, tmp_path: Path
) -> None:
    packet_probe = PacketProbe.from_lab(FakeLab(tmp_path / "run"))

    packet_probe.capture("h1")

    assert fake_probe.requests[0].host == "h1"
    assert fake_probe.requests[0].pcap_path == (
        tmp_path / "run" / "traffic" / fake_probe.requests[0].pcap_path.name
    )


def test_from_run_rejects_run_that_is_not_started(tmp_path: Path) -> None:
    run_json = tmp_path / "run.json"
    run_json.write_text(json.dumps({"status": "stopped"}), encoding="utf-8")

    with pytest.raises(TrafficError, match="not started"):
        PacketProbe.from_run(run_json)


def test_probe_error_is_translated_to_traffic_error(
    fake_probe: FakeProbe, tmp_path: Path
) -> None:
    packet_probe = PacketProbe.from_lab(FakeLab(tmp_path / "run"))
    fake_probe.error = ProbeError("boom")

    with pytest.raises(TrafficError, match="boom"):
        packet_probe.send_from_host("h1", Packet(b"\x00\x01"))


def test_importing_traffic_does_not_load_backends() -> None:
    code = (
        "import sys\n"
        "import p4nest.traffic\n"
        "loaded = [m for m in ('mininet', 'grpc', 'p4') if m in sys.modules]\n"
        "assert not loaded, loaded\n"
        "assert 'p4nest.plugins.mininet_bmv2' not in sys.modules\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        check=False,
        text=True,
        cwd=REPO_ROOT,
    )

    assert result.returncode == 0, result.stdout + result.stderr
