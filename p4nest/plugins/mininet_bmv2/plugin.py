"""Mininet + BMv2 环境插件：把四个端口装配成一套完整环境。

Responsibilities:
    - 声明 ``mininet-bmv2`` 的能力与所需命令。
    - 为编译器、数据面、控制面与探针提供无状态工厂。

Boundaries:
    - 不决定生命周期顺序，不写 ``run.json``。
    - 不在模块导入时加载 Mininet、gRPC 或 P4Runtime。

Thread safety:
    - 插件实例无共享可变状态；内核每次实验创建一个。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ...contracts.diagnostics import Diagnostic
from ...contracts.plugin import PluginManifest
from ...model.topology import Topology
from .compiler import P4Compiler
from .controlplane import Bmv2ControlPlane
from .dataplane import MininetDataPlane
from .options import normalize_options
from .probe import MininetProbe

MANIFEST = PluginManifest(
    name="mininet-bmv2",
    version="0.13.0",
    contract_version="1.1",
    switch_types=("bmv2",),
    capabilities=frozenset(
        {
            "compiler",
            "dataplane",
            "controlplane",
            "probe",
            "interactive_cli",
            "host_exec",
            "table_read",
            "table_write",
            "action_profile",
            "packet_out",
            "pcap",
        }
    ),
    required_commands=("p4c-bm2-ss", "simple_switch_grpc", "tcpdump", "mnexec"),
    required_modules=("mininet", "grpc", "p4"),
    description="Mininet + BMv2 环境（迁移期实现）",
)


class MininetBmv2Plugin:
    """基于 Mininet 与 BMv2 的环境插件。

    Args:
        p4c: 编译器可执行文件。
        p4c_args: 追加的编译器参数。
        timeout: 单次编译超时秒数。

    Invariants:
        - 声明过的能力都有对应端口工厂。
        - 每次调用工厂都返回新实例，插件本身不持有运行时状态。
    """

    manifest = MANIFEST

    def __init__(
        self,
        *,
        p4c: str = "p4c-bm2-ss",
        p4c_args: Sequence[str] = (),
        timeout: float = 120.0,
    ) -> None:
        """保存编译器选项。"""
        self._p4c = p4c
        self._p4c_args = tuple(p4c_args)
        self._timeout = timeout

    def validate_options(self, options: Mapping[str, Any]) -> Mapping[str, Any]:
        """校验插件选项并补全 BMv2 默认值。

        Raises:
            PluginOptionError: 出现未知键，或类型/范围非法。
        """
        return normalize_options(options)

    def preflight(
        self, topology: Topology, options: Mapping[str, Any]
    ) -> tuple[Diagnostic, ...]:
        """返回环境诊断；当前不预检。"""
        return ()

    def compiler(self) -> P4Compiler:
        """返回 BMv2 编译器端口。"""
        return P4Compiler(
            self._p4c,
            extra_args=self._p4c_args,
            timeout=self._timeout,
        )

    def dataplane(self) -> MininetDataPlane:
        """返回 Mininet 数据面端口。"""
        return MininetDataPlane()

    def controlplane(self) -> Bmv2ControlPlane:
        """返回 P4Runtime 控制面端口。"""
        return Bmv2ControlPlane()

    def probe(self) -> MininetProbe:
        """返回 Mininet 抓包与主机注入探针。"""
        return MininetProbe()


__all__ = ["MANIFEST", "MininetBmv2Plugin"]
