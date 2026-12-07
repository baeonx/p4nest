"""核心与插件探针共享的流量 DTO。

Responsibilities:
    - 在探针边界传递报文、过滤器、抓包请求与结果。
    - 在构造时校验明显的程序员错误。

Boundaries:
    - 不构造报文、不编译 BPF、不解析 pcap；这些属于流量核心。
    - 不启动进程，也不访问网络。

Thread safety:
    - 不可变值，可跨线程共享。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Packet:
    """一个不可变的原始报文。

    Attributes:
        raw: 完整的链路层帧字节；必须非空。

    Invariants:
        - 即使由 ``bytearray`` 构造，``raw`` 也始终是 ``bytes``。
        - 空报文在构造时被拒绝。
    """

    raw: bytes

    def __post_init__(self) -> None:
        """校验并归一化载荷。

        Raises:
            ValueError: ``raw`` 为空或不是字节串。
        """
        if not isinstance(self.raw, (bytes, bytearray)) or not self.raw:
            raise ValueError("packet raw bytes must be non-empty bytes")
        object.__setattr__(self, "raw", bytes(self.raw))

    @classmethod
    def from_bytes(cls, raw: bytes) -> "Packet":
        """从原始帧字节构造报文。

        Args:
            raw: 非空的链路层帧。

        Returns:
            已校验的 :class:`Packet`。

        Raises:
            ValueError: ``raw`` 为空。
        """
        return cls(raw=raw)


@dataclass(frozen=True)
class PacketFilter:
    """环境探针可理解的过滤表达式。

    Attributes:
        expression: 非空的 BPF 风格表达式，例如 ``"ip and udp"``。

    Note:
        表达式由流量核心构造；本类型只负责把最终字符串带过端口。
    """

    expression: str

    def __post_init__(self) -> None:
        """校验表达式。

        Raises:
            ValueError: 表达式为空。
        """
        if not isinstance(self.expression, str) or not self.expression.strip():
            raise ValueError("packet filter expression must be non-empty")

    def __str__(self) -> str:
        """返回原始过滤表达式。"""
        return self.expression


@dataclass(frozen=True)
class CaptureRequest:
    """在主机上启动的一次抓包。

    Attributes:
        host: 逻辑主机名。
        filter: BPF 表达式字符串或 :class:`PacketFilter`。
        count: 抓够多少包后停止；必须 >= 1。
        timeout: 最长抓包秒数；必须 > 0。
        pcap_path: 输出文件；None 表示由探针决定。
        snaplen: 快照长度（字节）；0 表示工具默认值。
    """

    host: str
    filter: PacketFilter | str
    count: int = 1
    timeout: float = 2.0
    pcap_path: Path | None = None
    snaplen: int = 0

    def __post_init__(self) -> None:
        """校验取值范围，并把字符串过滤器归一化。

        Raises:
            ValueError: host/count/timeout/snaplen 越界。
        """
        if not isinstance(self.host, str) or not self.host.strip():
            raise ValueError("capture host must be a non-empty string")
        if isinstance(self.filter, str):
            object.__setattr__(self, "filter", PacketFilter(self.filter))
        if isinstance(self.count, bool) or not isinstance(self.count, int):
            raise ValueError("capture count must be an integer")
        if self.count < 1:
            raise ValueError("capture count must be >= 1")
        if self.timeout <= 0:
            raise ValueError("capture timeout must be > 0")
        if isinstance(self.snaplen, bool) or not isinstance(self.snaplen, int):
            raise ValueError("capture snaplen must be an integer")
        if self.snaplen < 0:
            raise ValueError("capture snaplen must be >= 0")


@dataclass(frozen=True)
class CaptureResult:
    """一次抓包停止后的结果。

    Attributes:
        pcap_path: 已写入的抓包文件；没有写入时为 None。
        received_count: 抓到的报文数；必须 >= 0。
        errors: 人类可读的抓包错误，可为空。
        log_path: 工具日志文件；探针未产出时为 None。
    """

    pcap_path: Path | None = None
    received_count: int = 0
    errors: tuple[str, ...] = ()
    log_path: Path | None = None

    def __post_init__(self) -> None:
        """校验报文计数。

        Raises:
            ValueError: ``received_count`` 为负。
        """
        if self.received_count < 0:
            raise ValueError("received_count must be >= 0")


__all__ = ["CaptureRequest", "CaptureResult", "Packet", "PacketFilter"]
