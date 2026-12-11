"""插件 manifest、描述符与环境插件协议。

Responsibilities:
    - 在导入插件前描述它提供什么。
    - 在边界处校验 manifest，让注册表可以信任它。
    - 定义内核获取四个端口的工厂接口。

Boundaries:
    - 只依赖契约；类型检查时依赖 model。
    - 不导入 Mininet、gRPC、P4Runtime、内核或外壳。

Thread safety:
    - manifest 与描述符是不可变值。
    - ``EnvironmentPlugin`` 实例是无状态工厂；内核每次实验新建一个。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from .diagnostics import Diagnostic
from .errors import PluginContractError
from .version import parse_contract_version

if TYPE_CHECKING:
    from p4nest.model.topology import Topology

    from .compiler import Compiler
    from .controlplane import ControlPlane
    from .dataplane import DataPlane
    from .probe import Probe


KNOWN_CAPABILITIES = frozenset(
    {
        "compiler",
        "dataplane",
        "controlplane",
        "probe",
        "interactive_cli",
        "host_exec",
        "packet_out",
        "table_read",
        "table_write",
        "action_profile",
        "qos",
        "pcap",
        "multi_switch_type",
    }
)


def _require_text(value: object, field_name: str, *, code: str = "invalid-manifest") -> str:
    """确认 ``value`` 是非空文本，否则抛出契约错误。"""
    if not isinstance(value, str) or not value.strip():
        raise PluginContractError(
            f"manifest field {field_name!r} must be a non-empty string",
            code=code,
        )
    return value


def _require_string_map(value: object, field_name: str) -> dict[str, str]:
    """复制映射，并强制键和值都是字符串。"""
    if not isinstance(value, Mapping):
        raise PluginContractError(
            f"manifest field {field_name!r} must be a mapping",
            code="invalid-manifest",
        )
    result: dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, str):
            raise PluginContractError(
                f"manifest field {field_name!r} must map strings to strings",
                code="invalid-manifest",
            )
        result[key] = item
    return result


@dataclass(frozen=True)
class PluginManifest:
    """插件是什么，以及承诺提供什么。

    Attributes:
        name: 全局唯一的插件名，例如 ``"mininet-bmv2"``。
        version: 插件包版本；格式由插件自己决定。
        contract_version: 插件构建时面向的 ``MAJOR.MINOR`` 契约代际。
        switch_types: 插件负责的非空且不重复的 ``switch_type``。
        capabilities: :data:`KNOWN_CAPABILITIES` 的子集。
        required_commands: ``doctor`` 会检查的命令；绝不自动安装。
        required_modules: ``doctor`` 会检查的 Python 模块；绝不自动安装。
        description: 人类可读摘要。
        provides: 预留给端口级插件；契约 1.0 忽略。
        requires: 预留给插件间依赖；契约 1.0 忽略。

    Invariants:
        - 集合字段在 ``__post_init__`` 中归一化为不可变或副本，调用方无法再改。
        - ``switch_types`` 不含重复项。
        - 未知能力名直接拒绝，不静默忽略。

    Raises:
        PluginContractError: 任一字段为空、格式错误、重复或声明未知能力。
    """

    name: str
    version: str
    contract_version: str
    switch_types: tuple[str, ...]
    capabilities: frozenset[str]
    required_commands: tuple[str, ...] = ()
    required_modules: tuple[str, ...] = ()
    description: str = ""
    provides: Mapping[str, str] = field(default_factory=dict)
    requires: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """校验并归一化 manifest。"""
        _require_text(self.name, "name")
        _require_text(self.version, "version")
        _require_text(self.contract_version, "contract_version")
        parse_contract_version(self.contract_version)

        try:
            switch_types = tuple(self.switch_types)
            capabilities = frozenset(self.capabilities)
            required_commands = tuple(self.required_commands)
            required_modules = tuple(self.required_modules)
        except TypeError as exc:
            raise PluginContractError(
                "switch_types, capabilities, required_commands and "
                "required_modules must be iterable",
                code="invalid-manifest",
            ) from exc

        if not switch_types:
            raise PluginContractError(
                "manifest must declare at least one switch_type",
                code="invalid-manifest",
            )
        for switch_type in switch_types:
            _require_text(switch_type, "switch_types")
        if len(set(switch_types)) != len(switch_types):
            raise PluginContractError(
                "manifest switch_types must not contain duplicates",
                code="invalid-manifest",
            )

        unknown = capabilities - KNOWN_CAPABILITIES
        if unknown:
            raise PluginContractError(
                "manifest declares unknown capabilities: " + ", ".join(sorted(unknown)),
                code="unknown-capability",
                details={"unknown": tuple(sorted(unknown))},
            )

        object.__setattr__(self, "switch_types", switch_types)
        object.__setattr__(self, "capabilities", capabilities)
        object.__setattr__(self, "required_commands", required_commands)
        object.__setattr__(self, "required_modules", required_modules)
        object.__setattr__(self, "provides", _require_string_map(self.provides, "provides"))
        object.__setattr__(self, "requires", _require_string_map(self.requires, "requires"))


@dataclass(frozen=True)
class PluginDescriptor:
    """注册表在导入插件前使用的轻量元数据。

    Attributes:
        name: 展示给用户的插件名。
        target: ``module:attribute`` 形式的导入目标。
        source: 描述符来源，例如 ``"builtin"`` 或
            ``"entry-point:dist-name"``。

    Invariants:
        - ``target`` 必须符合 ``module:attribute`` 形状。
        - 该对象不会导入目标模块。
    """

    name: str
    target: str
    source: str = "builtin"

    def __post_init__(self) -> None:
        """校验描述符字段。

        Raises:
            PluginContractError: 字段为空，或 ``target`` 不是
                ``module:attribute`` 形式。
        """
        _require_text(self.name, "name")
        _require_text(self.source, "source")
        _require_text(self.target, "target")
        module, separator, attribute = self.target.partition(":")
        if not separator or not module or not attribute:
            raise PluginContractError(
                f"plugin target {self.target!r} must look like 'module:attribute'",
                code="invalid-manifest",
            )


@runtime_checkable
class EnvironmentPlugin(Protocol):
    """一套完整环境：编译、数据面、控制面与探针。

    Responsibilities:
        - 持有后端知识（命令、协议、端口、命名空间）。
        - 为声明过的端口提供无状态工厂。
        - 校验插件选项并报告 preflight 诊断。

    Invariants:
        - ``manifest.capabilities`` 与非 None 的工厂一致。
        - 一个实例不会同时服务两个实验。
        - 重依赖只在工厂方法内部导入，不在模块导入或 ``__init__`` 时导入。

    Lifecycle:
        先读 manifest，再调用 ``validate_options`` 与 ``preflight``；
        内核决定启动后才调用工厂。

    Boundaries:
        - 不得导入 kernel、shell、flows 或运行时控制。
        - 不得写 ``run.json``，也不得决定生命周期顺序。
        - 不得泄漏后端异常类型，必须翻译为契约错误。

    Thread safety:
        不作要求；内核每次实验创建一个插件实例。
    """

    manifest: PluginManifest

    def validate_options(
        self, options: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """校验并归一化插件选项。

        Args:
            options: 配置模型给出的原始选项。

        Returns:
            填好默认值的映射；按约定视为不可变。

        Raises:
            PluginOptionError: 键未知或值非法。
        """

    def preflight(
        self, topology: Topology, options: Mapping[str, Any]
    ) -> Sequence[Diagnostic]:
        """检查命令、权限与版本，不启动任何东西。

        Args:
            topology: 即将计划的拓扑。
            options: 归一化后的插件选项。

        Returns:
            诊断序列；空序列表示环境看起来可用。
        """

    def compiler(
        self, options: Mapping[str, Any] | None = None
    ) -> Compiler | None:
        """返回编译端口；未提供时为 None。

        Args:
            options: 已经 ``validate_options`` 归一化的插件选项；
                ``None`` 表示使用插件默认值。
        """

    def dataplane(self) -> DataPlane | None:
        """返回数据面端口；未提供时为 None。"""

    def controlplane(self) -> ControlPlane | None:
        """返回控制面端口；未提供时为 None。"""

    def probe(self) -> Probe | None:
        """返回探针端口；未提供时为 None。"""


__all__ = [
    "KNOWN_CAPABILITIES",
    "EnvironmentPlugin",
    "PluginDescriptor",
    "PluginManifest",
]
