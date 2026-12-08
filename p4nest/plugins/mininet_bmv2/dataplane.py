"""数据面适配器：把 legacy Mininet 网络包成 ``DataPlaneHandle``。

Responsibilities:
    - 用 ``build_network`` 启动网络，并把运行状态投影成 ``DataPlaneInfo``。
    - 让内核只看到契约类型，不接触 Mininet 对象。

Boundaries:
    - 不编译 P4、不安装表项；默认不写 ``run.json``，由内核统一记录。
    - 只在工厂内部导入 Mininet，模块导入保持轻量。

Thread safety:
    - 句柄跟随底层网络的生命周期；``stop`` 由内核串行调用。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ...contracts.dataplane import DataPlaneInfo, DataPlaneRequest
from ...contracts.diagnostics import Diagnostic
from ...model.plan import TopologyPlan
from ...model.runtime import ControlEndpoint, HostRuntime, SwitchRuntime

NetworkFactory = Callable[..., Any]


class MininetHandle:
    """已启动的 Mininet 网络。

    Args:
        network: ``MininetNetwork`` 实例，或测试用的等价对象。

    Invariants:
        - ``info`` 只读，且每次按当前网络状态重新投影。
        - ``stop`` 幂等，委托给底层网络。
    """

    def __init__(self, network: Any) -> None:
        """保存底层网络。"""
        self._network = network

    @property
    def state(self) -> str:
        """返回底层网络的生命周期状态。"""
        return str(self._network.state)

    @property
    def info(self) -> DataPlaneInfo:
        """返回交换机与主机的运行记录。"""
        return _info_from_network(self._network)

    @property
    def network(self) -> Any:
        """返回底层 ``MininetNetwork``，供外壳保留旧属性。"""
        return self._network

    def wait_ready(self, timeout: float) -> None:
        """等待所有交换机就绪。"""
        self._network.wait_ready(timeout)

    def serve(self) -> None:
        """阻塞运行，直到 ``stop`` 或收到信号。"""
        self._network.wait_forever()

    def cli(self) -> None:
        """进入 Mininet 交互式 CLI。"""
        self._network.net.CLI()

    def stop(self) -> None:
        """停止网络；幂等。"""
        self._network.stop()


class MininetDataPlane:
    """``DataPlane`` 端口：启动 legacy Mininet 网络。

    Args:
        network_factory: 可选的网络工厂，签名为
            ``(plan, *, flows_path, control_socket, options, write_run_json)``；
            缺省使用
            :func:`plugins.mininet_bmv2.builder.build_network`。
        write_run_json: 是否让底层网络自己写 ``run.json``；默认 ``False``，
            由内核统一记录。兼容旧路径时可显式开启。

    Invariants:
        - ``check`` 不启动任何进程。
        - ``start`` 失败时不返回句柄。
    """

    def __init__(
        self,
        network_factory: NetworkFactory | None = None,
        *,
        write_run_json: bool = False,
    ) -> None:
        """保存网络工厂与 ``run.json`` 写入开关。"""
        self._factory = network_factory
        self._write_run_json = write_run_json

    def check(self, request: DataPlaneRequest) -> tuple[Diagnostic, ...]:
        """返回环境诊断；当前不预检。"""
        return ()

    def start(self, request: DataPlaneRequest) -> MininetHandle:
        """构建并启动网络。

        Args:
            request: 计划、目录与可选 flows/control socket。

        Returns:
            已启动的网络句柄。

        Raises:
            Exception: 原样重新抛出底层网络的启动失败。
        """
        factory = self._factory or _default_network_factory
        control_socket = request.control_socket
        if control_socket is None:
            raw = request.options.get("control_socket")
            control_socket = Path(str(raw)) if raw is not None else None
        network = factory(
            request.plan,
            flows_path=request.flows_path,
            control_socket=control_socket,
            options=request.options,
            write_run_json=self._write_run_json,
        )
        network.start()
        return MininetHandle(network)


def _default_network_factory(
    plan: TopologyPlan,
    *,
    flows_path: Path | None,
    control_socket: Path | None,
    options: Mapping[str, Any],
    write_run_json: bool,
) -> Any:
    """延迟导入并调用插件内的 ``build_network``。"""
    from .builder import build_network

    return build_network(
        plan,
        flows_path=flows_path,
        control_socket=control_socket,
        options=options,
        write_run_json=write_run_json,
    )


def _info_from_network(network: Any) -> DataPlaneInfo:
    """把 ``MininetNetwork`` 的字段投影成契约 DTO。"""
    switches: dict[str, SwitchRuntime] = {}
    for name, switch in network.switches.items():
        switches[name] = SwitchRuntime(
            name=name,
            control=ControlEndpoint(
                switch=name,
                kind="p4runtime-grpc",
                address=f"127.0.0.1:{switch.grpc_port}",
                device_id=switch.device_id,
            ),
            pid=switch.process_pid,
            log_file=switch.log_file,
            console_log=switch.console_log,
            metadata={
                "switch_type": "bmv2",
                "grpc_port": switch.grpc_port,
                "thrift_port": switch.thrift_port,
            },
        )

    hosts: dict[str, HostRuntime] = {}
    log_dir = getattr(network, "log_dir", None)
    for name, host in network.hosts.items():
        hosts[name] = HostRuntime(
            name=name,
            pid=getattr(host, "pid", None),
            interface=_host_interface(host),
            log_file=(
                Path(log_dir) / "hosts" / f"{name}.log"
                if log_dir is not None
                else None
            ),
        )
    return DataPlaneInfo(switches=switches, hosts=hosts)


def _host_interface(host: Any) -> str | None:
    """返回主机默认接口名；未启动时为 ``None``。"""
    intf = host.defaultIntf()
    return intf.name if intf is not None else None


__all__ = ["MininetDataPlane", "MininetHandle"]
