"""BMv2 gRPC 传输：连接、流、arbitration 与清理。

Responsibilities:
    - 建立 gRPC 通道与双向流，完成 arbitration。
    - 在后台读取流响应，并把请求写入流。
    - 关闭通道、流与队列，保证清理幂等。

Boundaries:
    - 不编码表项、不读取 P4Info；这些属于控制器与 ``entries``。
    - 只在控制面工厂内部导入；模块导入会加载 gRPC 与 P4Runtime。

Thread safety:
    - 写流请求由调用方串行化；响应读取线程独立运行。
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import grpc
from p4.v1 import p4runtime_pb2 as p4runtime
from p4.v1 import p4runtime_pb2_grpc

from ...model.errors import ControlPlaneError
from .rpc_errors import rpc_error_text, status_error_text

logger = logging.getLogger("p4nest.plugins.mininet_bmv2.transport")


def election_id(high: int = 0, low: int = 1) -> p4runtime.Uint128:
    """构造 P4Runtime election ID。"""
    election = p4runtime.Uint128()
    election.high = high
    election.low = low
    return election


class GrpcSession:
    """一条 BMv2 gRPC 连接及其流生命周期。

    Args:
        label: 日志与错误信息使用的交换机标识。
        address: gRPC 目标地址。
        device_id: P4Runtime device ID。
        request_dump: 可选的请求转储路径。
        timeout: 连接与 arbitration 超时秒数。
        election_id_high: election ID 高 64 位。
        election_id_low: election ID 低 64 位。

    Invariants:
        - ``disconnect`` 幂等；清理后所有传输资源为空。
        - ``connected`` 只在 arbitration 成功后为 ``True``。
    """

    def __init__(
        self,
        *,
        label: str,
        address: str,
        device_id: int,
        request_dump: Path | None,
        timeout: float,
        election_id_high: int,
        election_id_low: int,
    ) -> None:
        """保存连接参数并初始化流、队列与锁。"""
        self._label = label
        self._address = address
        self._device_id = device_id
        self._request_dump = request_dump
        self._timeout = timeout
        self._election_id_high = election_id_high
        self._election_id_low = election_id_low

        self._channel: grpc.Channel | None = None
        self._stub: p4runtime_pb2_grpc.P4RuntimeStub | None = None
        self._stream: Any = None
        self._requests: (
            queue.Queue[p4runtime.StreamMessageRequest | None] | None
        ) = None
        self._responses: queue.Queue[Any] | None = None
        self._reader_thread: threading.Thread | None = None
        self._closed = True
        self._connected = False
        self._dump_lock = threading.Lock()

    @property
    def connected(self) -> bool:
        """返回 gRPC 是否已连接。"""
        return self._connected

    def dump(self, kind: str, message: Any) -> None:
        """把请求写入调试文件；未配置时忽略。"""
        if self._request_dump is None:
            return
        try:
            self._request_dump.parent.mkdir(parents=True, exist_ok=True)
            with self._dump_lock, self._request_dump.open(
                "a", encoding="utf-8"
            ) as handle:
                handle.write(f"=== {kind} ===\n{message}\n")
        except OSError as exc:
            logger.warning("%s: cannot write request dump: %s", self._label, exc)

    def _quietly(self, action: Callable[[], None], description: str) -> None:
        """执行清理动作，失败只记调试日志。"""
        try:
            action()
        except Exception:
            logger.debug(
                "%s: failed to %s", self._label, description, exc_info=True
            )

    def _reader(self) -> None:
        """后台读取流响应并放入队列。"""
        responses = self._responses
        if responses is None:
            return
        try:
            assert self._stream is not None
            for response in self._stream:
                which = response.WhichOneof("update")
                if which in ("arbitration", "error"):
                    responses.put(response)
        except Exception as exc:  # noqa: BLE001 - 把读取线程异常交给等待方
            if not self._closed:
                responses.put(exc)

    def send_stream(self, request: p4runtime.StreamMessageRequest) -> None:
        """把请求写入 gRPC 流并记录转储。"""
        assert self._requests is not None
        self.dump("StreamMessageRequest", request)
        self._requests.put(request)

    def _arbitration_timeout(self, timeout: float) -> ControlPlaneError:
        """构造 arbitration 超时错误。"""
        return ControlPlaneError(
            f"{self._label}: arbitration timed out after {timeout}s"
        )

    def _wait_arbitration(self, timeout: float) -> None:
        """等待 P4Runtime arbitration 完成。"""
        deadline = time.monotonic() + timeout
        assert self._responses is not None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise self._arbitration_timeout(timeout)
            try:
                response = self._responses.get(timeout=remaining)
            except queue.Empty as exc:
                raise self._arbitration_timeout(timeout) from exc
            if isinstance(response, Exception):
                if isinstance(response, grpc.RpcError):
                    raise ControlPlaneError(
                        f"{self._label}: {rpc_error_text(response)}"
                    ) from response
                raise ControlPlaneError(
                    f"{self._label}: stream failed: {response}"
                ) from response
            which = response.WhichOneof("update")
            if which == "error":
                raise ControlPlaneError(
                    f"{self._label}: arbitration error: "
                    f"{status_error_text(response.error)}"
                )
            if which == "arbitration":
                status = response.arbitration.status
                if status.code != 0:
                    raise ControlPlaneError(
                        f"{self._label}: arbitration rejected: "
                        f"{status_error_text(status)}"
                    )
                return

    def _cleanup(self) -> None:
        """关闭流、请求队列与 gRPC 通道。"""
        self._connected = False
        self._closed = True
        requests = self._requests
        if requests is not None:
            self._quietly(
                lambda: requests.put_nowait(None), "stop request queue"
            )
        stream = self._stream
        if stream is not None:
            self._quietly(stream.cancel, "cancel stream")
        channel = self._channel
        if channel is not None:
            channel.close()
        thread = self._reader_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._stream = None
        self._channel = None
        self._stub = None
        self._reader_thread = None
        self._requests = None
        self._responses = None

    def _connect_once(self, timeout: float) -> None:
        """建立一次 gRPC 连接与流。"""
        self._closed = False
        channel = grpc.insecure_channel(self._address)
        self._channel = channel
        grpc.channel_ready_future(channel).result(timeout=timeout)
        stub = p4runtime_pb2_grpc.P4RuntimeStub(channel)
        requests: queue.Queue[p4runtime.StreamMessageRequest | None] = (
            queue.Queue()
        )
        responses: queue.Queue[Any] = queue.Queue()
        stream = stub.StreamChannel(self._request_iter_for(requests))
        self._stub = stub
        self._requests = requests
        self._responses = responses
        self._stream = stream
        self._reader_thread = threading.Thread(
            target=self._reader, name=f"p4nest-{self._label}", daemon=True
        )
        self._reader_thread.start()

        request = p4runtime.StreamMessageRequest()
        request.arbitration.device_id = self._device_id
        request.arbitration.election_id.CopyFrom(
            election_id(self._election_id_high, self._election_id_low)
        )
        self.send_stream(request)
        self._wait_arbitration(timeout)

    def _connect_error(self, exc: Exception) -> ControlPlaneError:
        """把连接异常翻译成契约错误。"""
        if isinstance(exc, ControlPlaneError):
            return exc
        if isinstance(exc, grpc.RpcError):
            return ControlPlaneError(
                f"{self._label}: connect failed: {rpc_error_text(exc)}"
            )
        if isinstance(exc, grpc.FutureTimeoutError):
            return ControlPlaneError(
                f"{self._label}: connection timed out after {self._timeout}s"
            )
        return ControlPlaneError(f"{self._label}: connect failed: {exc}")

    def connect(self) -> None:
        """连接交换机并完成 arbitration；已连接时返回。"""
        if self._connected:
            return
        deadline = time.monotonic() + self._timeout
        last_error: ControlPlaneError | None = None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                self._connect_once(remaining)
            except Exception as exc:
                self._cleanup()
                error = self._connect_error(exc)
                last_error = error
                if "UNAVAILABLE" not in str(error):
                    raise error from exc
                time.sleep(
                    min(0.2, max(0.0, deadline - time.monotonic()))
                )
                continue
            self._connected = True
            return
        if last_error is not None:
            raise last_error
        raise ControlPlaneError(
            f"{self._label}: connection timed out after {self._timeout}s"
        )

    def _request_iter_for(
        self,
        requests: queue.Queue[p4runtime.StreamMessageRequest | None],
    ) -> Iterator[p4runtime.StreamMessageRequest]:
        """返回供 gRPC 流消费的请求迭代器。"""
        while True:
            request = requests.get()
            if request is None:
                return
            yield request

    def disconnect(self) -> None:
        """断开连接并清理资源；幂等。"""
        if self._channel is None and self._stream is None:
            self._connected = False
            return
        self._cleanup()

    def require_connected(self) -> None:
        """未连接时抛出 ``ControlPlaneError``。"""
        if not self._connected:
            raise ControlPlaneError(
                f"{self._label}: controller is not connected"
            )

    def require_stub(self) -> p4runtime_pb2_grpc.P4RuntimeStub:
        """返回可用 stub；未连接或缺少 stub 时报错。"""
        self.require_connected()
        if self._stub is None:
            raise ControlPlaneError(
                f"{self._label}: gRPC stub is not available"
            )
        return self._stub


__all__ = ["GrpcSession", "election_id"]
