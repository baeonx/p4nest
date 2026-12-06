from __future__ import annotations

import json
import logging
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from .errors import TrafficError
from .filter import PacketFilter
from .parser import PacketParser
from .packet import Packet
from .result import CaptureResult, PacketResult, ProbeResult

logger = logging.getLogger("p4nest.traffic")


@dataclass(frozen=True)
class _HostRuntime:
    pid: int
    interface: str


@dataclass(frozen=True)
class _SwitchRuntime:
    grpc_port: int
    device_id: int


class _CaptureSession:
    def __init__(
        self,
        probe: "PacketProbe",
        host: str,
        count: int,
        timeout: float,
        bpf: str,
        probe_id: str,
        pcap_path: Path,
        log_path: Path,
    ) -> None:
        self.probe = probe
        self.host = host
        self.count = count
        self.timeout = timeout
        self.bpf = bpf
        self.probe_id = probe_id
        self.pcap_path = pcap_path
        self.log_path = log_path
        self.proc: subprocess.Popen[bytes] | None = None
        self.started_at = time.time()

    def start(self) -> None:
        runtime = self.probe._hosts[self.host]
        mnexec = shutil.which("mnexec")
        if mnexec is None:
            raise TrafficError("mnexec is required for cross-process capture")
        self.pcap_path.parent.mkdir(parents=True, exist_ok=True)
        command = [
            mnexec,
            "-a",
            str(runtime.pid),
            "tcpdump",
            "-i",
            runtime.interface,
            "-c",
            str(self.count),
            "-U",
            "-Q",
            "in",
            "-w",
            str(self.pcap_path),
        ]
        if self.bpf:
            command.append(self.bpf)
        self.proc = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        time.sleep(0.2)
        if self.proc.poll() is not None:
            error = (self.proc.stderr.read() if self.proc.stderr else b"").decode(
                "utf-8", "replace"
            )
            raise TrafficError(f"tcpdump failed to start: {error.strip()}")
        self.probe._write_event(
            self.probe_id, "started", host=self.host, pcap=str(self.pcap_path)
        )

    def finish(self, errors: Sequence[str] = ()) -> CaptureResult:
        all_errors = list(errors)
        if self.proc is not None:
            try:
                _, stderr = self.proc.communicate(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    _, stderr = self.proc.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    _, stderr = self.proc.communicate()
                all_errors.append("capture timeout")
            else:
                if self.proc.returncode not in (0, None):
                    text = (stderr or b"").decode("utf-8", "replace").strip()
                    all_errors.append(f"tcpdump exited {self.proc.returncode}: {text}")

        packets: list[PacketResult] = []
        if self.pcap_path.is_file():
            try:
                from scapy.all import rdpcap

                raw_packets = rdpcap(str(self.pcap_path))
            except Exception as exc:
                all_errors.append(f"cannot read pcap: {exc}")
                raw_packets = []
            for index, raw_packet in enumerate(raw_packets):
                try:
                    parsed = self.probe._parser.parse(bytes(raw_packet))
                except Exception as exc:
                    all_errors.append(f"packet {index} parse failed: {exc}")
                    continue
                packets.append(
                    replace(
                        parsed,
                        index=index,
                        timestamp=float(getattr(raw_packet, "time", 0.0)),
                        host=self.host,
                        interface=self.probe._hosts[self.host].interface,
                    )
                )
                self.probe._write_event(
                    self.probe_id,
                    "packet",
                    index=index,
                    received=True,
                    matched=None,
                )

        result = CaptureResult(
            received=bool(packets),
            received_count=len(packets),
            packets=tuple(packets),
            errors=tuple(all_errors),
            pcap_path=self.pcap_path if self.pcap_path.exists() else None,
            log_path=self.log_path,
        )
        return result


class PacketProbe:
    def __init__(
        self,
        *,
        hosts: Mapping[str, _HostRuntime],
        switches: Mapping[str, _SwitchRuntime],
        log_dir: Path,
        parser: PacketParser,
        lab: Any = None,
        election_id_low: int = 2,
        control_socket: str | Path | None = None,
    ) -> None:
        self._hosts = dict(hosts)
        self._switches = dict(switches)
        self._log_dir = Path(log_dir)
        self._parser = parser
        self._lab = lab
        self._election_id_low = election_id_low
        self._control_socket = Path(control_socket) if control_socket is not None else None
        self._control_client: Any = None
        self._controllers: dict[str, Any] = {}
        self._owned: set[str] = set()

    @classmethod
    def from_lab(
        cls,
        lab: Any,
        *,
        parser: PacketParser | None = None,
        election_id_low: int = 2,
    ) -> "PacketProbe":
        network = getattr(lab, "network", None)
        if network is None:
            raise TrafficError("Lab network is not started")
        hosts: dict[str, _HostRuntime] = {}
        for name, host in network.hosts.items():
            pid = getattr(host, "pid", None)
            intf = host.defaultIntf()
            if pid is None or intf is None:
                raise TrafficError(f"host {name} is not running")
            hosts[name] = _HostRuntime(pid=pid, interface=intf.name)
        switches = {
            name: _SwitchRuntime(
                grpc_port=switch.grpc_port,
                device_id=switch.device_id,
            )
            for name, switch in lab.plan.switches.items()
        }
        return cls(
            hosts=hosts,
            switches=switches,
            log_dir=lab.plan.log_dir,
            parser=parser or PacketParser(),
            lab=lab,
            election_id_low=election_id_low,
            control_socket=getattr(lab, "_control_socket", None),
        )

    @classmethod
    def from_run(
        cls,
        run_json: str | Path,
        *,
        parser: PacketParser | None = None,
        election_id_low: int = 2,
    ) -> "PacketProbe":
        path = Path(run_json)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TrafficError(f"cannot read run.json {path}: {exc}") from exc
        if data.get("status") != "started":
            raise TrafficError(f"run.json status is not started: {data.get('status')!r}")
        hosts: dict[str, _HostRuntime] = {}
        for name, host in data.get("hosts", {}).items():
            pid = host.get("pid")
            interface = host.get("interface")
            if not isinstance(pid, int) or not isinstance(interface, str):
                raise TrafficError(f"host {name} has no pid/interface in run.json")
            hosts[name] = _HostRuntime(pid=pid, interface=interface)
        switches = {
            name: _SwitchRuntime(
                grpc_port=int(switch["grpc_port"]),
                device_id=int(switch["device_id"]),
            )
            for name, switch in data.get("switches", {}).items()
        }
        return cls(
            hosts=hosts,
            switches=switches,
            log_dir=Path(data["log_dir"]),
            parser=parser or PacketParser(),
            election_id_low=election_id_low,
            control_socket=data.get("control_socket"),
        )

    def _host(self, name: str) -> _HostRuntime:
        try:
            return self._hosts[name]
        except KeyError as exc:
            raise TrafficError(f"unknown host: {name}") from exc

    def _switch(self, name: str) -> _SwitchRuntime:
        try:
            return self._switches[name]
        except KeyError as exc:
            raise TrafficError(f"unknown switch: {name}") from exc

    def _controller(self, switch: str) -> Any:
        runtime = self._switch(switch)
        controller = self._controllers.get(switch)
        if controller is not None:
            return controller
        if self._lab is not None:
            controller = self._lab.controller(switch)
            self._controllers[switch] = controller
            return controller
        from ..control import Bmv2Controller

        controller = Bmv2Controller(
            switch,
            f"127.0.0.1:{runtime.grpc_port}",
            runtime.device_id,
            request_dump=self._log_dir / switch / "requests.probe.txt",
            election_id_low=self._election_id_low,
        )
        controller.connect()
        self._controllers[switch] = controller
        self._owned.add(switch)
        return controller

    def close(self) -> None:
        client = self._control_client
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
            self._control_client = None
        for switch in list(self._owned):
            controller = self._controllers.pop(switch, None)
            if controller is not None:
                controller.disconnect()
        self._owned.clear()

    def __enter__(self) -> "PacketProbe":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _bpf(self, value: PacketFilter | str | None) -> str:
        if value is None:
            return ""
        bpf = value.to_bpf() if isinstance(value, PacketFilter) else str(value).strip()
        if not bpf:
            return ""
        tcpdump = shutil.which("tcpdump")
        if tcpdump is None:
            raise TrafficError("tcpdump is required")
        result = subprocess.run(
            [tcpdump, "-d", bpf],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        if result.returncode != 0:
            details = result.stderr.decode("utf-8", "replace").strip()
            raise TrafficError(f"invalid capture filter: {details}")
        return bpf

    def _probe_id(self) -> str:
        return f"probe-{uuid.uuid4().hex[:8]}"

    def _write_event(self, probe_id: str, event: str, **fields: Any) -> None:
        path = self._log_dir / "traffic" / f"{probe_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"probe_id": probe_id, "event": event, **fields}
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _start_capture(
        self,
        host: str,
        count: int,
        timeout: float,
        filter: PacketFilter | str | None,
        probe_id: str,
    ) -> _CaptureSession:
        if count <= 0:
            raise TrafficError("count must be greater than zero")
        self._host(host)
        bpf = self._bpf(filter)
        traffic = self._log_dir / "traffic"
        traffic.mkdir(parents=True, exist_ok=True)
        session = _CaptureSession(
            self,
            host,
            count,
            timeout,
            bpf,
            probe_id,
            traffic / f"{probe_id}.pcap",
            traffic / f"{probe_id}.jsonl",
        )
        session.start()
        return session

    def _send_from_host(self, host: str, packet: Packet, timeout: float) -> None:
        runtime = self._host(host)
        mnexec = shutil.which("mnexec")
        if mnexec is None:
            raise TrafficError("mnexec is required for host injection")
        with tempfile.NamedTemporaryFile(prefix="p4nest-packet-", delete=False) as tmp:
            tmp.write(packet.raw)
            packet_file = Path(tmp.name)
        try:
            result = subprocess.run(
                [
                    mnexec,
                    "-a",
                    str(runtime.pid),
                    sys.executable,
                    "-m",
                    "p4nest.traffic._inject",
                    runtime.interface,
                    str(packet_file),
                ],
                cwd=str(Path(__file__).resolve().parents[2]),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise TrafficError(f"host injection timed out on {host}") from exc
        finally:
            packet_file.unlink(missing_ok=True)
        if result.returncode != 0:
            details = result.stderr.decode("utf-8", "replace").strip()
            raise TrafficError(f"host injection failed on {host}: {details}")

    def _send_packetout(
        self,
        switch: str,
        packet: Packet,
        metadata: Mapping[int, bytes] | None = None,
    ) -> None:
        if self._control_socket is not None:
            from ..control import ControlClient

            if self._control_client is None:
                self._control_client = ControlClient(self._control_socket)
                self._control_client.connect()
            self._control_client.switch(switch).packet_out(
                packet.raw, metadata=dict(metadata or {})
            )
            return
        controller = self._controller(switch)
        controller.send_packet(packet.raw, metadata=metadata)

    def _matches(
        self,
        packets: Sequence[PacketResult],
        expect: Any,
        expected_count: int,
    ) -> tuple[tuple[bool, ...], bool]:
        if expect is None:
            return (), len(packets) == expected_count
        if isinstance(expect, Mapping) and all(isinstance(key, int) for key in expect):
            by_seq: dict[int, PacketResult] = {}
            for packet in packets:
                custom = packet.custom
                for fields in custom.values():
                    seq = fields.get("seq")
                    if isinstance(seq, int):
                        by_seq[seq] = packet
            matches = []
            for seq, wanted in expect.items():
                packet = by_seq.get(seq)
                matches.append(packet is not None and self._packet_matches(packet, wanted))
            return tuple(matches), len(matches) == expected_count and all(matches)
        if isinstance(expect, (list, tuple)):
            matches = []
            for index in range(expected_count):
                if index >= len(packets):
                    matches.append(False)
                else:
                    matches.append(self._packet_matches(packets[index], expect[index]))
            return tuple(matches), len(packets) == expected_count and all(matches)
        if isinstance(expect, Mapping):
            matches = tuple(self._packet_matches(packet, expect) for packet in packets)
            return matches, len(packets) == expected_count and all(matches)
        raise TrafficError("expect must be a mapping or a sequence of mappings")

    def _packet_matches(self, packet: PacketResult, expected: Mapping[str, Any]) -> bool:
        for path, wanted in expected.items():
            actual = self._value(packet, path)
            if actual != wanted:
                return False
        return True

    @staticmethod
    def _value(packet: PacketResult, path: str) -> Any:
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

    def capture(
        self,
        host: str,
        *,
        parser: PacketParser | None = None,
        count: int = 1,
        timeout: float = 2.0,
        filter: PacketFilter | str | None = None,
    ) -> CaptureResult:
        if parser is not None:
            self._parser = parser
        probe_id = self._probe_id()
        session = self._start_capture(host, count, timeout, filter, probe_id)
        result = session.finish()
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
        session: _CaptureSession,
        packets_sent: Sequence[Packet],
        expect: Any,
        timeout: float,
    ) -> ProbeResult:
        capture = session.finish()
        matches, matched = self._matches(capture.packets, expect, len(packets_sent))
        errors = list(capture.errors)
        if capture.received_count != len(packets_sent):
            errors.append(
                f"received {capture.received_count} packets, expected {len(packets_sent)}"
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
            session.probe_id,
            "finished",
            ok=result.ok,
            sent_count=len(packets_sent),
            received_count=result.received_count,
            matched_count=sum(matches),
            errors=list(result.errors),
            pcap=str(result.pcap_path) if result.pcap_path else None,
        )
        return result

    def send_from_host(self, host: str, packet: Packet, *, timeout: float = 2.0) -> None:
        self._send_from_host(host, packet, timeout)

    def send_packetout(
        self,
        switch: str,
        packet: Packet,
        *,
        metadata: Mapping[int, bytes] | None = None,
    ) -> None:
        self._send_packetout(switch, packet, metadata=metadata)

    def send_from_host_and_capture(
        self,
        send_host: str,
        packet: Packet,
        capture_host: str,
        parser: PacketParser,
        *,
        filter: PacketFilter | str | None = None,
        timeout: float = 2.0,
        expect: Any = None,
    ) -> ProbeResult:
        self._parser = parser
        probe_id = self._probe_id()
        session = self._start_capture(capture_host, 1, timeout, filter, probe_id)
        try:
            self._send_from_host(send_host, packet, timeout)
        except Exception:
            session.finish(("send failed",))
            raise
        return self._finish_probe(session, (packet,), expect, timeout)

    def send_packetout_and_capture(
        self,
        switch: str,
        packet: Packet,
        capture_host: str,
        parser: PacketParser,
        *,
        metadata: Mapping[int, bytes] | None = None,
        filter: PacketFilter | str | None = None,
        timeout: float = 2.0,
        expect: Any = None,
    ) -> ProbeResult:
        self._parser = parser
        probe_id = self._probe_id()
        session = self._start_capture(capture_host, 1, timeout, filter, probe_id)
        try:
            self._send_packetout(switch, packet, metadata=metadata)
        except Exception:
            session.finish(("send failed",))
            raise
        return self._finish_probe(session, (packet,), expect, timeout)

    def send_sequence_from_host_and_capture(
        self,
        send_host: str,
        packets: Sequence[Packet],
        capture_host: str,
        parser: PacketParser,
        *,
        filter: PacketFilter | str | None = None,
        timeout: float = 2.0,
        delay_s: float = 0.0,
        expect: Any = None,
    ) -> ProbeResult:
        self._parser = parser
        probe_id = self._probe_id()
        session = self._start_capture(capture_host, len(packets), timeout, filter, probe_id)
        try:
            for index, packet in enumerate(packets):
                if index and delay_s:
                    time.sleep(delay_s)
                self._send_from_host(send_host, packet, timeout)
        except Exception:
            session.finish(("send failed",))
            raise
        return self._finish_probe(session, packets, expect, timeout)

    def send_sequence_packetout_and_capture(
        self,
        switch: str,
        packets: Sequence[Packet],
        capture_host: str,
        parser: PacketParser,
        *,
        metadata: Mapping[int, bytes] | None = None,
        filter: PacketFilter | str | None = None,
        timeout: float = 2.0,
        delay_s: float = 0.0,
        expect: Any = None,
    ) -> ProbeResult:
        self._parser = parser
        probe_id = self._probe_id()
        session = self._start_capture(capture_host, len(packets), timeout, filter, probe_id)
        try:
            for index, packet in enumerate(packets):
                if index and delay_s:
                    time.sleep(delay_s)
                self._send_packetout(switch, packet, metadata=metadata)
        except Exception:
            session.finish(("send failed",))
            raise
        return self._finish_probe(session, packets, expect, timeout)
