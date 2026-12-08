"""能力协商：从实验输入推导需求，并与插件 manifest 核对。

Responsibilities:
    - 把拓扑、流表与用户请求翻译成 ``RequirementSet``。
    - 在启动前把缺失能力变成可操作诊断。
    - 提供严格的 ``ensure_capabilities`` 供内核直接失败。

Boundaries:
    - 纯内存；不读文件、不连插件、不启动资源。
    - 不认识具体后端命令，只使用契约能力名。

Thread safety:
    - 所有函数都是纯函数，无共享状态。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from ..contracts.diagnostics import Diagnostic
from ..contracts.plugin import KNOWN_CAPABILITIES, PluginManifest
from .errors import CapabilityError, UnsupportedSwitchTypeError

_ZERO_LATENCY = frozenset({"0ms", "0us", "0s", ""})


@dataclass(frozen=True)
class RequirementSet:
    """一次实验需要的能力及每条需求的来源。

    Attributes:
        reasons: 能力名到人类可读原因元组的映射。

    Invariants:
        - 键必须是 :data:`KNOWN_CAPABILITIES` 的子集。
        - 未知能力名在构造时被拒绝。
    """

    reasons: Mapping[str, tuple[str, ...]]

    def __post_init__(self) -> None:
        """校验能力名并冻结映射。"""
        if not isinstance(self.reasons, Mapping):
            raise ValueError(  # noqa: TRY004 - 值对象统一用 ValueError 表达非法输入
                "requirements must be a mapping"
            )
        frozen: dict[str, tuple[str, ...]] = {}
        for capability, reasons in self.reasons.items():
            if capability not in KNOWN_CAPABILITIES:
                raise ValueError(f"unknown capability: {capability!r}")
            frozen[capability] = tuple(str(reason) for reason in reasons)
        object.__setattr__(self, "reasons", MappingProxyType(frozen))

    @property
    def capabilities(self) -> frozenset[str]:
        """返回需要的能力集合。"""
        return frozenset(self.reasons)

    def __contains__(self, capability: object) -> bool:
        """支持 ``capability in requirements``。"""
        return capability in self.reasons

    def __iter__(self):
        """按能力名迭代。"""
        return iter(self.reasons)

    def __len__(self) -> int:
        """返回需求数量。"""
        return len(self.reasons)


class _RequirementBuilder:
    """收集能力需求及其来源。"""

    def __init__(self) -> None:
        self._reasons: dict[str, list[str]] = {}

    def need(self, capability: str, reason: str) -> None:
        """记录一条能力需求及其来源。"""
        self._reasons.setdefault(capability, []).append(reason)

    def build(self) -> RequirementSet:
        """构造不可变的 RequirementSet。"""
        return RequirementSet(
            {capability: tuple(items) for capability, items in self._reasons.items()}
        )


def _program_source(switch: Any) -> object | None:
    """返回交换机声明的 P4 源码，兼容 ``p4_source`` 与 ``p4``。"""
    return getattr(switch, "p4_source", None) or getattr(switch, "p4", None)


def _needs_controlplane(switch: Any) -> bool:
    """判断交换机是否需要控制面编程。"""
    return bool(
        _program_source(switch)
        or getattr(switch, "program", None)
        or getattr(switch, "p4info", None)
    )


def _infer_switches(
    switches: Mapping[str, Any],
    requirements: _RequirementBuilder,
) -> set[str]:
    """从交换机声明推导 compiler/controlplane/packet_out 需求。"""
    switch_types: set[str] = set()
    for name, switch in switches.items():
        switch_type = getattr(switch, "switch_type", None)
        if isinstance(switch_type, str) and switch_type:
            switch_types.add(switch_type)

        source = _program_source(switch)
        if source:
            requirements.need(
                "compiler",
                f"switch {name} needs to compile {source}",
            )
        if _needs_controlplane(switch):
            requirements.need(
                "controlplane",
                f"switch {name} needs control-plane programming",
            )
        if getattr(switch, "cpu_port", None) is not None:
            requirements.need("packet_out", f"switch {name} declares a cpu_port")
    return switch_types


def _infer_hosts(
    hosts: Mapping[str, Any],
    requirements: _RequirementBuilder,
) -> None:
    """从主机声明推导 host_exec 需求。"""
    for name, host in hosts.items():
        if getattr(host, "commands", ()):
            requirements.need("host_exec", f"host {name} declares commands")


def _infer_links(
    links: Iterable[Any],
    requirements: _RequirementBuilder,
) -> None:
    """从链路参数推导 qos 需求。"""
    for index, link in enumerate(links):
        if getattr(link, "bandwidth", None) is not None:
            requirements.need("qos", f"link {index} sets bandwidth")
        latency = getattr(link, "latency", None)
        if latency is not None and str(latency) not in _ZERO_LATENCY:
            requirements.need("qos", f"link {index} sets latency {latency}")


def _infer_flows(
    flows: Any,
    requirements: _RequirementBuilder,
) -> None:
    """从流表配置推导 controlplane/table_write/action_profile 需求。"""
    if getattr(flows, "entries", None):
        requirements.need("controlplane", "flows contain table entries")
        requirements.need("table_write", "flows contain table entries")
    if getattr(flows, "members", None) or getattr(flows, "groups", None):
        requirements.need("controlplane", "flows contain action profiles")
        requirements.need("action_profile", "flows contain action profiles")


def _infer_request_flags(
    requirements: _RequirementBuilder,
    *,
    interactive_cli: bool,
    probe: bool,
    packet_out: bool,
    table_read: bool,
) -> None:
    """从显式请求推导能力需求。"""
    if interactive_cli:
        requirements.need("interactive_cli", "interactive CLI requested")
    if probe:
        requirements.need("probe", "traffic probe requested")
        requirements.need("pcap", "traffic probe captures packets")
    if packet_out:
        requirements.need("packet_out", "packet-out requested")
    if table_read:
        requirements.need("table_read", "table reads requested")


def _infer_multi_switch_type(
    switch_types: set[str],
    requirements: _RequirementBuilder,
) -> None:
    """拓扑混用多个 switch_type 时要求 multi_switch_type。"""
    if len(switch_types) > 1:
        requirements.need(
            "multi_switch_type",
            "topology mixes " + ", ".join(sorted(switch_types)),
        )


def infer_requirements(
    topology: Any,
    flows: Any | None = None,
    *,
    interactive_cli: bool = False,
    probe: bool = False,
    packet_out: bool = False,
    table_read: bool = False,
) -> RequirementSet:
    """从实验输入推导所需能力。

    Args:
        topology: 已解析的拓扑；只读取 ``switches``/``hosts``/``links``。
        flows: 可选流表配置；只读取 ``entries``/``members``/``groups``。
        interactive_cli: 是否需要交互式网络 CLI。
        probe: 是否需要抓包/注入。
        packet_out: 是否显式请求 PacketOut。
        table_read: 是否需要读取表项。

    Returns:
        能力集合及每条需求的来源。

    Raises:
        ValueError: 生成未知能力名（表示内核规则与契约不同步）。
    """
    requirements = _RequirementBuilder()
    requirements.need("dataplane", "experiment lifecycle requires a data plane")

    switches = getattr(topology, "switches", {}) or {}
    switch_types = _infer_switches(switches, requirements)
    _infer_hosts(getattr(topology, "hosts", {}) or {}, requirements)
    _infer_links(getattr(topology, "links", ()) or (), requirements)

    if flows is not None:
        _infer_flows(flows, requirements)

    _infer_request_flags(
        requirements,
        interactive_cli=interactive_cli,
        probe=probe,
        packet_out=packet_out,
        table_read=table_read,
    )
    _infer_multi_switch_type(switch_types, requirements)
    return requirements.build()


def negotiate(
    requirements: RequirementSet, manifest: PluginManifest
) -> tuple[Diagnostic, ...]:
    """返回插件缺失能力的诊断；空元组表示满足。

    Args:
        requirements: 本次实验需要的能力。
        manifest: 插件声明的能力。

    Returns:
        每个缺失能力一条 ``error`` 诊断，按能力名排序。
    """
    missing = sorted(requirements.capabilities - manifest.capabilities)
    diagnostics: list[Diagnostic] = []
    for capability in missing:
        source_notes = "; ".join(requirements.reasons.get(capability, ("unspecified",)))
        diagnostics.append(
            Diagnostic(
                level="error",
                code="missing-capability",
                message=(
                    f"plugin {manifest.name!r} lacks capability {capability!r} "
                    f"required by {source_notes}"
                ),
                hint=(
                    "choose a plugin that declares this capability, "
                    "or disable the feature that needs it"
                ),
                source=f"plugin:{manifest.name}",
            )
        )
    return tuple(diagnostics)


def ensure_switch_types(plan: Any, manifest: PluginManifest) -> None:
    """确认计划中的 ``switch_type`` 都被插件声明。

    Args:
        plan: 已构建的拓扑计划；只读取 ``switches[*].switch_type``。
        manifest: 所选插件的 manifest。

    Raises:
        UnsupportedSwitchTypeError: 至少一个计划类型未被插件声明。
    """
    switches = getattr(plan, "switches", None)
    if not isinstance(switches, Mapping):
        return
    planned = {
        str(switch.switch_type)
        for switch in switches.values()
        if getattr(switch, "switch_type", None)
    }
    unsupported = planned - set(manifest.switch_types)
    if unsupported:
        raise UnsupportedSwitchTypeError(
            unsupported,
            manifest.switch_types,
            plugin=manifest.name,
        )


def ensure_capabilities(
    requirements: RequirementSet, manifest: PluginManifest
) -> None:
    """在启动前失败，而不是等到运行中。

    Args:
        requirements: 本次实验需要的能力。
        manifest: 插件声明的能力。

    Raises:
        CapabilityError: 至少一个能力缺失；``missing`` 按字母序保存。
    """
    missing = tuple(sorted(requirements.capabilities - manifest.capabilities))
    if not missing:
        return
    raise CapabilityError(
        f"plugin {manifest.name!r} is missing capabilities: "
        + ", ".join(missing),
        missing=missing,
    )
