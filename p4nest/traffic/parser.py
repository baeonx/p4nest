from __future__ import annotations

import ipaddress
import struct
from dataclasses import replace
from typing import Any

from .errors import TrafficError
from .header import Header
from .result import PacketResult


class PacketParser:
    def __init__(self) -> None:
        self._layers: list[str | Header] = []

    def ethernet(self) -> "PacketParser":
        self._layers.append("ethernet")
        return self

    def ipv4(self) -> "PacketParser":
        self._layers.append("ipv4")
        return self

    def ipv6(self) -> "PacketParser":
        self._layers.append("ipv6")
        return self

    def udp(self) -> "PacketParser":
        self._layers.append("udp")
        return self

    def tcp(self) -> "PacketParser":
        self._layers.append("tcp")
        return self

    def add_header(self, header: Header) -> "PacketParser":
        if not isinstance(header, Header):
            raise TrafficError("add_header requires a Header")
        self._layers.append(header)
        return self

    def payload(self) -> "PacketParser":
        self._layers.append("payload")
        return self

    def parse(self, raw: bytes) -> PacketResult:
        if not isinstance(raw, (bytes, bytearray)):
            raise TrafficError("raw packet must be bytes")
        data = bytes(raw)
        offset = 0
        ethernet: dict[str, Any] = {}
        ipv4: dict[str, Any] = {}
        ipv6: dict[str, Any] = {}
        udp: dict[str, Any] = {}
        tcp: dict[str, Any] = {}
        custom: dict[str, dict[str, Any]] = {}
        payload = b""
        layers: list[dict[str, Any]] = []

        for spec in self._layers:
            start = offset
            if spec == "ethernet":
                if offset + 14 > len(data):
                    raise TrafficError("packet too short for Ethernet header")
                dst, src, ether_type = struct.unpack(
                    "!6s6sH", data[offset : offset + 14]
                )
                ethernet = {
                    "dst": ":".join(f"{byte:02x}" for byte in dst),
                    "src": ":".join(f"{byte:02x}" for byte in src),
                    "type": ether_type,
                }
                offset += 14
                layers.append({"name": "ethernet", "offset": start, "length": 14, "fields": ethernet})
            elif spec == "ipv4":
                if offset + 20 > len(data):
                    raise TrafficError("packet too short for IPv4 header")
                first, tos, total, ident, flags_frag, ttl, protocol, checksum, src, dst = struct.unpack(
                    "!BBHHHBBH4s4s", data[offset : offset + 20]
                )
                version = first >> 4
                ihl = first & 0xF
                header_len = ihl * 4
                if ihl < 5 or offset + header_len > len(data):
                    raise TrafficError("invalid IPv4 IHL")
                ipv4 = {
                    "version": version,
                    "ihl": ihl,
                    "tos": tos,
                    "total_length": total,
                    "identification": ident,
                    "flags": (flags_frag >> 13) & 0x7,
                    "frag": flags_frag & 0x1FFF,
                    "ttl": ttl,
                    "protocol": protocol,
                    "checksum": checksum,
                    "src": str(ipaddress.IPv4Address(src)),
                    "dst": str(ipaddress.IPv4Address(dst)),
                }
                offset += header_len
                layers.append({"name": "ipv4", "offset": start, "length": header_len, "fields": ipv4})
            elif spec == "udp":
                if offset + 8 > len(data):
                    raise TrafficError("packet too short for UDP header")
                sport, dport, length, checksum = struct.unpack(
                    "!HHHH", data[offset : offset + 8]
                )
                udp = {
                    "sport": sport,
                    "dport": dport,
                    "length": length,
                    "checksum": checksum,
                }
                offset += 8
                layers.append({"name": "udp", "offset": start, "length": 8, "fields": udp})
            elif spec == "tcp":
                if offset + 20 > len(data):
                    raise TrafficError("packet too short for TCP header")
                sport, dport, seq, ack, offset_flags, window, checksum, urgptr = struct.unpack(
                    "!HHIIHHHH", data[offset : offset + 20]
                )
                data_offset = (offset_flags >> 12) & 0xF
                header_len = data_offset * 4
                if data_offset < 5 or offset + header_len > len(data):
                    raise TrafficError("invalid TCP data offset")
                tcp = {
                    "sport": sport,
                    "dport": dport,
                    "seq": seq,
                    "ack": ack,
                    "flags": offset_flags & 0x1FF,
                    "window": window,
                    "checksum": checksum,
                    "urgptr": urgptr,
                }
                offset += header_len
                layers.append({"name": "tcp", "offset": start, "length": header_len, "fields": tcp})
            elif isinstance(spec, Header):
                end = offset + spec.byte_length
                if end > len(data):
                    raise TrafficError(f"packet too short for header {spec.name}")
                fields = spec.decode(data[offset:end])
                if spec.name in custom:
                    raise TrafficError(f"duplicate custom header {spec.name}")
                custom[spec.name] = fields
                offset = end
                layers.append({"name": spec.name, "offset": start, "length": spec.byte_length, "fields": fields})
            elif spec == "ipv6":
                if offset + 40 > len(data):
                    raise TrafficError("packet too short for IPv6 header")
                first, payload_len, next_header, hop_limit = struct.unpack(
                    "!IHBB", data[offset : offset + 8]
                )
                src = ipaddress.IPv6Address(data[offset + 8 : offset + 24])
                dst = ipaddress.IPv6Address(data[offset + 24 : offset + 40])
                ipv6 = {
                    "version": first >> 28,
                    "payload_length": payload_len,
                    "next_header": next_header,
                    "hop_limit": hop_limit,
                    "src": str(src),
                    "dst": str(dst),
                }
                offset += 40
                layers.append({"name": "ipv6", "offset": start, "length": 40, "fields": ipv6})
            elif spec == "payload":
                payload = data[offset:]
                layers.append({
                    "name": "payload",
                    "offset": start,
                    "length": len(payload),
                    "hex": payload.hex(),
                })
                offset = len(data)
            else:
                raise TrafficError(f"unknown parser layer {spec!r}")

        if offset != len(data):
            raise TrafficError(
                f"packet has {len(data) - offset} unparsed bytes; add a payload layer"
            )

        return PacketResult(
            index=0,
            timestamp=0.0,
            host="",
            interface="",
            raw=data,
            ethernet=ethernet,
            ipv4=ipv4,
            ipv6=ipv6,
            udp=udp,
            tcp=tcp,
            custom=custom,
            payload=payload,
            layers=tuple(layers),
        )
