"""探针端口：环境相关的抓包与报文注入。

Responsibilities:
    - 在后端命名空间内启动和停止抓包。
    - 后端支持时，从指定主机发送已构造的报文。

Boundaries:
    - 报文构造、BPF 文本与 pcap 解析留在流量核心。
    - 不决定抓什么，也不解释抓包结果。
    - 只接收主机运行记录；不接收控制端点，也不建立控制连接。

Thread safety:
    - 每个实验一个探针实例；只有实现明确说明时才允许并发抓包。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from p4nest.model.runtime import HostRuntime

from .diagnostics import Diagnostic
from .traffic import CaptureRequest, CaptureResult, Packet


@dataclass(frozen=True)
class ProbeContext:
    """探针可使用的路径与主机运行记录。

    Attributes:
        run_dir: 运行工作区根目录。
        log_dir: 探针日志目录。
        pcap_dir: 抓包文件目录。
        hosts: 主机名到运行记录的映射；抓包与注入依赖其中的
            ``pid`` 与 ``interface``。
        options: 已校验的插件选项，核心不解释。

    Invariants:
        - 不携带交换机控制端点；探针不得建立控制连接。
        - ``hosts`` 中的接口可以缺失，探针需在 ``check`` 中报告。
    """

    run_dir: Path
    log_dir: Path
    pcap_dir: Path
    hosts: Mapping[str, HostRuntime]
    options: Mapping[str, Any]


@runtime_checkable
class CaptureHandle(Protocol):
    """一次运行中的抓包。

    Invariants:
        - ``path`` 在句柄生命周期内稳定。
        - ``stop()`` 释放抓包进程；重复调用应被容忍。

    Lifecycle:
        ``start_capture()`` -> ``stop()``。
    """

    @property
    def path(self) -> Path:
        """返回正在写入的 pcap 文件。"""

    def stop(self) -> CaptureResult:
        """停止抓包并返回计数、路径与错误。"""


@runtime_checkable
class Probe(Protocol):
    """在某一环境中抓包并注入报文。

    Invariants:
        - ``check`` 不启动任何进程。
        - 每次启动的抓包都能通过句柄停止。
        - 后端失败翻译成 :class:`ProbeError`。

    Boundaries:
        - 不得解析 pcap 或构造报文；核心拥有这两件事。
        - 不得安装表项；packet-out 走控制面端口。
        - 不得建立控制连接；``ProbeContext`` 不提供任何端点。

    Thread safety:
        不作要求；核心不会跨实验共享同一个探针。
    """

    def check(self, context: ProbeContext) -> Sequence[Diagnostic]:
        """返回环境诊断，不启动抓包。"""

    def start_capture(
        self, context: ProbeContext, request: CaptureRequest
    ) -> CaptureHandle:
        """按 ``request`` 启动抓包。

        Raises:
            ProbeError: 抓包工具或接口不可用。
        """

    def send_from_host(
        self, context: ProbeContext, host: str, packet: Packet, timeout: float
    ) -> None:
        """从一台主机发送一个报文。

        Args:
            context: 路径与运行状态。
            host: 逻辑主机名。
            packet: 要注入的字节。
            timeout: 最长等待秒数。

        Raises:
            ProbeError: 主机未知或注入失败。
        """


__all__ = ["CaptureHandle", "Probe", "ProbeContext"]
