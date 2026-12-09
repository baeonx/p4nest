"""拓扑值对象与 ``topology.json`` 解析。

Responsibilities:
    - 把拓扑文件解析成不可变的 :class:`Topology`。
    - 在解析和校验阶段拒绝非法主机、交换机与链路。

Boundaries:
    - 只做结构校验，不解析 P4 程序、不分配端口。
    - 不依赖 Mininet、gRPC 或 P4Runtime。

Thread safety:
    - 值对象不可变；解析函数不共享可变状态。
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..model.errors import PathResolutionError, TopologyError

logger = logging.getLogger("p4nest.model.topology")

PathLike = str | Path
_NAME_RE = re.compile(r"^\s*$")
_SWITCH_ENDPOINT_RE = re.compile(r"^(?P<name>.+)-p(?P<port>\d+)$")
_MAC_RE = re.compile(r"^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def _require_mapping(value: Any, context: str) -> dict[str, Any]:
    """确认 ``value`` 是对象，否则抛出 ``TopologyError``。"""
    if not isinstance(value, dict):
        raise TopologyError(f"{context} must be an object, got {type(value).__name__}")
    return value


def _optional_str(value: Any, context: str) -> str | None:
    """把可选字段读成字符串，类型不符时报错。"""
    if value is None:
        return None
    if not isinstance(value, str):
        raise TopologyError(f"{context} must be a string, got {type(value).__name__}")
    return value


def _optional_int(value: Any, context: str) -> int | None:
    """把可选字段读成整数，接受十进制字符串，拒绝布尔值。"""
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
    """把主机启动命令列表解析成字符串元组。"""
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
    """把链路的延迟数字或字符串归一化为带单位的文本。"""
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
    """把链路的带宽归一化为正浮点数。"""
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
    """拓扑中的一台主机。

    Attributes:
        name: 主机名，同时是拓扑中的唯一键。
        ip: 主机接口地址，例如 ``"10.0.0.1/24"``。
        mac: 可选 MAC 地址；为 ``None`` 时由后端分配。
        commands: 主机启动后在命名空间内执行的命令。
    """

    name: str
    ip: str
    mac: str | None = None
    commands: tuple[str, ...] = ()


@dataclass(frozen=True)
class SwitchSpec:
    """拓扑中的一台交换机。

    Attributes:
        name: 交换机名，同时是拓扑中的唯一键。
        switch_type: 期望的后端类型；省略时由所选插件补全。
        p4_source: P4 源文件路径，相对拓扑文件或工作目录解析。
        program: 预编译 JSON 路径；与 ``p4_source`` 二选一。
        p4: ``program`` 的别名。
        p4info: P4Info 路径。
        bmv2_exe: 覆盖全局 BMv2 可执行文件路径。
        cpu_port: CPU 端口号；需要 packet-in/out 时由拓扑指定。
        priority_queues: BMv2 优先级队列数量，以文本保存。
        grpc_port: P4Runtime gRPC 端口；未指定时自动分配。
        thrift_port: Thrift 端口；未指定时自动分配。
        device_id: P4Runtime device ID；未指定时自动分配。
        cli_input: 启动后喂给交换机 CLI 的输入文件。
    """

    name: str
    switch_type: str | None = None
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
    """链路的一端：主机名，或 ``交换机名-p端口号``。

    Attributes:
        kind: ``"host"`` 或 ``"switch"``。
        name: 主机名或交换机名。
        port: 交换机端口号；主机端点必须为 ``None``。

    Invariants:
        - ``kind == "switch"`` 时 ``port`` 是正整数。
        - ``kind == "host"`` 时 ``port`` 是 ``None``。
    """

    kind: str
    name: str
    port: int | None = None

    @classmethod
    def parse(cls, raw: Any) -> Endpoint:
        """解析 ``host`` 或 ``switch-pN`` 形式的端点文本。

        Args:
            raw: 拓扑文件中的端点值。

        Returns:
            解析后的端点。

        Raises:
            TopologyError: 不是非空字符串，或交换机端口号非法。
        """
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
        """返回拓扑文件中的端点写法。"""
        if self.kind == "switch":
            return f"{self.name}-p{self.port}"
        return self.name


@dataclass(frozen=True)
class LinkSpec:
    """一条链路及其可选的延迟和带宽。

    Attributes:
        a: 链路一端。
        b: 链路另一端。
        latency: 归一化后的延迟文本，例如 ``"2ms"``。
        bandwidth: 可选带宽，单位由后端解释。
    """

    a: Endpoint
    b: Endpoint
    latency: str = "0ms"
    bandwidth: float | None = None

    @classmethod
    def from_raw(cls, raw: Any, index: int) -> LinkSpec:
        """把 ``[a, b, latency?, bandwidth?]`` 解析成链路。

        Args:
            raw: 拓扑文件中的一条链路。
            index: 链路在列表中的下标，仅用于错误信息。

        Returns:
            解析后的链路。

        Raises:
            TopologyError: 形状、端点、延迟或带宽非法。
        """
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
    """返回主机字段的问题列表，不抛异常。"""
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
    """返回交换机字段的问题列表，不抛异常。"""
    issues: list[str] = []
    for switch in switches.values():
        if not switch.name:
            issues.append("switch with empty name")
            continue
        if switch.switch_type is not None and not switch.switch_type.strip():
            issues.append(
                f"switch {switch.name}: switch_type must not be empty"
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
    """返回链路引用、端口冲突等问题列表，不抛异常。"""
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


def _parse_host_spec(name: str, raw: Any, *, source: Path) -> HostSpec:
    """把 ``hosts.<name>`` 的对象解析成 :class:`HostSpec`。

    Args:
        name: 主机名。
        raw: JSON 中的主机对象。
        source: 拓扑文件路径，仅用于错误信息。

    Returns:
        解析后的主机值对象。

    Raises:
        TopologyError: 字段类型不符，或 ``ip`` 缺失。
    """
    entry = _require_mapping(raw, f"{source}: hosts.{name}")
    ip = entry.get("ip")
    if not isinstance(ip, str):
        raise TopologyError(f"{source}: hosts.{name}.ip must be a string")
    return HostSpec(
        name=name,
        ip=ip.strip(),
        mac=_optional_str(entry.get("mac"), f"hosts.{name}.mac"),
        commands=_parse_commands(
            entry.get("commands"), f"hosts.{name}.commands"
        ),
    )


def _parse_switch_spec(name: str, raw: Any, *, source: Path) -> SwitchSpec:
    """把 ``switches.<name>`` 的对象解析成 :class:`SwitchSpec`。

    Args:
        name: 交换机名。
        raw: JSON 中的交换机对象。
        source: 拓扑文件路径，仅用于错误信息。

    Returns:
        解析后的交换机值对象。

    Raises:
        TopologyError: 字段类型不符，或映射结构非法。
    """
    entry = _require_mapping(raw, f"{source}: switches.{name}")
    priority_queues = entry.get("priority_queues")
    if priority_queues is not None and not isinstance(
        priority_queues, (str, int)
    ):
        raise TopologyError(
            f"{source}: switches.{name}.priority_queues "
            "must be a string or integer"
        )
    if "runtime_json" in entry:
        logger.warning(
            "%s: switches.%s.runtime_json is ignored; use "
            "'p4nest migrate-runtime' to convert it to flows.json",
            source,
            name,
        )
    return SwitchSpec(
        name=name,
        switch_type=_optional_str(
            entry.get("switch_type"), f"switches.{name}.switch_type"
        ),
        p4_source=_optional_str(
            entry.get("p4_source"), f"switches.{name}.p4_source"
        ),
        program=_optional_str(
            entry.get("program"), f"switches.{name}.program"
        ),
        p4=_optional_str(entry.get("p4"), f"switches.{name}.p4"),
        p4info=_optional_str(
            entry.get("p4info"), f"switches.{name}.p4info"
        ),
        bmv2_exe=_optional_str(
            entry.get("bmv2_exe"), f"switches.{name}.bmv2_exe"
        ),
        cpu_port=_optional_int(
            entry.get("cpu_port"), f"switches.{name}.cpu_port"
        ),
        priority_queues=(
            str(priority_queues) if priority_queues is not None else None
        ),
        grpc_port=_optional_int(
            entry.get("grpc_port"), f"switches.{name}.grpc_port"
        ),
        thrift_port=_optional_int(
            entry.get("thrift_port"), f"switches.{name}.thrift_port"
        ),
        device_id=_optional_int(
            entry.get("device_id"), f"switches.{name}.device_id"
        ),
        cli_input=_optional_str(
            entry.get("cli_input"), f"switches.{name}.cli_input"
        ),
    )


@dataclass(frozen=True)
class Topology:
    """一次实验的完整拓扑。

    Attributes:
        name: 拓扑名；缺省取文件名。
        hosts: 主机名到 :class:`HostSpec` 的只读映射。
        switches: 交换机名到 :class:`SwitchSpec` 的只读映射。
        links: 链路元组。
        source: 拓扑文件绝对路径。
        workdir: 工作目录绝对路径。

    Invariants:
        - ``hosts``、``switches``、``links`` 在构造时冻结。
        - ``source`` 与 ``workdir`` 是绝对路径。
    """

    name: str
    hosts: Mapping[str, HostSpec]
    switches: Mapping[str, SwitchSpec]
    links: tuple[LinkSpec, ...]
    source: Path
    workdir: Path

    def __post_init__(self) -> None:
        """冻结映射与元组，并把路径转成绝对路径。"""
        object.__setattr__(self, "hosts", MappingProxyType(dict(self.hosts)))
        object.__setattr__(self, "switches", MappingProxyType(dict(self.switches)))
        object.__setattr__(self, "links", tuple(self.links))
        # expanduser 支持 ~，resolve 保证后续比较与日志都是绝对路径。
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
    ) -> Topology:
        """从 ``topology.json`` 构造拓扑。

        Args:
            path: 拓扑文件路径。
            workdir: 工作目录；缺省为当前目录。
            name: 覆盖文件中的拓扑名。
            validate: 是否在解析后执行 :meth:`validate`。

        Returns:
            解析后的拓扑。

        Raises:
            PathResolutionError: 文件不存在。
            TopologyError: JSON 非法或字段类型不符。
        """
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
        # 键是主机名，值是该主机的字段对象。
        hosts_raw = _require_mapping(document.get("hosts", {}), f"{source}: hosts")
        # 键是交换机名，值是该交换机的字段对象。
        switches_raw = _require_mapping(
            document.get("switches", {}), f"{source}: switches"
        )
        # links 是列表，每项为 [端点, 端点, 可选延迟, 可选带宽]。
        links_raw = document.get("links", [])
        if not isinstance(links_raw, (list, tuple)):
            raise TopologyError(f"{source}: links must be a list")

        hosts: dict[str, HostSpec] = {}
        for host_name, host_value in hosts_raw.items():
            if not isinstance(host_name, str) or _NAME_RE.match(host_name):
                raise TopologyError(f"{source}: invalid host name {host_name!r}")
            hosts[host_name] = _parse_host_spec(
                host_name, host_value, source=source
            )

        switches: dict[str, SwitchSpec] = {}
        for switch_name, switch_value in switches_raw.items():
            if not isinstance(switch_name, str) or _NAME_RE.match(switch_name):
                raise TopologyError(f"{source}: invalid switch name {switch_name!r}")
            switches[switch_name] = _parse_switch_spec(
                switch_name, switch_value, source=source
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
        """校验主机、交换机与链路，一次性报告全部问题。

        Raises:
            TopologyError: 任一字段非法或引用不存在。
        """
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
        """返回适合打印到终端的多行拓扑摘要。"""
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
            switch_type = (
                f" type={switch.switch_type}" if switch.switch_type else ""
            )
            lines.append(f"  {switch.name}{switch_type}{source}")
        lines.append(f"links: {len(self.links)}")
        for link in self.links:
            delay = f" latency={link.latency}" if link.latency != "0ms" else ""
            bandwidth = (
                f" bandwidth={link.bandwidth}" if link.bandwidth is not None else ""
            )
            lines.append(f"  {link.a} <-> {link.b}{delay}{bandwidth}")
        return "\n".join(lines)


__all__ = [
    "Endpoint",
    "HostSpec",
    "LinkSpec",
    "SwitchSpec",
    "Topology",
]
