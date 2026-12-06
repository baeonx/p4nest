from __future__ import annotations

import ipaddress
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from .errors import PathResolutionError, TopologyError

logger = logging.getLogger("p4nest.topology")

PathLike = str | Path
_NAME_RE = re.compile(r"^\s*$")
_SWITCH_ENDPOINT_RE = re.compile(r"^(?P<name>.+)-p(?P<port>\d+)$")
_MAC_RE = re.compile(r"^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def _require_mapping(value: Any, context: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TopologyError(f"{context} must be an object, got {type(value).__name__}")
    return value


def _optional_str(value: Any, context: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TopologyError(f"{context} must be a string, got {type(value).__name__}")
    return value


def _optional_int(value: Any, context: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise TopologyError(f"{context} must be an integer, got bool")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text, 10)
        except ValueError as exc:
            raise TopologyError(f"{context} must be an integer, got {value!r}") from exc
    raise TopologyError(f"{context} must be an integer, got {type(value).__name__}")


def _parse_commands(value: Any, context: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise TopologyError(f"{context} must be a list of strings")
    commands: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str):
            raise TopologyError(
                f"{context}[{index}] must be a string, got {type(item).__name__}"
            )
        commands.append(item)
    return tuple(commands)


def _normalize_latency(value: Any, index: int) -> str:
    if value is None:
        return "0ms"
    if isinstance(value, bool):
        raise TopologyError(f"link {index}: latency must be a number or string")
    if isinstance(value, (int, float)):
        if value < 0:
            raise TopologyError(f"link {index}: latency must be >= 0")
        return f"{value}ms"
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return "0ms"
        return text
    raise TopologyError(f"link {index}: latency must be a number or string")


def _normalize_bandwidth(value: Any, index: int) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise TopologyError(f"link {index}: bandwidth must be a number")
    if isinstance(value, (int, float, str)):
        try:
            bandwidth = float(value)
        except ValueError as exc:
            raise TopologyError(
                f"link {index}: bandwidth must be a number, got {value!r}"
            ) from exc
        if bandwidth <= 0:
            raise TopologyError(f"link {index}: bandwidth must be > 0")
        return bandwidth
    raise TopologyError(f"link {index}: bandwidth must be a number")


@dataclass(frozen=True)
class HostSpec:
    name: str
    ip: str
    mac: str | None = None
    commands: tuple[str, ...] = ()


@dataclass(frozen=True)
class SwitchSpec:
    name: str
    switch_type: str = "bmv2"
    p4_source: str | None = None
    program: str | None = None
    p4: str | None = None
    p4info: str | None = None
    bmv2_exe: str | None = None
    cpu_port: int | None = None
    priority_queues: str | None = None
    grpc_port: int | None = None
    thrift_port: int | None = None
    device_id: int | None = None
    cli_input: str | None = None


@dataclass(frozen=True)
class Endpoint:
    kind: str
    name: str
    port: int | None = None

    @classmethod
    def parse(cls, raw: Any) -> "Endpoint":
        if not isinstance(raw, str) or _NAME_RE.match(raw):
            raise TopologyError(f"link endpoint must be a non-empty string, got {raw!r}")
        text = raw.strip()
        match = _SWITCH_ENDPOINT_RE.match(text)
        if match:
            name = match.group("name")
            port = int(match.group("port"), 10)
            if not name or port < 1:
                raise TopologyError(f"invalid switch endpoint {raw!r}")
            return cls(kind="switch", name=name, port=port)
        return cls(kind="host", name=text, port=None)

    def __str__(self) -> str:
        if self.kind == "switch":
            return f"{self.name}-p{self.port}"
        return self.name


@dataclass(frozen=True)
class LinkSpec:
    a: Endpoint
    b: Endpoint
    latency: str = "0ms"
    bandwidth: float | None = None

    @classmethod
    def from_raw(cls, raw: Any, index: int) -> "LinkSpec":
        if not isinstance(raw, (list, tuple)) or not 2 <= len(raw) <= 4:
            raise TopologyError(
                f"link {index}: expected [node1, node2, latency?, bandwidth?]"
            )
        a = Endpoint.parse(raw[0])
        b = Endpoint.parse(raw[1])
        latency = _normalize_latency(raw[2], index) if len(raw) > 2 else "0ms"
        bandwidth = _normalize_bandwidth(raw[3], index) if len(raw) > 3 else None
        return cls(a=a, b=b, latency=latency, bandwidth=bandwidth)


def _validate_hosts(hosts: Mapping[str, HostSpec]) -> list[str]:
    issues: list[str] = []
    for host in hosts.values():
        if not host.name:
            issues.append("host with empty name")
            continue
        if not host.ip:
            issues.append(f"host {host.name}: ip is required")
        else:
            try:
                ipaddress.ip_interface(host.ip)
            except ValueError as exc:
                issues.append(f"host {host.name}: invalid ip {host.ip!r} ({exc})")
        if host.mac is not None and not _MAC_RE.match(host.mac):
            issues.append(f"host {host.name}: invalid mac {host.mac!r}")
        for index, command in enumerate(host.commands):
            if not isinstance(command, str):
                issues.append(f"host {host.name}: command {index} is not a string")
    return issues


def _validate_switches(switches: Mapping[str, SwitchSpec]) -> list[str]:
    issues: list[str] = []
    for switch in switches.values():
        if not switch.name:
            issues.append("switch with empty name")
            continue
        if switch.switch_type != "bmv2":
            issues.append(
                f"switch {switch.name}: unsupported switch_type "
                f"{switch.switch_type!r} (only 'bmv2')"
            )
        if switch.cpu_port is not None and not 1 <= switch.cpu_port <= 65535:
            issues.append(f"switch {switch.name}: cpu_port out of range")
        if switch.grpc_port is not None and not 1 <= switch.grpc_port <= 65535:
            issues.append(f"switch {switch.name}: grpc_port out of range")
        if switch.thrift_port is not None and not 1 <= switch.thrift_port <= 65535:
            issues.append(f"switch {switch.name}: thrift_port out of range")
        if switch.device_id is not None and switch.device_id < 0:
            issues.append(f"switch {switch.name}: device_id must be >= 0")
        if switch.bmv2_exe is not None and not switch.bmv2_exe.strip():
            issues.append(f"switch {switch.name}: bmv2_exe must not be empty")
    return issues


def _validate_links(
    links: Sequence[LinkSpec],
    hosts: Mapping[str, HostSpec],
    switches: Mapping[str, SwitchSpec],
) -> list[str]:
    issues: list[str] = []
    used_ports: dict[str, dict[int, int]] = {}
    for index, link in enumerate(links):
        if not isinstance(link.latency, str) or not link.latency:
            issues.append(f"link {index}: latency must be a non-empty string")
        if link.bandwidth is not None and link.bandwidth <= 0:
            issues.append(f"link {index}: bandwidth must be > 0")

        for endpoint in (link.a, link.b):
            if endpoint.kind == "host":
                if endpoint.port is not None:
                    issues.append(f"link {index}: host endpoint cannot have a port")
                if endpoint.name not in hosts:
                    issues.append(
                        f"link {index}: unknown host {endpoint.name!r}"
                    )
            elif endpoint.kind == "switch":
                if endpoint.name not in switches:
                    issues.append(
                        f"link {index}: unknown switch {endpoint.name!r}"
                    )
                if endpoint.port is None:
                    issues.append(
                        f"link {index}: switch endpoint {endpoint.name!r} "
                        "must specify a port"
                    )
                elif endpoint.name in switches:
                    ports = used_ports.setdefault(endpoint.name, {})
                    if endpoint.port in ports:
                        issues.append(
                            f"switch {endpoint.name}: port {endpoint.port} "
                            f"used by links {ports[endpoint.port]} and {index}"
                        )
                    else:
                        ports[endpoint.port] = index
            else:
                issues.append(
                    f"link {index}: unknown endpoint kind {endpoint.kind!r}"
                )

        if link.a.kind == "host" and link.b.kind == "host":
            issues.append(f"link {index}: host-to-host links are not supported")
    return issues


@dataclass(frozen=True)
class Topology:
    name: str
    hosts: Mapping[str, HostSpec]
    switches: Mapping[str, SwitchSpec]
    links: tuple[LinkSpec, ...]
    source: Path
    workdir: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "hosts", MappingProxyType(dict(self.hosts)))
        object.__setattr__(self, "switches", MappingProxyType(dict(self.switches)))
        object.__setattr__(self, "links", tuple(self.links))
        # expanduser is used to allow ~ in paths, and resolve is used to get the absolute path
        object.__setattr__(self, "source", Path(self.source).expanduser().resolve())
        object.__setattr__(self, "workdir", Path(self.workdir).expanduser().resolve())

    @classmethod
    def from_file(
        cls,
        path: PathLike,
        *,
        workdir: PathLike | None = None,
        name: str | None = None,
        validate: bool = True,
    ) -> "Topology":
        raw_path = Path(path).expanduser()
        if not raw_path.exists():
            raise PathResolutionError(f"topology file does not exist: {raw_path}")
        source = raw_path.resolve()
        working_dir = (
            Path(workdir).expanduser().resolve() if workdir is not None else Path.cwd()
        )

        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise TopologyError(f"{source}: invalid JSON: {exc}") from exc

        document = _require_mapping(payload, str(source))
        topo_name = name or document.get("name") or source.stem
        if not isinstance(topo_name, str) or _NAME_RE.match(topo_name):
            raise TopologyError(f"{source}: topology name must be a non-empty string")
        # "path：host": host_spec
        hosts_raw = _require_mapping(document.get("hosts", {}), f"{source}: hosts")
        # "path：switch": switch_spec
        switches_raw = _require_mapping(
            document.get("switches", {}), f"{source}: switches"
        )
        # links_raw是一个列表，包含了所有的链路信息，每个链路信息是一个列表，包含了两个端点和可选的延迟和带宽
        links_raw = document.get("links", [])
        if not isinstance(links_raw, (list, tuple)):
            raise TopologyError(f"{source}: links must be a list")

        hosts: dict[str, HostSpec] = {}
        for host_name, host_value in hosts_raw.items():
            if not isinstance(host_name, str) or _NAME_RE.match(host_name):
                raise TopologyError(f"{source}: invalid host name {host_name!r}")
            entry = _require_mapping(host_value, f"{source}: hosts.{host_name}")
            ip = entry.get("ip")
            if not isinstance(ip, str):
                raise TopologyError(f"{source}: hosts.{host_name}.ip must be a string")
            hosts[host_name] = HostSpec(
                name=host_name,
                ip=ip.strip(),
                mac=_optional_str(entry.get("mac"), f"hosts.{host_name}.mac"),
                commands=_parse_commands(
                    entry.get("commands"), f"hosts.{host_name}.commands"
                ),
            )

        switches: dict[str, SwitchSpec] = {}
        for switch_name, switch_value in switches_raw.items():
            if not isinstance(switch_name, str) or _NAME_RE.match(switch_name):
                raise TopologyError(f"{source}: invalid switch name {switch_name!r}")
            entry = _require_mapping(
                switch_value, f"{source}: switches.{switch_name}"
            )
            priority_queues = entry.get("priority_queues")
            if priority_queues is not None and not isinstance(
                priority_queues, (str, int)
            ):
                raise TopologyError(
                    f"{source}: switches.{switch_name}.priority_queues "
                    "must be a string or integer"
                )
            if "runtime_json" in entry:
                logger.warning(
                    "%s: switches.%s.runtime_json is ignored; use "
                    "'p4nest migrate-runtime' to convert it to flows.json",
                    source,
                    switch_name,
                )
            switches[switch_name] = SwitchSpec(
                name=switch_name,
                switch_type=_optional_str(
                    entry.get("switch_type"), f"switches.{switch_name}.switch_type"
                )
                or "bmv2",
                p4_source=_optional_str(
                    entry.get("p4_source"), f"switches.{switch_name}.p4_source"
                ),
                program=_optional_str(
                    entry.get("program"), f"switches.{switch_name}.program"
                ),
                p4=_optional_str(entry.get("p4"), f"switches.{switch_name}.p4"),
                p4info=_optional_str(
                    entry.get("p4info"), f"switches.{switch_name}.p4info"
                ),
                bmv2_exe=_optional_str(
                    entry.get("bmv2_exe"), f"switches.{switch_name}.bmv2_exe"
                ),
                cpu_port=_optional_int(
                    entry.get("cpu_port"), f"switches.{switch_name}.cpu_port"
                ),
                priority_queues=(
                    str(priority_queues) if priority_queues is not None else None
                ),
                grpc_port=_optional_int(
                    entry.get("grpc_port"), f"switches.{switch_name}.grpc_port"
                ),
                thrift_port=_optional_int(
                    entry.get("thrift_port"), f"switches.{switch_name}.thrift_port"
                ),
                device_id=_optional_int(
                    entry.get("device_id"), f"switches.{switch_name}.device_id"
                ),
                cli_input=_optional_str(
                    entry.get("cli_input"), f"switches.{switch_name}.cli_input"
                ),
            )

        links = tuple(
            LinkSpec.from_raw(item, index) for index, item in enumerate(links_raw)
        )
        topology = cls(
            name=topo_name,
            hosts=hosts,
            switches=switches,
            links=links,
            source=source,
            workdir=working_dir,
        )
        if validate:
            topology.validate()
        return topology

    def validate(self) -> None:
        issues: list[str] = []

        if not self.hosts:
            issues.append("topology has no hosts")
        if not self.switches:
            issues.append("topology has no switches")

        overlap = set(self.hosts).intersection(self.switches)
        if overlap:
            issues.append(f"names used by both hosts and switches: {sorted(overlap)}")

        issues.extend(_validate_hosts(self.hosts))
        issues.extend(_validate_switches(self.switches))
        issues.extend(_validate_links(self.links, self.hosts, self.switches))

        if issues:
            details = "\n".join(f"  - {issue}" for issue in issues)
            raise TopologyError(
                f"invalid topology {self.name!r} ({self.source}):\n{details}"
            )

    def summary(self) -> str:
        lines = [
            f"topology: {self.name}",
            f"source: {self.source}",
            f"workdir: {self.workdir}",
            f"hosts: {len(self.hosts)}",
        ]
        for host in self.hosts.values():
            mac = f" mac={host.mac}" if host.mac else ""
            lines.append(f"  {host.name} ip={host.ip}{mac}")
        lines.append(f"switches: {len(self.switches)}")
        for switch in self.switches.values():
            source = f" p4_source={switch.p4_source}" if switch.p4_source else ""
            lines.append(f"  {switch.name} type={switch.switch_type}{source}")
        lines.append(f"links: {len(self.links)}")
        for link in self.links:
            delay = f" latency={link.latency}" if link.latency != "0ms" else ""
            bandwidth = (
                f" bandwidth={link.bandwidth}" if link.bandwidth is not None else ""
            )
            lines.append(f"  {link.a} <-> {link.b}{delay}{bandwidth}")
        return "\n".join(lines)
