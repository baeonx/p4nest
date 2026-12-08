"""内核：注册表、能力协商、配置、状态机与实验编排。

Responsibilities:
    - 把「插件名 + 配置 + 拓扑」变成一次可回滚的实验。
    - 只依赖 contracts 与 model，不 import 具体插件或外部框架。

Boundaries:
    - 不实现编译、抓包、表项编码；这些属于核心服务与插件。
    - 不解析 CLI 文本；由外壳负责。

Thread safety:
    - 注册表与配置无共享可变状态；实验内核由活动锁串行化。
"""

from __future__ import annotations

from .capabilities import (
    RequirementSet,
    ensure_capabilities,
    ensure_switch_types,
    infer_requirements,
    negotiate,
)
from .config import (
    DEFAULT_PLUGIN,
    LabConfig,
    legacy_plugin_options,
    prepare_plugin_options,
)
from .errors import (
    CapabilityError,
    ConfigurationError,
    ExperimentBusyError,
    InvalidStateTransition,
    KernelError,
    PluginConflictError,
    PluginNotFoundError,
    UnsupportedSwitchTypeError,
)
from .experiment import ExperimentKernel
from .registry import BUILTINS, PluginRegistry
from .state import ExperimentState, StateMachine, run_status

__all__ = [
    "BUILTINS",
    "DEFAULT_PLUGIN",
    "CapabilityError",
    "ConfigurationError",
    "ExperimentBusyError",
    "ExperimentKernel",
    "ExperimentState",
    "InvalidStateTransition",
    "KernelError",
    "LabConfig",
    "PluginConflictError",
    "PluginNotFoundError",
    "PluginRegistry",
    "RequirementSet",
    "StateMachine",
    "UnsupportedSwitchTypeError",
    "ensure_capabilities",
    "ensure_switch_types",
    "infer_requirements",
    "legacy_plugin_options",
    "negotiate",
    "prepare_plugin_options",
    "run_status",
]
