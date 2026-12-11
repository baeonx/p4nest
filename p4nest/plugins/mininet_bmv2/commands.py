"""mininet-bmv2 外部命令的 argv 构造。

Responsibilities:
    - 用 ``CommandBuilder`` 拼装带标志与位置参数的命令。
    - 提供 tcpdump、mnexec 与主机注入命令的显式构造器。
    - 集中参数顺序，避免在业务流程里手写 argv 列表。

Boundaries:
    - 只构造参数列表；不启动进程、不访问主机或文件系统。
    - 不解析命令输出，也不翻译执行错误。

Thread safety:
    - 构造器是无共享状态的局部对象；生成结果是新的列表。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


class CommandBuilder:
    """按顺序拼装外部命令的 argv。

    Args:
        executable: 命令可执行文件或命令名。

    Raises:
        ValueError: 可执行文件为空。

    Example:
        >>> CommandBuilder("tcpdump").option("-i", "eth0").flag("-U").build()
        ['tcpdump', '-i', 'eth0', '-U']
    """

    def __init__(self, executable: str) -> None:
        """保存可执行文件，并拒绝空值。"""
        if not isinstance(executable, str) or not executable:
            raise ValueError("command executable must be a non-empty string")
        self._argv: list[str] = [executable]

    def flag(self, name: str) -> CommandBuilder:
        """追加一个无值标志。"""
        if not isinstance(name, str) or not name:
            raise ValueError("command flag must be a non-empty string")
        self._argv.append(name)
        return self

    def option(self, name: str, value: object) -> CommandBuilder:
        """追加一个带值选项。"""
        if not isinstance(name, str) or not name:
            raise ValueError("command option must be a non-empty string")
        self._argv.extend((name, str(value)))
        return self

    def positional(self, value: object) -> CommandBuilder:
        """追加一个位置参数。"""
        self._argv.append(str(value))
        return self

    def extend(self, values: Sequence[object]) -> CommandBuilder:
        """按顺序追加多个位置参数。"""
        self._argv.extend(str(value) for value in values)
        return self

    def build(self) -> list[str]:
        """返回新的 argv 列表。"""
        return list(self._argv)


@dataclass(frozen=True)
class TcpdumpCommand:
    """一次 tcpdump 抓包的命令。

    Args:
        interface: 抓包接口。
        count: 抓包数量。
        output: pcap 输出路径。
        snaplen: 快照长度；``0`` 表示不传 ``-s``。
        expression: BPF 过滤表达式；空串表示不过滤。
        direction: ``-Q`` 方向，默认只抓入方向。
        executable: tcpdump 可执行文件或命令名。
    """

    interface: str
    count: int
    output: Path
    snaplen: int = 0
    expression: str = ""
    direction: str = "in"
    executable: str = "tcpdump"

    def build(self) -> list[str]:
        """返回 tcpdump 的 argv。"""
        builder = (
            CommandBuilder(self.executable)
            .option("-i", self.interface)
            .option("-c", self.count)
            .flag("-U")
            .option("-Q", self.direction)
            .option("-w", self.output)
        )
        if self.snaplen:
            builder.option("-s", self.snaplen)
        if self.expression:
            builder.positional(self.expression)
        return builder.build()


@dataclass(frozen=True)
class MnexecCommand:
    """在指定主机命名空间中执行一条命令。

    Args:
        executable: mnexec 可执行文件或命令名。
        pid: 目标主机进程 ID。
        argv: 要在命名空间内执行的完整 argv。
    """

    executable: str
    pid: int
    argv: tuple[str, ...]

    def build(self) -> list[str]:
        """返回 ``mnexec -a <pid> ...`` 的 argv。"""
        return (
            CommandBuilder(self.executable)
            .option("-a", self.pid)
            .extend(self.argv)
            .build()
        )


@dataclass(frozen=True)
class InjectCommand:
    """在主机命名空间内运行注入模块的命令。

    Args:
        mnexec: mnexec 可执行文件或命令名。
        python: 目标环境使用的 Python 解释器。
        module: 注入模块名。
        pid: 目标主机进程 ID。
        interface: 主机侧接口名。
        packet_file: 存放原始帧的临时文件。
    """

    mnexec: str
    python: str
    module: str
    pid: int
    interface: str
    packet_file: Path

    def build(self) -> list[str]:
        """返回注入命令的 argv。"""
        inner = (
            CommandBuilder(self.python)
            .flag("-m")
            .positional(self.module)
            .positional(self.interface)
            .positional(self.packet_file)
            .build()
        )
        return MnexecCommand(self.mnexec, self.pid, tuple(inner)).build()


__all__ = [
    "CommandBuilder",
    "InjectCommand",
    "MnexecCommand",
    "TcpdumpCommand",
]
