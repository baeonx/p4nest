"""测试报文的 Header 与 Packet 构造。

Responsibilities:
    - 定义按位宽编码/解码的自定义 Header。
    - 构造 Ethernet/IPv4/IPv6/UDP/TCP 报文并计算校验和。

Boundaries:
    - 只处理字节与 DTO；不抓包、不注入、不依赖环境后端。

Thread safety:
    - 值对象不可变；``PacketBuilder`` 每次构造独立实例。
"""

from __future__ import annotations

import ipaddress
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..model.errors import TrafficError


def _coerce_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise TrafficError(f"field {field}: value must be an unsigned integer")
    if isinstance(value, str):
        try:
            value = int(value, 0)
        except ValueError as exc:
            raise TrafficError(f"field {field}: invalid integer {value!r}") from exc
    if not isinstance(value, int) or value < 0:
        raise TrafficError(f"field {field}: value must be an unsigned integer")
    return value


@dataclass(frozen=True)
class Header:
    """按字段位宽编码的自定义报文头。

    Args:
        name: 头名称。
        fields: 字段名到位宽的映射。
        **kwargs: 以关键字给出的字段位宽；不能与 ``fields`` 同时使用。

    Invariants:
        - 字段总位宽必须是 8 的倍数。
        - 字段名非空且不重复，位宽为正整数。
    """

    name: str
    fields: tuple[tuple[str, int], ...]

    def __init__(
        self,
        name: str,
        fields: Mapping[str, int] | None = None,
        **kwargs: int,
    ) -> None:
        """校验并规范化字段定义。"""
        if not isinstance(name, str) or not name:
            raise TrafficError("header name must not be empty")
        if fields is not None and kwargs:
            raise TrafficError("use either a fields mapping or keyword widths")
        raw = dict(fields or kwargs)
        if not raw:
            raise TrafficError(f"header {name}: fields must not be empty")
        normalized: list[tuple[str, int]] = []
        seen: set[str] = set()
        for field, width in raw.items():
            if not isinstance(field, str) or not field:
                raise TrafficError(f"header {name}: field name must not be empty")
            if field in seen:
                raise TrafficError(f"header {name}: duplicate field {field}")
            if isinstance(width, bool) or not isinstance(width, int) or width <= 0:
                raise TrafficError(f"header {name}.{field}: invalid bit width")
            seen.add(field)
            normalized.append((field, width))
        total = sum(width for _, width in normalized)
        if total % 8 != 0:
            raise TrafficError(
                f"header {name}: total bit width {total} is not a multiple of 8; "
                "add an explicit padding field"
            )
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "fields", tuple(normalized))

    @property
    def bit_length(self) -> int:
        """返回字段总位宽。"""
        return sum(width for _, width in self.fields)

    @property
    def byte_length(self) -> int:
        """返回字段总字节数。"""
        return self.bit_length // 8

    def encode(self, values: Mapping[str, Any]) -> bytes:
        """把字段值编码为定长字节。

        Args:
            values: 字段名到值的映射；必须覆盖全部字段。

        Returns:
            按字段顺序拼接的大端字节。

        Raises:
            TrafficError: 字段缺失、未知或超出位宽。
        """
        widths = dict(self.fields)
        unknown = set(values).difference(widths)
        if unknown:
            raise TrafficError(
                f"header {self.name}: unknown fields {sorted(unknown)}"
            )
        missing = set(widths).difference(values)
        if missing:
            raise TrafficError(
                f"header {self.name}: missing fields {sorted(missing)}"
            )
        acc = 0
        for field, width in self.fields:
            value = _coerce_int(values[field], field)
            if value >= (1 << width):
                raise TrafficError(
                    f"header {self.name}.{field}: {value} does not fit in {width} bits"
                )
            acc = (acc << width) | value
        return acc.to_bytes(self.byte_length, "big")

    def decode(self, data: bytes) -> dict[str, int]:
        """把定长字节解码为字段值。

        Args:
            data: 与 ``byte_length`` 等长的字节。

        Returns:
            字段名到整数值的字典。

        Raises:
            TrafficError: 字节长度不匹配。
        """
        if len(data) != self.byte_length:
            raise TrafficError(
                f"header {self.name}: expected {self.byte_length} bytes, got {len(data)}"
            )
        acc = int.from_bytes(data, "big")
        result: dict[str, int] = {}
        remaining = self.bit_length
        for field, width in self.fields:
            remaining -= width
            result[field] = (acc >> remaining) & ((1 << width) - 1)
        return result

    def to_dict(self) -> dict[str, Any]:
        """返回可 JSON 化的头定义。"""
        return {
            "name": self.name,
            "fields": {field: width for field, width in self.fields},
        }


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
    def from_bytes(cls, raw: bytes) -> Packet:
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

    def ethernet(self, *, src: str, dst: str, ether_type: int = 0x0800) -> PacketBuilder:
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
    ) -> PacketBuilder:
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
    ) -> PacketBuilder:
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
    ) -> PacketBuilder:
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

    def add_header(self, header: Header, values: Mapping[str, Any]) -> PacketBuilder:
        if not isinstance(header, Header):
            raise TrafficError("add_header requires a Header")
        if not isinstance(values, Mapping):
            raise TrafficError("header values must be a mapping")
        self._layers.append(_CustomLayer(header=header, values=dict(values)))
        return self

    def payload(self, data: bytes) -> PacketBuilder:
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
