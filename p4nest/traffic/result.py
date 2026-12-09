from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PacketResult:
    index: int
    timestamp: float
    host: str
    interface: str
    raw: bytes
    ethernet: Mapping[str, Any] = field(default_factory=dict)
    ipv4: Mapping[str, Any] = field(default_factory=dict)
    ipv6: Mapping[str, Any] = field(default_factory=dict)
    udp: Mapping[str, Any] = field(default_factory=dict)
    tcp: Mapping[str, Any] = field(default_factory=dict)
    custom: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    payload: bytes = b""
    layers: tuple[Mapping[str, Any], ...] = ()

    @property
    def ttl(self) -> int | None:
        value = self.ipv4.get("ttl")
        return value if isinstance(value, int) else None


@dataclass(frozen=True)
class CaptureResult:
    received: bool
    received_count: int
    packets: tuple[PacketResult, ...] = ()
    errors: tuple[str, ...] = ()
    pcap_path: Path | None = None
    log_path: Path | None = None

    @property
    def packet(self) -> PacketResult | None:
        return self.packets[0] if self.packets else None

    @property
    def ttl(self) -> int | None:
        packet = self.packet
        return packet.ttl if packet is not None else None

    @property
    def raw(self) -> bytes | None:
        packet = self.packet
        return packet.raw if packet is not None else None

    @property
    def ethernet(self) -> Mapping[str, Any]:
        packet = self.packet
        return packet.ethernet if packet is not None else {}

    @property
    def ipv4(self) -> Mapping[str, Any]:
        packet = self.packet
        return packet.ipv4 if packet is not None else {}

    @property
    def udp(self) -> Mapping[str, Any]:
        packet = self.packet
        return packet.udp if packet is not None else {}

    @property
    def custom(self) -> Mapping[str, Mapping[str, Any]]:
        packet = self.packet
        return packet.custom if packet is not None else {}

    @property
    def payload(self) -> bytes:
        packet = self.packet
        return packet.payload if packet is not None else b""


@dataclass(frozen=True)
class ProbeResult(CaptureResult):
    sent: Any = None
    matches: tuple[bool, ...] = ()
    ok: bool = False
