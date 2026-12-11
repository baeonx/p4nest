"""``GrpcSession`` 的流生命周期与错误翻译表征测试。"""

from __future__ import annotations

import queue

import grpc
import pytest
from p4.v1 import p4runtime_pb2 as p4runtime

from p4nest.model.errors import ControlPlaneError
from p4nest.plugins.mininet_bmv2 import transport
from p4nest.plugins.mininet_bmv2.transport import GrpcSession


class FakeRpcError(grpc.RpcError):
    """带 code/details 的 RPC 错误。"""

    def code(self) -> grpc.StatusCode:
        """返回错误码。"""
        return grpc.StatusCode.UNAVAILABLE

    def details(self) -> str:
        """返回错误详情。"""
        return "boom"


class FakeChannel:
    """记录 close 调用的通道。"""

    def __init__(self) -> None:
        """初始化关闭标记。"""
        self.closed = False

    def close(self) -> None:
        """标记已关闭。"""
        self.closed = True


class FakeStream:
    """记录 cancel 调用并返回预设响应。"""

    def __init__(self, responses=None) -> None:
        """保存要产出的响应。"""
        self.cancelled = False
        self._responses = list(responses or ())

    def __iter__(self):
        """依次产出响应。"""
        return iter(self._responses)

    def cancel(self) -> None:
        """标记已取消。"""
        self.cancelled = True


def make_session(*, timeout: float = 1.0) -> GrpcSession:
    """构造未连接的会话。"""
    return GrpcSession(
        label="s1 (127.0.0.1:50051, device_id=0)",
        address="127.0.0.1:50051",
        device_id=0,
        request_dump=None,
        timeout=timeout,
        election_id_high=0,
        election_id_low=1,
    )


def arbitration_response(code: int = 0, message: str = "") -> p4runtime.StreamMessageResponse:
    """构造 arbitration 响应。"""
    response = p4runtime.StreamMessageResponse()
    response.arbitration.status.code = code
    response.arbitration.status.message = message
    return response


def test_wait_arbitration_returns_on_success():
    session = make_session()
    session._responses = queue.Queue()
    session._responses.put(arbitration_response())

    session._wait_arbitration(0.5)


def test_wait_arbitration_reports_timeout():
    session = make_session()
    session._responses = queue.Queue()

    with pytest.raises(ControlPlaneError, match="arbitration timed out after 0.01s"):
        session._wait_arbitration(0.01)


def test_wait_arbitration_translates_stream_exception():
    session = make_session()
    session._responses = queue.Queue()
    session._responses.put(FakeRpcError())

    with pytest.raises(ControlPlaneError, match="UNAVAILABLE: boom"):
        session._wait_arbitration(0.5)

    session._responses.put(RuntimeError("reader died"))
    with pytest.raises(ControlPlaneError, match="stream failed: reader died"):
        session._wait_arbitration(0.5)


def test_wait_arbitration_reports_stream_error_message():
    session = make_session()
    session._responses = queue.Queue()
    response = p4runtime.StreamMessageResponse()
    response.error.code = 1
    response.error.message = "boom"
    session._responses.put(response)

    with pytest.raises(ControlPlaneError, match="arbitration error: status=1: boom"):
        session._wait_arbitration(0.5)


def test_wait_arbitration_reports_rejected_status():
    session = make_session()
    session._responses = queue.Queue()
    session._responses.put(arbitration_response(code=2, message="nope"))

    with pytest.raises(
        ControlPlaneError, match="arbitration rejected: status=2: nope"
    ):
        session._wait_arbitration(0.5)


def test_cleanup_closes_resources_and_resets_state():
    session = make_session()
    channel = FakeChannel()
    stream = FakeStream()
    requests: queue.Queue = queue.Queue()
    session._channel = channel
    session._stream = stream
    session._requests = requests
    session._responses = queue.Queue()
    session._connected = True
    session._closed = False

    session._cleanup()

    assert channel.closed is True
    assert stream.cancelled is True
    assert requests.get_nowait() is None
    assert session.connected is False
    assert session._channel is None
    assert session._stream is None
    assert session._stub is None
    assert session._requests is None
    assert session._responses is None


def test_cleanup_ignores_cancel_failure():
    class BrokenStream(FakeStream):
        def cancel(self) -> None:
            """模拟取消失败。"""
            raise RuntimeError("already gone")

    session = make_session()
    session._stream = BrokenStream()

    session._cleanup()

    assert session._stream is None
    assert session.connected is False


def test_connect_and_disconnect_manage_transport(monkeypatch):
    channel = FakeChannel()
    stream = FakeStream([arbitration_response()])
    monkeypatch.setattr(
        transport.grpc, "insecure_channel", lambda address: channel
    )
    monkeypatch.setattr(
        transport.grpc,
        "channel_ready_future",
        lambda current: type("Future", (), {"result": lambda self, timeout: None})(),
    )
    monkeypatch.setattr(
        transport.p4runtime_pb2_grpc,
        "P4RuntimeStub",
        lambda current: type(
            "Stub", (), {"StreamChannel": lambda self, requests: stream}
        )(),
    )
    session = make_session()

    session.connect()

    assert session.connected is True
    assert session._stub is not None

    session.disconnect()

    assert session.connected is False
    assert channel.closed is True
    assert stream.cancelled is True


def test_connect_retries_unavailable(monkeypatch):
    channel = FakeChannel()
    stream = FakeStream([arbitration_response()])
    attempts = {"ready": 0}

    class FlakyFuture:
        def result(self, timeout):
            """第一次连接失败，第二次成功。"""
            attempts["ready"] += 1
            if attempts["ready"] == 1:
                raise FakeRpcError()

    monkeypatch.setattr(
        transport.grpc, "insecure_channel", lambda address: channel
    )
    monkeypatch.setattr(
        transport.grpc, "channel_ready_future", lambda current: FlakyFuture()
    )
    monkeypatch.setattr(
        transport.p4runtime_pb2_grpc,
        "P4RuntimeStub",
        lambda current: type(
            "Stub", (), {"StreamChannel": lambda self, requests: stream}
        )(),
    )
    session = make_session(timeout=1.0)

    session.connect()

    assert attempts["ready"] == 2
    assert session.connected is True
