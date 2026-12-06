from __future__ import annotations

import ipaddress
import struct
from dataclasses import dataclass
from typing import Any, Mapping

from .errors import TrafficError
from .header import Header


def _mac(value: str) -> bytes:
    try:
        raw = bytes.fromhex(value.replace(":", ""))
    except ValueError as exc:
        raise TrafficError(f"invalid MAC address {value!r}") from exc
    if len(raw) != 6:
        raise TrafficError(f"invalid MAC address {value!r}")
    return raw


@dataclass(frozen=True)
class Packet:
    raw: bytes

    @classmethod
    def from_bytes(cls, raw: bytes) -> "Packet":
        if not isinstance(raw, (bytes, bytearray)) or not raw:
            raise TrafficError("raw packet must be non-empty bytes")
        return cls(bytes(raw))


class _Layer:
    def encode(self) -> bytes:
        raise NotImplementedError


@dataclass
class _EthernetLayer(_Layer):
    src: str
    dst: str
    ether_type: int

    def encode(self) -> bytes:
        return _mac(self.dst) + _mac(self.src) + struct.pack("!H", self.ether_type)


@dataclass
class _IPv4Layer(_Layer):
    src: str
    dst: str
    ttl: int = 64
    protocol: int = 0
    version: int = 4
    ihl: int = 5
    tos: int = 0
    identification: int = 0
    flags: int = 0
    frag: int = 0
    total_length: int | None = None
    checksum: int | None = None

    def encode(self) -> bytes:
        src = ipaddress.IPv4Address(self.src).packed
        dst = ipaddress.IPv4Address(self.dst).packed
        total = self.total_length or 0
        checksum = self.checksum or 0
        flags_frag = ((self.flags & 0x7) << 13) | (self.frag & 0x1FFF)
        header = struct.pack(
            "!BBHHHBBH4s4s",
            ((self.version & 0xF) << 4) | (self.ihl & 0xF),
            self.tos & 0xFF,
            total & 0xFFFF,
            self.identification & 0xFFFF,
            flags_frag & 0xFFFF,
            self.ttl & 0xFF,
            self.protocol & 0xFF,
            checksum & 0xFFFF,
            src,
            dst,
        )
        return header + b"\x00" * ((self.ihl - 5) * 4)


@dataclass
class _UDPLayer(_Layer):
    sport: int
    dport: int
    length: int | None = None
    checksum: int | None = None

    def encode(self) -> bytes:
        return struct.pack(
            "!HHHH",
            self.sport & 0xFFFF,
            self.dport & 0xFFFF,
            (self.length or 0) & 0xFFFF,
            (self.checksum or 0) & 0xFFFF,
        )


@dataclass
class _TCPLayer(_Layer):
    sport: int
    dport: int
    seq: int = 0
    ack: int = 0
    data_offset: int = 5
    flags: int = 0
    window: int = 0
    checksum: int | None = None
    urgptr: int = 0

    def encode(self) -> bytes:
        offset_flags = ((self.data_offset & 0xF) << 12) | (self.flags & 0x1FF)
        return struct.pack(
            "!HHIIHHHH",
            self.sport & 0xFFFF,
            self.dport & 0xFFFF,
            self.seq & 0xFFFFFFFF,
            self.ack & 0xFFFFFFFF,
            offset_flags,
            self.window & 0xFFFF,
            (self.checksum or 0) & 0xFFFF,
            self.urgptr & 0xFFFF,
        ) + b"\x00" * ((self.data_offset - 5) * 4)


@dataclass
class _CustomLayer(_Layer):
    header: Header
    values: Mapping[str, Any]

    def encode(self) -> bytes:
        return self.header.encode(self.values)


@dataclass
class _PayloadLayer(_Layer):
    data: bytes

    def encode(self) -> bytes:
        return self.data


def _checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return (~total) & 0xFFFF


class PacketBuilder:
    def __init__(self) -> None:
        self._layers: list[_Layer] = []

    def ethernet(self, *, src: str, dst: str, ether_type: int = 0x0800) -> "PacketBuilder":
        self._layers.append(_EthernetLayer(src=src, dst=dst, ether_type=ether_type))
        return self

    def ipv4(
        self,
        *,
        src: str,
        dst: str,
        ttl: int = 64,
        protocol: int = 0,
        **fields: Any,
    ) -> "PacketBuilder":
        self._layers.append(
            _IPv4Layer(src=src, dst=dst, ttl=ttl, protocol=protocol, **fields)
        )
        return self

    def udp(
        self,
        *,
        sport: int,
        dport: int,
        length: int | None = None,
        checksum: int | None = None,
    ) -> "PacketBuilder":
        self._layers.append(
            _UDPLayer(sport=sport, dport=dport, length=length, checksum=checksum)
        )
        return self

    def tcp(
        self,
        *,
        sport: int,
        dport: int,
        seq: int = 0,
        ack: int = 0,
        flags: int = 0,
        window: int = 0,
        checksum: int | None = None,
        urgptr: int = 0,
    ) -> "PacketBuilder":
        self._layers.append(
            _TCPLayer(
                sport=sport,
                dport=dport,
                seq=seq,
                ack=ack,
                flags=flags,
                window=window,
                checksum=checksum,
                urgptr=urgptr,
            )
        )
        return self

    def add_header(self, header: Header, values: Mapping[str, Any]) -> "PacketBuilder":
        if not isinstance(header, Header):
            raise TrafficError("add_header requires a Header")
        if not isinstance(values, Mapping):
            raise TrafficError("header values must be a mapping")
        self._layers.append(_CustomLayer(header=header, values=dict(values)))
        return self

    def payload(self, data: bytes) -> "PacketBuilder":
        if not isinstance(data, (bytes, bytearray)):
            raise TrafficError("payload must be bytes")
        self._layers.append(_PayloadLayer(bytes(data)))
        return self

    def build(self) -> Packet:
        if not self._layers:
            raise TrafficError("packet has no layers")
        blobs = [layer.encode() for layer in self._layers]
        offsets: list[int] = []
        total = 0
        for blob in blobs:
            offsets.append(total)
            total += len(blob)

        for index, layer in enumerate(self._layers):
            if isinstance(layer, _IPv4Layer):
                if layer.total_length is None:
                    layer.total_length = total - offsets[index]
                if layer.checksum is None:
                    layer.checksum = 0
                    layer.checksum = _checksum(layer.encode())
                blobs[index] = layer.encode()

        ipv4 = next((layer for layer in self._layers if isinstance(layer, _IPv4Layer)), None)
        for index, layer in enumerate(self._layers):
            if not isinstance(layer, _UDPLayer):
                continue
            if layer.length is None:
                layer.length = total - offsets[index]
            if layer.checksum is None:
                layer.checksum = 0
                if ipv4 is not None:
                    udp = layer.encode()
                    pseudo = (
                        ipaddress.IPv4Address(ipv4.src).packed
                        + ipaddress.IPv4Address(ipv4.dst).packed
                        + struct.pack("!BBH", 0, 17, layer.length)
                    )
                    layer.checksum = _checksum(pseudo + udp)
            blobs[index] = layer.encode()

        for index, layer in enumerate(self._layers):
            if not isinstance(layer, _TCPLayer):
                continue
            if layer.checksum is None:
                layer.checksum = 0
                if ipv4 is not None:
                    tcp = layer.encode()
                    tcp_len = total - offsets[index]
                    pseudo = (
                        ipaddress.IPv4Address(ipv4.src).packed
                        + ipaddress.IPv4Address(ipv4.dst).packed
                        + struct.pack("!BBH", 0, 6, tcp_len)
                    )
                    layer.checksum = _checksum(pseudo + tcp)
            blobs[index] = layer.encode()

        return Packet(b"".join(blobs))
