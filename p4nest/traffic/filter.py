from __future__ import annotations

from .errors import TrafficError


class PacketFilter:
    def __init__(self) -> None:
        self._parts: list[str] = []

    def _add(self, part: str) -> "PacketFilter":
        if part:
            self._parts.append(part)
        return self

    def ether(
        self,
        *,
        src: str | None = None,
        dst: str | None = None,
        ether_type: int | None = None,
    ) -> "PacketFilter":
        if src:
            self._add(f"ether src {src}")
        if dst:
            self._add(f"ether dst {dst}")
        if ether_type is not None:
            self._add(f"ether proto 0x{ether_type:04x}")
        return self

    def arp(self) -> "PacketFilter":
        return self._add("arp")

    def ipv4(
        self,
        *,
        src: str | None = None,
        dst: str | None = None,
    ) -> "PacketFilter":
        self._add("ip")
        if src:
            self._add(f"src host {src}")
        if dst:
            self._add(f"dst host {dst}")
        return self

    def ipv6(
        self,
        *,
        src: str | None = None,
        dst: str | None = None,
    ) -> "PacketFilter":
        self._add("ip6")
        if src:
            self._add(f"src host {src}")
        if dst:
            self._add(f"dst host {dst}")
        return self

    def udp(
        self,
        *,
        sport: int | None = None,
        dport: int | None = None,
    ) -> "PacketFilter":
        self._add("udp")
        if sport is not None:
            self._add(f"src port {sport}")
        if dport is not None:
            self._add(f"dst port {dport}")
        return self

    def tcp(
        self,
        *,
        sport: int | None = None,
        dport: int | None = None,
    ) -> "PacketFilter":
        self._add("tcp")
        if sport is not None:
            self._add(f"src port {sport}")
        if dport is not None:
            self._add(f"dst port {dport}")
        return self

    def raw(self, expression: str) -> "PacketFilter":
        if not isinstance(expression, str) or not expression.strip():
            raise TrafficError("raw filter must not be empty")
        return self._add(expression.strip())

    def to_bpf(self) -> str:
        return " and ".join(self._parts)

    def __str__(self) -> str:
        return self.to_bpf()
