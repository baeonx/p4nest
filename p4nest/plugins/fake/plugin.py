"""假环境插件：用内存实现跑通内核与核心服务。

Responsibilities:
    - 声明 ``fake`` 环境的能力与端口工厂。
    - 不依赖 Mininet、BMv2、p4c、gRPC 或 P4Runtime。

Boundaries:
    - 只用于测试与迁移验证，不模拟真实数据面行为。
    - 不决定生命周期顺序，不写 ``run.json``。

Thread safety:
    - 插件实例无共享可变状态；每次实验创建一个。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...contracts.diagnostics import Diagnostic
from ...contracts.errors import PluginOptionError
from ...contracts.plugin import PluginManifest
from .compiler import FakeCompiler
from .controlplane import FakeControlPlane
from .dataplane import FakeDataPlane

MANIFEST = PluginManifest(
    name="fake",
    version="0.1.0",
    contract_version="1.1",
    switch_types=("fake",),
    capabilities=frozenset(
        {
            "compiler",
            "dataplane",
            "controlplane",
            "interactive_cli",
            "table_read",
            "table_write",
            "action_profile",
            "packet_out",
        }
    ),
    description="无外部依赖的假环境（内核与核心测试）",
)

_ALLOWED_OPTIONS = frozenset({"log_dir", "control_socket"})


class FakePlugin:
    """基于内存实现的完整假环境。

    Invariants:
        - 声明过的能力都有对应端口工厂。
        - 每次调用工厂都返回新实例。
    """

    manifest = MANIFEST

    def validate_options(
        self, options: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """校验并复制插件选项。

        Raises:
            PluginOptionError: 出现未知选项。
        """
        unknown = sorted(set(options) - _ALLOWED_OPTIONS)
        if unknown:
            raise PluginOptionError(
                "unknown fake plugin options: " + ", ".join(unknown)
            )
        return dict(options)

    def preflight(
        self, topology: object, options: Mapping[str, Any]
    ) -> tuple[Diagnostic, ...]:
        """返回环境诊断；假环境没有外部依赖。"""
        return ()

    def compiler(
        self, options: Mapping[str, Any] | None = None
    ) -> FakeCompiler:
        """返回假编译器；忽略插件选项。"""
        return FakeCompiler()

    def dataplane(self) -> FakeDataPlane:
        """返回假数据面。"""
        return FakeDataPlane()

    def controlplane(self) -> FakeControlPlane:
        """返回假控制面。"""
        return FakeControlPlane()

    def probe(self) -> None:
        """假环境暂不提供探针端口。"""
        return


def plugin() -> FakePlugin:
    """返回一个新的假环境插件实例。"""
    return FakePlugin()


__all__ = ["MANIFEST", "FakePlugin", "plugin"]
