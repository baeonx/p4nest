"""流量核心服务：用假探针验证编排、解析与匹配。

这些测试不启动 tcpdump、mnexec 或 Mininet，只固定
``TrafficService`` 与 ``Probe`` 端口之间的契约。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from p4nest.contracts.probe import CaptureHandle, ProbeContext
from p4nest.contracts.traffic import CaptureRequest, CaptureResult, Packet
from p4nest.model.runtime import HostRuntime
from p4nest.traffic import PacketFilter, PacketParser, TrafficError, TrafficService

ETHERNET_FRAME = bytes.fromhex("00112233445566778899aabb0800")


class FakeChannel:
    """记录 packet-out 调用的最小控制通道。"""

    def __init__(self) -> None:
        self.calls: list[tuple[bytes, dict[str, Any]]] = []

    def packet_out(self, payload: bytes, metadata: dict[str, Any]) -> None:
        self.calls.append((payload, dict(metadata)))


class FakeHandle:
    """返回预设抓包结果的句柄。"""

    def __init__(self, path: Path) -> None:
        self._path = path
        self.stopped = 0

    @property
    def path(self) -> Path:
        return self._path

    def stop(self) -> CaptureResult:
        self.stopped += 1
        return CaptureResult(
            pcap_path=self._path if self._path.is_file() else None,
            received_count=1,
        )


class FakeProbe:
    """记录请求并按需写入 pcap 的探针。"""

    def __init__(self) -> None:
        self.requests: list[CaptureRequest] = []
        self.handles: list[FakeHandle] = []
        self.sent: list[tuple[str, bytes, float]] = []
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
        handle = FakeHandle(request.pcap_path)
        self.handles.append(handle)
        return handle

    def send_from_host(
        self, context: ProbeContext, host: str, packet: Packet, timeout: float
    ) -> None:
        if self.error is not None:
            raise self.error
        self.sent.append((host, packet.raw, timeout))


@pytest.fixture
def context(tmp_path: Path) -> ProbeContext:
    log_dir = tmp_path / "run"
    return ProbeContext(
        run_dir=tmp_path,
        log_dir=log_dir,
        pcap_dir=log_dir / "traffic",
        hosts={
            "h1": HostRuntime(name="h1", pid=101, interface="h1-eth0"),
            "h2": HostRuntime(name="h2", pid=102, interface="h2-eth0"),
        },
        options={},
    )


def make_service(
    context: ProbeContext, *, frames: list[Any] | None = None
) -> tuple[TrafficService, FakeProbe, FakeChannel]:
    probe = FakeProbe()
    channel = FakeChannel()
    frames = [ETHERNET_FRAME] if frames is None else frames
    service = TrafficService(
        probe,
        context,
        channels={"s1": channel},
        parser=PacketParser().ethernet(),
        pcap_reader=lambda path: frames,
    )
    return service, probe, channel


def test_capture_builds_request_from_arguments(context: ProbeContext) -> None:
    service, probe, _ = make_service(context)

    service.capture("h1", count=2, timeout=3.0, filter="ip")

    request = probe.requests[0]
    assert request.host == "h1"
    assert request.count == 2
    assert request.timeout == 3.0
    assert request.filter.expression == "ip"
    assert request.pcap_path == context.pcap_dir / f"{request.pcap_path.name}"
    assert request.pcap_path.parent == context.pcap_dir


def test_capture_normalizes_filter_builder(context: ProbeContext) -> None:
    service, probe, _ = make_service(context)

    service.capture("h1", filter=PacketFilter().ipv4().udp())

    assert probe.requests[0].filter.expression == "ip and udp"


def test_capture_parses_pcap_into_core_result(context: ProbeContext) -> None:
    service, _, _ = make_service(context)

    result = service.capture("h1")

    assert result.received is True
    assert result.received_count == 1
    assert result.packets[0].raw == ETHERNET_FRAME
    assert result.packets[0].host == "h1"
    assert result.packets[0].interface == "h1-eth0"


def test_capture_writes_finished_event(context: ProbeContext) -> None:
    service, _, _ = make_service(context)

    result = service.capture("h1")

    assert result.log_path is not None
    events = [
        json.loads(line)
        for line in result.log_path.read_text(encoding="utf-8").splitlines()
    ]
    assert [event["event"] for event in events] == [
        "started",
        "packet",
        "finished",
    ]
    assert events[-1]["ok"] is True
    assert events[-1]["received_count"] == 1


def test_capture_reports_unreadable_pcap(context: ProbeContext) -> None:
    probe = FakeProbe()
    service = TrafficService(
        probe,
        context,
        pcap_reader=lambda path: (_ for _ in ()).throw(OSError("boom")),
    )

    result = service.capture("h1")

    assert result.received_count == 0
    assert any("cannot read pcap" in error for error in result.errors)


def test_capture_rejects_zero_count(context: ProbeContext) -> None:
    service, _, _ = make_service(context)

    with pytest.raises(TrafficError, match="count"):
        service.capture("h1", count=0)


def test_capture_rejects_unknown_host(context: ProbeContext) -> None:
    service, _, _ = make_service(context)

    with pytest.raises(TrafficError, match="unknown host"):
        service.capture("nope")


def test_send_from_host_delegates_to_probe(context: ProbeContext) -> None:
    service, probe, _ = make_service(context)
    packet = Packet(b"\x00\x01")

    service.send_from_host("h2", packet, timeout=1.5)

    assert probe.sent == [("h2", b"\x00\x01", 1.5)]


def test_send_packetout_uses_control_channel(context: ProbeContext) -> None:
    service, _, channel = make_service(context)
    packet = Packet(b"\x00\x01")

    service.send_packetout("s1", packet, metadata={7: b"x"})

    assert channel.calls == [(b"\x00\x01", {7: b"x"})]


def test_send_packetout_rejects_unknown_switch(context: ProbeContext) -> None:
    service, _, _ = make_service(context)

    with pytest.raises(TrafficError, match="unknown switch"):
        service.send_packetout("nope", Packet(b"\x00\x01"))


def test_send_from_host_and_capture_starts_capture_before_send(
    context: ProbeContext,
) -> None:
    service, probe, _ = make_service(context)

    result = service.send_from_host_and_capture(
        "h1",
        Packet(b"\x00\x01"),
        "h2",
        PacketParser().ethernet(),
    )

    assert probe.requests[0].host == "h2"
    assert probe.sent == [("h1", b"\x00\x01", 2.0)]
    assert result.ok is True
    assert result.received_count == 1
