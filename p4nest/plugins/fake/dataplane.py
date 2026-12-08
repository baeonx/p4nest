"""假数据面：在内存中投影交换机与主机运行记录。

Responsibilities:
    - 实现 ``DataPlane``/``DataPlaneHandle`` 端口，不启动任何进程。
    - 从 ``TopologyPlan`` 生成稳定的控制端点与主机接口。
    - 创建日志与抓包目录，供内核写 ``run.json``。

Boundaries:
    - 不启动 Mininet、BMv2 或外部命令。
    - 不写 ``run.json``；运行状态由内核记录。

Thread safety:
    - ``stop`` 可从其他线程调用；句柄用锁保护状态。
"""

from __future__ import annotations

import threading
from pathlib import Path

from ...contracts.dataplane import (
    DataPlaneHandle,
    DataPlaneInfo,
    DataPlaneRequest,
)
from ...contracts.diagnostics import Diagnostic
from ...contracts.errors import DataPlaneError
from ...model.runtime import ControlEndpoint, HostRuntime, SwitchRuntime


class FakeHandle:
    """一次假实验的句柄。

    Args:
        info: 交换机与主机的运行记录。
        log_dir: 日志目录；仅用于保持接口一致。

    Invariants:
        - ``stop`` 幂等；停止后 ``state`` 为 ``"stopped"``。
        - ``serve`` 阻塞到 ``stop``。
    """

    def __init__(self, info: DataPlaneInfo, log_dir: Path) -> None:
        """保存运行记录并初始化停止事件。"""
        self._info = info
        self._log_dir = Path(log_dir)
        self._state = "started"
        self._stop = threading.Event()
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        """返回当前生命周期状态。"""
        return self._state

    @property
    def info(self) -> DataPlaneInfo:
        """返回交换机与主机运行记录。"""
        return self._info

    def wait_ready(self, timeout: float) -> None:
        """假数据面启动即就绪；仅校验句柄未被停止。

        Raises:
            DataPlaneError: 句柄已停止。
        """
        if self._state != "started":
            raise DataPlaneError("fake data plane is not running")

    def serve(self) -> None:
        """阻塞到 ``stop`` 被调用。"""
        self._stop.wait()

    def cli(self) -> None:
        """假环境没有交互式 CLI，直接返回。"""
        return

    def stop(self) -> None:
        """停止句柄；幂等。"""
        with self._lock:
            if self._state == "stopped":
                return
            self._state = "stopped"
            self._stop.set()


class FakeDataPlane:
    """不启动外部进程的数据面实现。"""

    def check(self, request: DataPlaneRequest) -> tuple[Diagnostic, ...]:
        """返回环境诊断；假数据面没有外部依赖。"""
        return ()

    def start(self, request: DataPlaneRequest) -> DataPlaneHandle:
        """从计划生成运行记录，并创建日志与抓包目录。"""
        request.log_dir.mkdir(parents=True, exist_ok=True)
        request.pcap_dir.mkdir(parents=True, exist_ok=True)
        plan = request.plan
        switches = getattr(plan, "switches", {}) or {}
        topology = getattr(plan, "topology", None)
        hosts = getattr(topology, "hosts", {}) or {}

        switch_runtimes: dict[str, SwitchRuntime] = {}
        for name, switch in switches.items():
            log_file = getattr(switch, "log_file", None)
            if log_file is not None:
                log_path = Path(log_file)
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_path.write_text(f"fake switch {name}\n", encoding="utf-8")
            switch_runtimes[name] = SwitchRuntime(
                name=name,
                control=ControlEndpoint(
                    switch=name,
                    kind="fake",
                    address=f"fake://{name}",
                    device_id=getattr(switch, "device_id", 0),
                ),
                pid=None,
                log_file=Path(log_file) if log_file is not None else None,
                metadata={"switch_type": getattr(switch, "switch_type", "fake")},
            )

        host_runtimes = {
            name: HostRuntime(name=name, pid=None, interface=f"{name}-eth0")
            for name in hosts
        }
        return FakeHandle(
            DataPlaneInfo(switches=switch_runtimes, hosts=host_runtimes),
            request.log_dir,
        )


__all__ = ["FakeDataPlane", "FakeHandle"]
