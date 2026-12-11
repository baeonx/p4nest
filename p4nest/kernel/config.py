"""实验配置模型：校验公共参数，并把旧后端参数映射为插件选项。

Responsibilities:
    - 定义不可变的 ``LabConfig``。
    - 把 ``p4c``/``bmv2_exe`` 等旧参数映射为插件选项并发弃用警告。
    - 委托插件校验选项，内核不解释选项含义。

Boundaries:
    - 不解析 argparse，也不读取环境变量。
    - 不 import 插件实现；只使用 ``EnvironmentPlugin`` 协议。

Thread safety:
    - ``LabConfig`` 不可变，可跨线程共享。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..contracts.plugin import EnvironmentPlugin
from .errors import ConfigurationError

DEFAULT_PLUGIN = "mininet-bmv2"
BUILD_MODES = frozenset({"auto", "always", "never"})

@dataclass(frozen=True)
class LabConfig:
    """一次实验的后端中立配置。

    Attributes:
        plugin: 环境插件名；默认保持旧行为 ``mininet-bmv2``。
        plugin_options: 交给插件校验的原始选项。
        build: ``auto``、``always`` 或 ``never``。
        workdir: 工作区根目录。
        program: 预编译 BMv2 JSON（兼容字段）。
        p4info: 预编译 P4Info（兼容字段）。
        p4_source: 默认 P4 源文件。
        flows: 初始 ``flows.json`` 路径。
        build_dir: 构建产物目录。
        allow_external_outputs: 是否允许产物落在工作区外。
        log_dir: 运行日志目录。
        pcap_dir: 抓包目录。
        control_socket: 运行时控制 socket 路径；未启用控制服务时为 ``None``。
        quiet: 是否抑制交互输出。
        timeout: 等待就绪或控制操作的最长秒数。

    Invariants:
        - ``build`` 必须是 :data:`BUILD_MODES` 之一。
        - ``timeout`` 必须大于 0。
        - ``plugin_options`` 顶层只读。
    """

    plugin: str = DEFAULT_PLUGIN
    plugin_options: Mapping[str, Any] = field(default_factory=dict)
    build: str = "auto"
    workdir: str | Path | None = None
    program: str | Path | None = None
    p4info: str | Path | None = None
    p4_source: str | Path | None = None
    flows: str | Path | None = None
    build_dir: str | Path | None = None
    allow_external_outputs: bool = False
    log_dir: str | Path | None = None
    pcap_dir: str | Path | None = None
    control_socket: str | Path | None = None
    quiet: bool = False
    timeout: float = 30.0

    def __post_init__(self) -> None:
        """校验必填项并冻结选项映射。"""
        if not isinstance(self.plugin, str) or not self.plugin.strip():
            raise ConfigurationError("plugin must be a non-empty string")
        if self.build not in BUILD_MODES:
            raise ConfigurationError(
                f"invalid build mode {self.build!r}; expected auto, always, or never"
            )
        if not isinstance(self.timeout, (int, float)) or self.timeout <= 0:
            raise ConfigurationError("timeout must be greater than 0")
        if not isinstance(self.plugin_options, Mapping):
            raise ConfigurationError("plugin_options must be a mapping")
        object.__setattr__(
            self, "plugin_options", MappingProxyType(dict(self.plugin_options))
        )

    def with_plugin_options(self, options: Mapping[str, Any]) -> LabConfig:
        """返回替换了插件选项的新配置。

        Args:
            options: 已由插件校验的选项。

        Returns:
            新配置；原对象不变。

        Raises:
            ConfigurationError: ``options`` 不是映射。
        """
        if not isinstance(options, Mapping):
            raise ConfigurationError("plugin options must be a mapping")
        return replace(self, plugin_options=options)


def prepare_plugin_options(
    config: LabConfig, plugin: EnvironmentPlugin
) -> LabConfig:
    """调用插件 ``validate_options`` 并返回填好默认值的配置。

    Args:
        config: 原始配置。
        plugin: 提供环境插件的实例。

    Returns:
        插件选项已归一化的新配置。

    Raises:
        PluginOptionError: 插件拒绝未知键或非法值。
        ConfigurationError: 插件返回的不是映射。
    """
    validated = plugin.validate_options(config.plugin_options)
    if not isinstance(validated, Mapping):
        raise ConfigurationError("plugin validate_options() must return a mapping")
    return config.with_plugin_options(validated)
