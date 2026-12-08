"""控制面端口：为每台交换机打开一个通道并下发更新。

Responsibilities:
    - 把后端中立的表项操作翻译成交换机协议。
    - 每台交换机一个通道，并报告连接状态。

Boundaries:
    - 不得向调用方暴露 protobuf、gRPC 或厂商 SDK 类型。
    - 不拥有 flows.json 语义或事务日志；这些属于核心服务。

Thread safety:
    - 实现可以在内部串行化写操作，但调用方不得依赖；
      运行时控制服务会串行化。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Mapping, Protocol, Sequence, runtime_checkable

from p4nest.model.runtime import ControlEndpoint

from .compiler import PipelineArtifacts
from .diagnostics import Diagnostic

if TYPE_CHECKING:
    from p4nest.model.table import (
        ActionProfileGroupSpec,
        ActionProfileGroupView,
        ActionProfileMemberSpec,
        ActionProfileMemberView,
        TableEntrySpec,
        TableEntryView,
        TableUpdate,
    )


@runtime_checkable
class ControlChannel(Protocol):
    """且仅连接一台交换机的通道。

    Responsibilities:
        - 安装 pipeline，并通过同一传输执行表项、action profile 与
          packet-out 操作。

    Invariants:
        - 一个通道只服务一台交换机，绝不多路复用设备。
        - ``close()`` 幂等；关闭后的操作抛 :class:`ControlPlaneError`。
        - 不支持的选做操作抛 :class:`UnsupportedOperation`，不静默成功。
        - 公开签名不暴露 protobuf 类型。

    Lifecycle:
        ``connect()`` -> ``install_pipeline()`` -> 读写 -> ``close()``。

    Errors:
        后端失败翻译成 :class:`ControlPlaneError`；
        不得泄漏 ``grpc.RpcError`` 或厂商异常。

    Thread safety:
        不作保证；调用方负责串行化写操作。
    """

    @property
    def endpoint(self) -> ControlEndpoint:
        """返回该通道绑定的端点。"""

    @property
    def connected(self) -> bool:
        """返回传输当前是否可用。"""

    def connect(self) -> None:
        """打开传输。

        Raises:
            ControlPlaneError: 无法连接交换机。
        """

    def close(self) -> None:
        """关闭传输；幂等。"""

    def install_pipeline(self, artifacts: PipelineArtifacts) -> None:
        """安装已编译的 pipeline。

        Args:
            artifacts: 编译器产出的后端产物。

        Raises:
            ControlPlaneError: 交换机拒绝或无法加载。
        """

    def write(self, entry: "TableEntrySpec") -> None:
        """插入或更新一条表项。"""

    def delete(self, entry: "TableEntrySpec") -> None:
        """删除一条表项。"""

    def write_batch(self, updates: Sequence["TableUpdate"]) -> None:
        """按顺序应用一批表项更新。"""

    def read(self, table: str | None = None) -> list["TableEntryView"]:
        """读取表项，可限定单张表。"""

    def write_member(self, member: "ActionProfileMemberSpec") -> None:
        """插入或更新一个 action profile member。"""

    def delete_member(self, member: "ActionProfileMemberSpec") -> None:
        """删除一个 action profile member。"""

    def write_group(self, group: "ActionProfileGroupSpec") -> None:
        """插入或更新一个 action profile group。"""

    def delete_group(self, group: "ActionProfileGroupSpec") -> None:
        """删除一个 action profile group。"""

    def read_members(
        self, action_profile: str | None = None
    ) -> list["ActionProfileMemberView"]:
        """读取 action profile member。"""

    def read_groups(
        self, action_profile: str | None = None
    ) -> list["ActionProfileGroupView"]:
        """读取 action profile group。"""

    def packet_out(
        self, payload: bytes, metadata: Mapping[str, Any]
    ) -> None:
        """通过交换机的 packet-out 路径注入一个报文。"""


@runtime_checkable
class ControlPlane(Protocol):
    """为已启动的数据面打开控制通道。

    Invariants:
        - ``check`` 不建立连接。
        - ``open`` 返回的通道仍需调用 ``connect()``。

    Thread safety:
        每个实验一个实例；不并发打开。
    """

    def check(
        self,
        endpoints: Mapping[str, ControlEndpoint],
        options: Mapping[str, Any],
    ) -> Sequence[Diagnostic]:
        """返回环境诊断，不建立连接。"""

    def open(
        self,
        endpoint: ControlEndpoint,
        options: Mapping[str, Any],
    ) -> ControlChannel:
        """为单台交换机创建通道，但不连接。

        Raises:
            ControlPlaneError: 端点或选项不可用。
        """


__all__ = ["ControlChannel", "ControlPlane"]
