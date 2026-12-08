"""旧 ``PacketProbe`` 兼容入口。

Responsibilities:
    - 保留 ``from_lab`` / ``from_run`` 与旧的 packet-out 回退行为。
    - 把抓包与主机注入委托给 ``TrafficService`` 与插件探针。

Boundaries:
    - 新代码应直接用 ``TrafficService`` + 环境插件的 ``Probe``。
    - 只有兼容路径允许延迟导入具体控制器。
    - 模块导入不加载 Mininet、gRPC 或 P4Runtime。

Thread safety:
    - 跟随 ``TrafficService``；一次实验一个实例。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from ..contracts.errors import ProbeError
from ..contracts.probe import Probe, ProbeContext
from ..contracts.traffic import Packet as ContractPacket
from ..model.runtime import HostRuntime
from .errors import TrafficError
from .packet import Packet
from .parser import PacketParser
from .service import TrafficService


class _SwitchRuntime:
    """旧探针用的交换机运行参数。"""

    def __init__(self, grpc_port: int, device_id: int) -> None:
        """保存 gRPC 端口与设备 ID。"""
        self.grpc_port = grpc_port
        self.device_id = device_id


def _default_probe() -> Probe:
    """延迟构造 Mininet 探针，避免核心导入插件。"""
    from ..plugins.mininet_bmv2.probe import MininetProbe

    return MininetProbe()


class PacketProbe(TrafficService):
    """兼容旧 API 的抓包与注入入口。

    Args:
        hosts: 主机名到运行记录的映射。
        switches: 交换机名到旧运行参数的映射。
        log_dir: 运行日志目录；pcap 写入其 ``traffic`` 子目录。
        parser: 默认报文解析器。
        lab: 旧 ``Lab`` 对象；提供已连接控制器时优先使用。
        election_id_low: 兼容参数；新探针不使用。
        control_socket: 运行时控制 socket。
        probe: 显式探针；测试或新调用方可注入。

    Invariants:
        - 公开方法与旧实现同名同参。
        - 后端 ``ProbeError`` 翻译成 :class:`TrafficError`。
    """

    def __init__(
        self,
        *,
        hosts: Mapping[str, HostRuntime],
        switches: Mapping[str, _SwitchRuntime],
        log_dir: Path,
        parser: PacketParser,
        lab: Any = None,
        election_id_low: int = 2,
        control_socket: str | Path | None = None,
        probe: Probe | None = None,
    ) -> None:
        """保存旧字段，并构造内部流量服务。"""
        self._switches = dict(switches)
        self._lab = lab
        self._election_id_low = election_id_low
        self._control_socket = (
            Path(control_socket) if control_socket is not None else None
        )
        self._control_client: Any = None
        self._controllers: dict[str, Any] = {}
        self._owned: set[str] = set()
        log_path = Path(log_dir)
        context = ProbeContext(
            run_dir=log_path,
            log_dir=log_path,
            pcap_dir=log_path / "traffic",
            hosts=dict(hosts),
            options={},
        )
        super().__init__(
            probe or _default_probe(),
            context,
            parser=parser,
        )

    @classmethod
    def from_lab(
        cls,
        lab: Any,
        *,
        parser: PacketParser | None = None,
        election_id_low: int = 2,
    ) -> PacketProbe:
        """从已启动的 ``Lab`` 重建主机与交换机运行记录。"""
        network = getattr(lab, "network", None)
        if network is None:
            raise TrafficError("Lab network is not started")
        hosts: dict[str, HostRuntime] = {}
        for name, host in network.hosts.items():
            pid = getattr(host, "pid", None)
            intf = host.defaultIntf()
            if pid is None or intf is None:
                raise TrafficError(f"host {name} is not running")
            hosts[name] = HostRuntime(name=name, pid=pid, interface=intf.name)
        switches = {
            name: _SwitchRuntime(
                grpc_port=switch.grpc_port,
                device_id=switch.device_id,
            )
            for name, switch in lab.plan.switches.items()
        }
        return cls(
            hosts=hosts,
            switches=switches,
            log_dir=lab.plan.log_dir,
            parser=parser or PacketParser(),
            lab=lab,
            election_id_low=election_id_low,
            control_socket=getattr(lab, "_control_socket", None),
        )

    @classmethod
    def from_run(
        cls,
        run_json: str | Path,
        *,
        parser: PacketParser | None = None,
        election_id_low: int = 2,
    ) -> PacketProbe:
        """从 ``run.json`` 重建主机与交换机运行记录。"""
        path = Path(run_json)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TrafficError(f"cannot read run.json {path}: {exc}") from exc
        if data.get("status") != "started":
            raise TrafficError(
                f"run.json status is not started: {data.get('status')!r}"
            )
        hosts: dict[str, HostRuntime] = {}
        for name, host in data.get("hosts", {}).items():
            pid = host.get("pid")
            interface = host.get("interface")
            if not isinstance(pid, int) or not isinstance(interface, str):
                raise TrafficError(f"host {name} has no pid/interface in run.json")
            hosts[name] = HostRuntime(name=name, pid=pid, interface=interface)
        switches = {
            name: _SwitchRuntime(
                grpc_port=int(switch["grpc_port"]),
                device_id=int(switch["device_id"]),
            )
            for name, switch in data.get("switches", {}).items()
        }
        log_dir = Path(data["log_dir"])
        return cls(
            hosts=hosts,
            switches=switches,
            log_dir=log_dir,
            parser=parser or PacketParser(),
            election_id_low=election_id_low,
            control_socket=data.get("control_socket"),
        )

    def _probe_call(self, function: Any, *args: Any, **kwargs: Any) -> Any:
        """调用探针，并把契约错误翻译成旧的 ``TrafficError``。"""
        try:
            return function(*args, **kwargs)
        except ProbeError as exc:
            raise TrafficError(str(exc)) from exc

    def _switch(self, name: str) -> _SwitchRuntime:
        """返回旧交换机运行参数；未知交换机报错。"""
        try:
            return self._switches[name]
        except KeyError as exc:
            raise TrafficError(f"unknown switch: {name}") from exc

    def _controller(self, switch: str) -> Any:
        """返回已连接控制器；需要时创建并登记所有权。"""
        runtime = self._switch(switch)
        controller = self._controllers.get(switch)
        if controller is not None:
            return controller
        if self._lab is not None:
            controller = self._lab.controller(switch)
            self._controllers[switch] = controller
            return controller
        from ..control import Bmv2Controller

        controller = Bmv2Controller(
            switch,
            f"127.0.0.1:{runtime.grpc_port}",
            runtime.device_id,
            request_dump=self.context.log_dir / switch / "requests.probe.txt",
            election_id_low=self._election_id_low,
        )
        controller.connect()
        self._controllers[switch] = controller
        self._owned.add(switch)
        return controller

    def send_packetout(
        self,
        switch: str,
        packet: Packet | ContractPacket,
        *,
        metadata: Mapping[int, bytes] | None = None,
    ) -> None:
        """按旧优先级注入 packet-out：控制 socket，其次控制器。"""
        if self._control_socket is not None:
            from ..control import ControlClient

            if self._control_client is None:
                self._control_client = ControlClient(self._control_socket)
                self._control_client.connect()
            self._control_client.switch(switch).packet_out(
                packet.raw, metadata=dict(metadata or {})
            )
            return
        controller = self._controller(switch)
        controller.send_packet(packet.raw, metadata=metadata)

    def close(self) -> None:
        """关闭控制客户端与自建控制器；幂等。"""
        client = self._control_client
        if client is not None:
            try:
                client.close()
            except Exception:  # noqa: BLE001, S110 - 关闭阶段尽量继续
                pass
            self._control_client = None
        for switch in list(self._owned):
            controller = self._controllers.pop(switch, None)
            if controller is not None:
                controller.disconnect()
        self._owned.clear()

    def __enter__(self) -> Self:
        """进入上下文。"""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """退出上下文并关闭资源。"""
        self.close()


__all__ = ["PacketProbe"]
