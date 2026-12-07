"""数据面端口：启动、观察并停止仿真网络。

Responsibilities:
    - 接受后端中立的计划并启动网络。
    - 启动后返回真实的控制端点与主机接口。

Boundaries:
    - 这里不分配端口、可执行文件或命名空间名；这些由插件决定。
    - 绝不写 ``run.json``；运行数据由内核记录。

Thread safety:
    - 每个实验一个句柄；不要求并发使用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Protocol, Sequence, runtime_checkable

from p4nest.model.runtime import HostRuntime, SwitchRuntime

from .diagnostics import Diagnostic

if TYPE_CHECKING:
    from p4nest.model.plan import TopologyPlan


@dataclass(frozen=True)
class DataPlaneInfo:
    """已启动数据面的运行状态。

    Attributes:
        switches: 交换机名到运行记录的映射，包含控制端点。
        hosts: 主机名到运行记录的映射。
        metadata: 后端私有附加信息，内核不解释。
    """

    switches: Mapping[str, SwitchRuntime]
    hosts: Mapping[str, HostRuntime]
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DataPlaneRequest:
    """启动一次实验所需的全部数据面输入。

    Attributes:
        plan: 后端中立的拓扑计划。
        run_dir: 运行工作区根目录。
        log_dir: 交换机与主机日志目录。
        pcap_dir: 抓包文件目录。
        flows_path: 可选的初始 ``flows.json``。
        control_socket: 可选的运行时控制 socket 路径。
        options: 已校验的插件选项，内核不解释。
    """

    plan: "TopologyPlan"
    run_dir: Path
    log_dir: Path
    pcap_dir: Path
    flows_path: Path | None
    control_socket: Path | None
    options: Mapping[str, Any]


@runtime_checkable
class DataPlaneHandle(Protocol):
    """已启动的网络，可等待就绪、运行并停止。

    Invariants:
        - ``start()`` 返回后 ``info`` 可用。
        - ``stop()`` 幂等，并释放它创建的所有进程、端口和命名空间。
        - ``wait_ready`` 只观察就绪，不启动任何东西。

    Lifecycle:
        ``start()`` -> ``wait_ready()`` -> 可选 ``serve()``/``cli()``
        -> ``stop()``。

    Boundaries:
        - 不得暴露 Mininet 对象或后端进程句柄。
        - 不得写 ``run.json``。

    Thread safety:
        ``stop()`` 可能来自信号处理器或其他线程。
    """

    @property
    def state(self) -> str:
        """返回后端定义的简短生命周期状态。"""

    @property
    def info(self) -> DataPlaneInfo:
        """返回运行中网络的端点与接口。"""

    def wait_ready(self, timeout: float) -> None:
        """阻塞直到网络就绪。

        Args:
            timeout: 最长等待秒数。

        Raises:
            DataPlaneError: ``timeout`` 内未就绪。
        """

    def serve(self) -> None:
        """阻塞到 ``stop()`` 或致命错误；可选。"""

    def cli(self) -> None:
        """运行后端交互式 CLI；可选。"""

    def stop(self) -> None:
        """停止网络并释放资源；幂等。"""


@runtime_checkable
class DataPlane(Protocol):
    """启动并停止仿真网络。

    Responsibilities:
        - 把 :class:`DataPlaneRequest` 变成运行中的网络。
        - 在启动前报告环境问题。

    Invariants:
        - ``check`` 不启动任何进程。
        - ``start`` 失败时不留残缺网络。

    Boundaries:
        - 不得编译 P4 程序或安装表项。

    Thread safety:
        每个实验一个实例；不并发启动。
    """

    def check(self, request: DataPlaneRequest) -> Sequence[Diagnostic]:
        """返回环境诊断，不启动任何东西。"""

    def start(self, request: DataPlaneRequest) -> DataPlaneHandle:
        """启动网络并返回句柄。

        Args:
            request: 路径、计划与插件选项。

        Returns:
            一个 ``info`` 已可供控制面连接的句柄。

        Raises:
            DataPlaneError: 启动失败，或网络不可用。
        """


__all__ = [
    "DataPlane",
    "DataPlaneHandle",
    "DataPlaneInfo",
    "DataPlaneRequest",
]
