"""流量核心服务：抓包与注入的环境无关编排。

Responsibilities:
    - 把主机、过滤器与期望转换成 :class:`CaptureRequest`。
    - 调用 ``Probe`` 端口完成环境动作，再解析 pcap、匹配期望。
    - 把抓包事件写入运行日志目录。

Boundaries:
    - 不启动 tcpdump、不进入命名空间；这些属于插件 ``Probe``。
    - 不直接连接交换机；packet-out 通过 ``ControlChannel`` 完成。
    - 模块导入不加载 Mininet、gRPC 或 P4Runtime。

Thread safety:
    - 一个实例服务一次实验；不保证并发抓包。
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ..contracts import traffic as contract_traffic
from ..contracts.controlplane import ControlChannel
from ..contracts.probe import CaptureHandle, Probe, ProbeContext
from ..model.errors import TrafficError
from .filter import PacketFilter
from .packet import Packet
from .parser import PacketParser
from .result import CaptureResult, PacketResult, ProbeResult


def _default_pcap_reader(path: Path) -> Iterable[Any]:
    """用 scapy 读取 pcap；重依赖只在真正解析时导入。"""
    from scapy.all import rdpcap

    return rdpcap(str(path))


@dataclass
class _ActiveCapture:
    """一次已启动、尚未停止的抓包。"""

    service: TrafficService
    probe_id: str
    host: str
    handle: CaptureHandle


class TrafficService:
    """用探针端口编排抓包、注入与期望匹配。

    Args:
        probe: 环境探针端口。
        context: 运行目录、主机运行记录与插件选项。
        channels: 交换机名到控制通道的映射；packet-out 走这里。
        parser: 默认报文解析器。
        pcap_reader: pcap 读取函数；测试可注入，默认用 scapy。

    Invariants:
        - 每个抓包都会通过句柄停止。
        - 解析与匹配只依赖核心 DTO。
        - 未知主机或交换机在触碰环境前报错。
    """

    def __init__(
        self,
        probe: Probe,
        context: ProbeContext,
        *,
        channels: Mapping[str, ControlChannel] | None = None,
        parser: PacketParser | None = None,
        pcap_reader: Callable[[Path], Iterable[Any]] | None = None,
    ) -> None:
        """保存端口、上下文与可选注入点。"""
        self._probe = probe
        self._context = context
        self._channels = dict(channels or {})
        self._parser = parser or PacketParser()
        self._pcap_reader = pcap_reader or _default_pcap_reader

    @property
    def context(self) -> ProbeContext:
        """返回探针上下文。"""
        return self._context

    def close(self) -> None:
        """释放服务持有的资源；当前实例不拥有通道或抓包句柄。"""

    def _host(self, name: str) -> Any:
        """返回主机运行记录；未知主机报错。"""
        try:
            return self._context.hosts[name]
        except KeyError as exc:
            raise TrafficError(f"unknown host: {name}") from exc

    def _channel(self, switch: str) -> ControlChannel:
        """返回控制通道；未知交换机报错。"""
        try:
            return self._channels[switch]
        except KeyError as exc:
            raise TrafficError(f"unknown switch: {switch}") from exc

    def _probe_call(
        self, function: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> Any:
        """调用探针；兼容入口可在这里翻译错误类型。"""
        return function(*args, **kwargs)

    @staticmethod
    def _probe_id() -> str:
        """生成一次抓包的短标识。"""
        return f"probe-{uuid.uuid4().hex[:8]}"

    def _bpf(
        self,
        value: PacketFilter | contract_traffic.PacketFilter | str | None,
    ) -> str:
        """把过滤器归一化成 BPF 文本；空值按匹配全部处理。"""
        if value is None:
            return ""
        if isinstance(value, contract_traffic.PacketFilter):
            return value.expression
        if isinstance(value, PacketFilter):
            return value.to_bpf()
        return str(value).strip()

    def _event_path(self, probe_id: str) -> Path:
        """返回该抓包的事件日志路径。"""
        return Path(self._context.log_dir) / "traffic" / f"{probe_id}.jsonl"

    def _write_event(self, probe_id: str, event: str, **fields: Any) -> None:
        """向事件日志追加一条 JSON 记录。"""
        path = self._event_path(probe_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"probe_id": probe_id, "event": event, **fields}
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _start_capture(
        self,
        host: str,
        count: int,
        timeout: float,
        bpf: str,
        probe_id: str,
    ) -> _ActiveCapture:
        """在 ``host`` 上通过探针启动一次抓包。"""
        self._host(host)
        pcap_dir = Path(self._context.pcap_dir)
        pcap_dir.mkdir(parents=True, exist_ok=True)
        request = contract_traffic.CaptureRequest(
            host=host,
            filter=bpf or "ip or not ip",
            count=count,
            timeout=timeout,
            pcap_path=pcap_dir / f"{probe_id}.pcap",
        )
        handle = self._probe_call(
            self._probe.start_capture, self._context, request
        )
        self._write_event(
            probe_id,
            "started",
            host=host,
            pcap=str(request.pcap_path),
        )
        return _ActiveCapture(self, probe_id, host, handle)

    def _parse_pcap(
        self, path: Path | None, host: str, probe_id: str | None = None
    ) -> tuple[list[PacketResult], list[str]]:
        """解析 pcap；失败只记录错误，不中断结果汇总。"""
        if path is None or not Path(path).is_file():
            return [], []
        try:
            raw_packets = list(self._pcap_reader(Path(path)))
        except Exception as exc:  # noqa: BLE001 - 第三方 pcap 读取错误形状不固定
            return [], [f"cannot read pcap: {exc}"]

        interface = self._context.hosts[host].interface or ""
        packets: list[PacketResult] = []
        errors: list[str] = []
        for index, raw_packet in enumerate(raw_packets):
            try:
                parsed = self._parser.parse(bytes(raw_packet))
            except Exception as exc:  # noqa: BLE001 - 单包失败不应丢弃整次抓包
                errors.append(f"packet {index} parse failed: {exc}")
                continue
            packets.append(
                replace(
                    parsed,
                    index=index,
                    timestamp=float(getattr(raw_packet, "time", 0.0)),
                    host=host,
                    interface=interface,
                )
            )
            if probe_id is not None:
                self._write_event(
                    probe_id,
                    "packet",
                    index=index,
                    received=True,
                    matched=None,
                )
        return packets, errors

    def _finish_capture(
        self, active: _ActiveCapture, errors: Sequence[str] = ()
    ) -> CaptureResult:
        """停止抓包、解析 pcap 并汇总核心结果。"""
        stopped = active.handle.stop()
        pcap_path = stopped.pcap_path or active.handle.path
        packets, parse_errors = self._parse_pcap(
            pcap_path, active.host, active.probe_id
        )
        all_errors = list(errors) + list(stopped.errors) + parse_errors
        return CaptureResult(
            received=bool(packets),
            received_count=len(packets),
            packets=tuple(packets),
            errors=tuple(all_errors),
            pcap_path=pcap_path if pcap_path and pcap_path.exists() else None,
            log_path=self._event_path(active.probe_id),
        )

    def capture(
        self,
        host: str,
        *,
        parser: PacketParser | None = None,
        count: int = 1,
        timeout: float = 2.0,
        filter: PacketFilter | contract_traffic.PacketFilter | str | None = None,
    ) -> CaptureResult:
        """抓取指定数量的报文并解析。

        Args:
            host: 逻辑主机名。
            parser: 覆盖默认解析器。
            count: 抓包数量；必须大于 0。
            timeout: 抓包超时秒数。
            filter: BPF 过滤器。

        Returns:
            含解析报文、错误与 pcap 路径的结果。

        Raises:
            TrafficError: 数量非法、主机未知，或探针报告环境失败。
        """
        if count <= 0:
            raise TrafficError("count must be greater than zero")
        self._host(host)
        if parser is not None:
            self._parser = parser
        probe_id = self._probe_id()
        active = self._start_capture(
            host, count, timeout, self._bpf(filter), probe_id
        )
        result = self._finish_capture(active)
        self._write_event(
            probe_id,
            "finished",
            ok=result.received_count == count,
            sent_count=0,
            received_count=result.received_count,
            matched_count=0,
            errors=list(result.errors),
            pcap=str(result.pcap_path) if result.pcap_path else None,
        )
        return result

    def _finish_probe(
        self,
        active: _ActiveCapture,
        packets_sent: Sequence[Packet | contract_traffic.Packet],
        expect: Any,
        timeout: float,
    ) -> ProbeResult:
        """汇总发送与抓包结果，并计算期望匹配。"""
        capture = self._finish_capture(active)
        matches, matched = self._matches(
            capture.packets, expect, len(packets_sent)
        )
        errors = list(capture.errors)
        if capture.received_count != len(packets_sent):
            errors.append(
                f"received {capture.received_count} packets, "
                f"expected {len(packets_sent)}"
            )
        result = ProbeResult(
            received=capture.received,
            received_count=capture.received_count,
            packets=capture.packets,
            errors=tuple(errors),
            pcap_path=capture.pcap_path,
            log_path=capture.log_path,
            sent=tuple(packets_sent),
            matches=matches,
            ok=capture.received_count == len(packets_sent) and matched,
        )
        self._write_event(
            active.probe_id,
            "finished",
            ok=result.ok,
            sent_count=len(packets_sent),
            received_count=result.received_count,
            matched_count=sum(matches),
            errors=list(result.errors),
            pcap=str(result.pcap_path) if result.pcap_path else None,
        )
        return result

    def send_from_host(
        self,
        host: str,
        packet: Packet | contract_traffic.Packet,
        *,
        timeout: float = 2.0,
    ) -> None:
        """从主机命名空间发送一个报文。

        Raises:
            TrafficError: 主机未知。
            ProbeError: 探针无法注入。
        """
        self._host(host)
        self._probe_call(
            self._probe.send_from_host,
            self._context,
            host,
            self._contract_packet(packet),
            timeout,
        )

    def send_packetout(
        self,
        switch: str,
        packet: Packet | contract_traffic.Packet,
        *,
        metadata: Mapping[int, bytes] | None = None,
    ) -> None:
        """通过控制通道注入一个 packet-out 报文。

        Raises:
            TrafficError: 交换机未知。
            ControlPlaneError: 通道拒绝写入。
        """
        channel = self._channel(switch)
        channel.packet_out(packet.raw, dict(metadata or {}))

    @staticmethod
    def _contract_packet(
        packet: Packet | contract_traffic.Packet,
    ) -> contract_traffic.Packet:
        """把核心报文转成端口契约报文。"""
        if isinstance(packet, contract_traffic.Packet):
            return packet
        return contract_traffic.Packet(raw=packet.raw)

    def send_from_host_and_capture(
        self,
        send_host: str,
        packet: Packet | contract_traffic.Packet,
        capture_host: str,
        parser: PacketParser,
        *,
        filter: PacketFilter | contract_traffic.PacketFilter | str | None = None,
        timeout: float = 2.0,
        expect: Any = None,
    ) -> ProbeResult:
        """先启动抓包，再从主机发送一个报文并匹配结果。"""
        self._parser = parser
        probe_id = self._probe_id()
        active = self._start_capture(
            capture_host, 1, timeout, self._bpf(filter), probe_id
        )
        try:
            self.send_from_host(send_host, packet, timeout=timeout)
        except Exception:
            self._finish_capture(active, ("send failed",))
            raise
        return self._finish_probe(active, (packet,), expect, timeout)

    def send_packetout_and_capture(
        self,
        switch: str,
        packet: Packet | contract_traffic.Packet,
        capture_host: str,
        parser: PacketParser,
        *,
        metadata: Mapping[int, bytes] | None = None,
        filter: PacketFilter | contract_traffic.PacketFilter | str | None = None,
        timeout: float = 2.0,
        expect: Any = None,
    ) -> ProbeResult:
        """先启动抓包，再通过控制通道注入一个报文并匹配结果。"""
        self._parser = parser
        probe_id = self._probe_id()
        active = self._start_capture(
            capture_host, 1, timeout, self._bpf(filter), probe_id
        )
        try:
            self.send_packetout(switch, packet, metadata=metadata)
        except Exception:
            self._finish_capture(active, ("send failed",))
            raise
        return self._finish_probe(active, (packet,), expect, timeout)

    def send_sequence_from_host_and_capture(
        self,
        send_host: str,
        packets: Sequence[Packet | contract_traffic.Packet],
        capture_host: str,
        parser: PacketParser,
        *,
        filter: PacketFilter | contract_traffic.PacketFilter | str | None = None,
        timeout: float = 2.0,
        delay_s: float = 0.0,
        expect: Any = None,
    ) -> ProbeResult:
        """从主机按顺序发送多个报文，并抓取同样数量的回复。"""
        self._parser = parser
        probe_id = self._probe_id()
        active = self._start_capture(
            capture_host, len(packets), timeout, self._bpf(filter), probe_id
        )
        try:
            for index, packet in enumerate(packets):
                if index and delay_s:
                    time.sleep(delay_s)
                self.send_from_host(send_host, packet, timeout=timeout)
        except Exception:
            self._finish_capture(active, ("send failed",))
            raise
        return self._finish_probe(active, packets, expect, timeout)

    def send_sequence_packetout_and_capture(
        self,
        switch: str,
        packets: Sequence[Packet | contract_traffic.Packet],
        capture_host: str,
        parser: PacketParser,
        *,
        metadata: Mapping[int, bytes] | None = None,
        filter: PacketFilter | contract_traffic.PacketFilter | str | None = None,
        timeout: float = 2.0,
        delay_s: float = 0.0,
        expect: Any = None,
    ) -> ProbeResult:
        """通过控制通道按顺序注入多个报文，并抓取同样数量的回复。"""
        self._parser = parser
        probe_id = self._probe_id()
        active = self._start_capture(
            capture_host, len(packets), timeout, self._bpf(filter), probe_id
        )
        try:
            for index, packet in enumerate(packets):
                if index and delay_s:
                    time.sleep(delay_s)
                self.send_packetout(switch, packet, metadata=metadata)
        except Exception:
            self._finish_capture(active, ("send failed",))
            raise
        return self._finish_probe(active, packets, expect, timeout)

    def _matches(
        self,
        packets: Sequence[PacketResult],
        expect: Any,
        expected_count: int,
    ) -> tuple[tuple[bool, ...], bool]:
        """按 ``expect`` 计算逐包匹配与整体结论。"""
        if expect is None:
            return (), len(packets) == expected_count
        if isinstance(expect, Mapping) and all(
            isinstance(key, int) for key in expect
        ):
            by_seq: dict[int, PacketResult] = {}
            for packet in packets:
                for fields in packet.custom.values():
                    seq = fields.get("seq")
                    if isinstance(seq, int):
                        by_seq[seq] = packet
            matches = []
            for seq, wanted in expect.items():
                packet = by_seq.get(seq)
                matches.append(
                    packet is not None and self._packet_matches(packet, wanted)
                )
            return tuple(matches), len(matches) == expected_count and all(matches)
        if isinstance(expect, (list, tuple)):
            matches = []
            for index in range(expected_count):
                if index >= len(packets):
                    matches.append(False)
                else:
                    matches.append(
                        self._packet_matches(packets[index], expect[index])
                    )
            return tuple(matches), len(packets) == expected_count and all(matches)
        if isinstance(expect, Mapping):
            matches = tuple(
                self._packet_matches(packet, expect) for packet in packets
            )
            return matches, len(packets) == expected_count and all(matches)
        raise TrafficError("expect must be a mapping or a sequence of mappings")

    def _packet_matches(
        self, packet: PacketResult, expected: Mapping[str, Any]
    ) -> bool:
        """判断一个解析报文是否满足全部期望字段。"""
        for path, wanted in expected.items():
            if self._value(packet, path) != wanted:
                return False
        return True

    @staticmethod
    def _value(packet: PacketResult, path: str) -> Any:
        """按点分路径读取解析报文字段。"""
        parts = path.split(".")
        if parts[0] == "ttl" and len(parts) == 1:
            return packet.ttl
        if parts[0] == "ipv4" and len(parts) == 2:
            return packet.ipv4.get(parts[1])
        if parts[0] == "ipv6" and len(parts) == 2:
            return packet.ipv6.get(parts[1])
        if parts[0] == "udp" and len(parts) == 2:
            return packet.udp.get(parts[1])
        if parts[0] == "ethernet" and len(parts) == 2:
            return packet.ethernet.get(parts[1])
        if parts[0] == "custom" and len(parts) == 3:
            return packet.custom.get(parts[1], {}).get(parts[2])
        return None


__all__ = ["TrafficService"]
