"""公开的插件契约。

本包是内核与环境插件之间唯一的共同语言。它重导出完整词汇，
让插件只从一个稳定模块导入。

Responsibilities:
    - 导出四个端口、manifest 类型、DTO、诊断与错误。
    - 通过 ``__all__`` 让契约表面可发现。

Boundaries:
    - 只导入标准库与 ``p4nest.model``。
    - 绝不导入 Mininet、gRPC、P4Runtime 或内核。

Thread safety:
    - 导入无副作用；导出的值要么不可变，要么是协议。
"""

from __future__ import annotations

from p4nest.model.runtime import ControlEndpoint, HostRuntime, SwitchRuntime

from .compiler import CompileRequest, CompileResult, Compiler, PipelineArtifacts
from .controlplane import ControlChannel, ControlPlane
from .dataplane import DataPlane, DataPlaneHandle, DataPlaneInfo, DataPlaneRequest
from .diagnostics import Diagnostic, DiagnosticLevel
from .errors import (
    CompileError,
    ContractError,
    ControlPlaneError,
    DataPlaneError,
    PluginContractError,
    PluginError,
    PluginLoadError,
    PluginOptionError,
    ProbeError,
    UnsupportedOperation,
)
from .plugin import (
    KNOWN_CAPABILITIES,
    EnvironmentPlugin,
    PluginDescriptor,
    PluginManifest,
)
from .probe import CaptureHandle, Probe, ProbeContext
from .traffic import CaptureRequest, CaptureResult, Packet, PacketFilter
from .version import CONTRACT_VERSION, ensure_contract_compatible, parse_contract_version

__all__ = [
    "CONTRACT_VERSION",
    "KNOWN_CAPABILITIES",
    "CaptureHandle",
    "CaptureRequest",
    "CaptureResult",
    "CompileError",
    "CompileRequest",
    "CompileResult",
    "Compiler",
    "ContractError",
    "ControlChannel",
    "ControlEndpoint",
    "ControlPlane",
    "ControlPlaneError",
    "DataPlane",
    "DataPlaneError",
    "DataPlaneHandle",
    "DataPlaneInfo",
    "DataPlaneRequest",
    "Diagnostic",
    "DiagnosticLevel",
    "EnvironmentPlugin",
    "HostRuntime",
    "Packet",
    "PacketFilter",
    "PipelineArtifacts",
    "PluginContractError",
    "PluginDescriptor",
    "PluginError",
    "PluginLoadError",
    "PluginManifest",
    "PluginOptionError",
    "Probe",
    "ProbeContext",
    "ProbeError",
    "SwitchRuntime",
    "UnsupportedOperation",
    "ensure_contract_compatible",
    "parse_contract_version",
]
