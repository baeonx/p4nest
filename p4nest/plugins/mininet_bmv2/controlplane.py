"""控制面适配器：把 ``Bmv2Controller`` 包成 ``ControlChannel``。

Responsibilities:
    - 为每台交换机打开一条 P4Runtime 通道。
    - 把契约 DTO 翻译成 legacy 控制器调用。

Boundaries:
    - 不解析 ``flows.json``，不维护事务日志；这些属于核心服务。
    - 只在工厂内部导入 gRPC/P4Runtime，模块导入保持轻量。

Thread safety:
    - 一个通道只服务一台交换机；调用方负责串行化写操作。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ...contracts.compiler import PipelineArtifacts
from ...contracts.diagnostics import Diagnostic
from ...contracts.errors import ControlPlaneError
from ...model.runtime import ControlEndpoint
from ...model.table import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    TableEntrySpec,
    TableEntryView,
    TableUpdate,
)

ControllerFactory = Callable[..., Any]


class Bmv2Channel:
    """一台 BMv2 交换机的控制通道。

    Args:
        endpoint: 该交换机的控制端点。
        request_dump: 可选的 P4Runtime 请求转储路径。
        controller_factory: 可选的控制器工厂；缺省使用
            :class:`plugins.mininet_bmv2.controller.Bmv2Controller`。

    Invariants:
        - ``close`` 幂等。
        - 所有契约方法都委托给底层控制器，不吞掉后端错误。
    """

    def __init__(
        self,
        endpoint: ControlEndpoint,
        *,
        request_dump: Path | None = None,
        controller_factory: ControllerFactory | None = None,
    ) -> None:
        """保存端点与工厂，不建立连接。"""
        self._endpoint = endpoint
        self._request_dump = request_dump
        self._factory = controller_factory or _default_controller
        self._controller: Any | None = None

    @property
    def endpoint(self) -> ControlEndpoint:
        """返回该通道绑定的端点。"""
        return self._endpoint

    @property
    def connected(self) -> bool:
        """返回传输当前是否可用。"""
        return self._controller is not None and bool(self._controller.connected)

    @property
    def controller(self) -> Any:
        """返回底层控制器；按需创建但不连接。"""
        return self._require_controller()

    def connect(self) -> None:
        """打开传输。"""
        self._require_controller().connect()

    def close(self) -> None:
        """关闭传输；幂等。"""
        if self._controller is None or not self._controller.connected:
            return
        self._controller.disconnect()

    def install_pipeline(self, artifacts: PipelineArtifacts) -> None:
        """安装 pipeline；BMv2 需要 JSON 与 P4Info 两个文件。"""
        if artifacts.p4info is None:
            raise ControlPlaneError(
                f"switch {self._endpoint.switch}: pipeline has no p4info"
            )
        self._require_controller().install_pipeline(artifacts.p4info, artifacts.primary)

    def write(self, entry: TableEntrySpec) -> None:
        """插入或更新一条表项。"""
        self._require_controller().write(entry)

    def delete(self, entry: TableEntrySpec) -> None:
        """删除一条表项。"""
        self._require_controller().delete(entry)

    def write_batch(self, updates: Sequence[TableUpdate]) -> None:
        """按顺序应用一批表项更新。"""
        self._require_controller().write_batch(list(updates))

    def read(self, table: str | None = None) -> list[TableEntryView]:
        """读取表项，可限定单张表。"""
        return self._require_controller().read(table)

    def write_member(self, member: ActionProfileMemberSpec) -> None:
        """插入或更新 member；由 legacy 控制器做 upsert。"""
        self._require_controller().write_member(member)

    def delete_member(self, member: ActionProfileMemberSpec) -> None:
        """删除 member。"""
        self._require_controller().delete_member(member)

    def write_group(self, group: ActionProfileGroupSpec) -> None:
        """插入或更新 group；由 legacy 控制器做 upsert。"""
        self._require_controller().write_group(group)

    def delete_group(self, group: ActionProfileGroupSpec) -> None:
        """删除 group。"""
        self._require_controller().delete_group(group)

    def read_members(
        self, action_profile: str | None = None
    ) -> list[ActionProfileMemberView]:
        """读取 member。"""
        return self._require_controller().read_action_profile_members(action_profile)

    def read_groups(
        self, action_profile: str | None = None
    ) -> list[ActionProfileGroupView]:
        """读取 group。"""
        return self._require_controller().read_action_profile_groups(action_profile)

    def packet_out(self, payload: bytes, metadata: Mapping[str, Any]) -> None:
        """通过 packet-out 路径注入报文。"""
        self._require_controller().packet_out(payload, metadata)

    def _require_controller(self) -> Any:
        """按需创建控制器；不连接。"""
        if self._controller is None:
            self._controller = self._factory(
                name=self._endpoint.switch,
                address=self._endpoint.address,
                device_id=self._endpoint.device_id,
                request_dump=self._request_dump,
            )
        return self._controller


class Bmv2ControlPlane:
    """``ControlPlane`` 端口：为每台交换机创建 :class:`Bmv2Channel`。

    Args:
        controller_factory: 可选的控制器工厂，透传给每个通道。
    """

    def __init__(self, controller_factory: ControllerFactory | None = None) -> None:
        """保存控制器工厂。"""
        self._factory = controller_factory

    def check(
        self,
        endpoints: Mapping[str, ControlEndpoint],
        options: Mapping[str, Any],
    ) -> tuple[Diagnostic, ...]:
        """返回环境诊断；当前不预检。"""
        return ()

    def open(
        self,
        endpoint: ControlEndpoint,
        options: Mapping[str, Any],
    ) -> Bmv2Channel:
        """为单台交换机创建通道，但不连接。"""
        log_dir = options.get("log_dir")
        request_dump = (
            Path(str(log_dir)) / endpoint.switch / "requests.txt"
            if log_dir is not None
            else None
        )
        return Bmv2Channel(
            endpoint,
            request_dump=request_dump,
            controller_factory=self._factory,
        )


def _default_controller(*, name: str, address: str, device_id: int, request_dump: Path | None) -> Any:
    """延迟导入插件内的 ``Bmv2Controller``。"""
    from .controller import Bmv2Controller

    return Bmv2Controller(
        name=name,
        address=address,
        device_id=device_id,
        request_dump=request_dump,
    )


__all__ = ["Bmv2Channel", "Bmv2ControlPlane"]
