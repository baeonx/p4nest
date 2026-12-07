"""数据面与核心之间交换的运行记录。

Responsibilities:
    - 描述如何到达一台交换机，以及已启动数据面产出了什么。
    - 提供 ``contracts`` 重导出的共享类型。

Boundaries:
    - 纯标准库；不导入任何后端。
    - 不写 ``run.json``；持久化由内核单独触发。

Thread safety:
    - 不可变值，可跨线程共享。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _require_text(value: object, field_name: str) -> None:
    """当 ``value`` 不是非空文本时抛出 ``ValueError``。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")


@dataclass(frozen=True)
class ControlEndpoint:
    """如何到达一台交换机的控制面。

    Attributes:
        switch: 逻辑交换机名。
        kind: 传输或协议类型，例如 ``"p4runtime-grpc"``。
        address: ``host:port`` 或厂商自定义地址。
        device_id: 后端设备标识；必须 >= 0。不使用设备 ID 的后端按约定传
            ``0``。
        options: 后端私有设置，内核不解释。

    Invariants:
        - 文本字段在构造时非空。
        - ``device_id`` 是非负整数，且不是 bool。
        - 实例不可变。
    """

    switch: str
    kind: str
    address: str
    device_id: int
    options: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """校验必填字段。

        Raises:
            ValueError: 文本字段为空，或 ``device_id`` 非法。
        """
        _require_text(self.switch, "switch")
        _require_text(self.kind, "kind")
        _require_text(self.address, "address")
        if isinstance(self.device_id, bool) or not isinstance(self.device_id, int):
            raise ValueError(  # noqa: TRY004 - 保持既有 ValueError 契约
                "device_id must be an integer"
            )
        if self.device_id < 0:
            raise ValueError("device_id must be >= 0")


@dataclass(frozen=True)
class SwitchRuntime:
    """数据面启动后一台交换机的观测状态。

    Attributes:
        name: 逻辑交换机名。
        control: 该交换机的控制端点。
        pid: 后端进程 ID；进程内交换机为 None。
        log_file: 交换机日志路径；后端不记录日志时为 None。
        console_log: 控制台日志路径；未捕获时为 None。
        metadata: 后端私有附加信息，内核不解释。
    """

    name: str
    control: ControlEndpoint
    pid: int | None = None
    log_file: Path | None = None
    console_log: Path | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """校验交换机名。

        Raises:
            ValueError: ``name`` 为空。
        """
        _require_text(self.name, "name")


@dataclass(frozen=True)
class HostRuntime:
    """数据面启动后一台主机的观测状态。

    Attributes:
        name: 逻辑主机名。
        pid: 主机进程 ID；进程内主机为 None。
        interface: 抓包工具可见的接口；未知时为 None。
        log_file: 主机日志路径；后端不记录日志时为 None。
    """

    name: str
    pid: int | None = None
    interface: str | None = None
    log_file: Path | None = None

    def __post_init__(self) -> None:
        """校验主机名。

        Raises:
            ValueError: ``name`` 为空。
        """
        _require_text(self.name, "name")
