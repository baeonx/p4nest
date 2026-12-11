"""mininet-bmv2 探针端口：tcpdump 抓包与 mnexec 注入。

Responsibilities:
    - 在主机命名空间内启动和停止 tcpdump。
    - 通过 mnexec 在主机命名空间内发送原始帧。
    - 报告命令与主机运行状态诊断。

Boundaries:
    - 不构造报文、不编译过滤器、不解析 pcap；这些属于流量核心。
    - 不建立控制连接；packet-out 走 ``ControlChannel``。
    - 模块导入不加载 Mininet、gRPC 或 P4Runtime。

Thread safety:
    - 探针实例无共享可变状态；每个抓包句柄独立停止。
"""

from __future__ import annotations

import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from ...contracts.diagnostics import Diagnostic
from ...contracts.errors import ProbeError
from ...contracts.probe import CaptureHandle, ProbeContext
from ...contracts.traffic import CaptureRequest, CaptureResult, Packet
from ...model.runtime import HostRuntime

_REPO_ROOT = Path(__file__).resolve().parents[3]
_INJECT_MODULE = "p4nest.plugins.mininet_bmv2.probe"
_REQUIRED_COMMANDS = ("mnexec", "tcpdump")
_STARTUP_GRACE_SECONDS = 0.2
_STOP_GRACE_SECONDS = 2.0
_CAPTURE_ID_LENGTH = 8
_PACKET_COUNT_RE = re.compile(r"(\d+)\s+packets?\s+captured")


def _host(context: ProbeContext, name: str) -> HostRuntime:
    """返回主机运行记录；未知主机报错。"""
    try:
        return context.hosts[name]
    except KeyError as exc:
        raise ProbeError(
            f"unknown host: {name}",
            code="unknown-host",
        ) from exc


def _require_running(host: HostRuntime) -> tuple[int, str]:
    """返回主机的 pid 与接口；未运行时报错。"""
    if host.pid is None:
        raise ProbeError(
            f"host {host.name} is not running",
            code="host-not-running",
        )
    if not host.interface:
        raise ProbeError(
            f"host {host.name} has no capture interface",
            code="host-interface-missing",
        )
    return host.pid, host.interface


def _parse_captured_count(text: str) -> int:
    """从 tcpdump 摘要中提取抓包数量；找不到时为 0。"""
    match = _PACKET_COUNT_RE.search(text)
    return int(match.group(1)) if match else 0


def _tcpdump_command(
    mnexec: str,
    pid: int,
    interface: str,
    request: CaptureRequest,
    path: Path,
) -> list[str]:
    """构造在主机命名空间内运行的 tcpdump 命令。"""
    command = [
        mnexec,
        "-a",
        str(pid),
        "tcpdump",
        "-i",
        interface,
        "-c",
        str(request.count),
        "-U",
        "-Q",
        "in",
        "-w",
        str(path),
    ]
    if request.snaplen:
        command.extend(["-s", str(request.snaplen)])
    expression = request.filter.expression
    if expression:
        command.append(expression)
    return command


def _inject_command(
    mnexec: str,
    pid: int,
    interface: str,
    packet_file: Path,
) -> list[str]:
    """构造在主机命名空间内执行注入模块的命令。"""
    return [
        mnexec,
        "-a",
        str(pid),
        sys.executable,
        "-m",
        _INJECT_MODULE,
        interface,
        str(packet_file),
    ]


def _require_command(name: str, purpose: str) -> str:
    """返回命令路径；缺失时抛出 ``ProbeError``。"""
    path = shutil.which(name)
    if path is None:
        raise ProbeError(
            f"{name} is required for {purpose}",
            code="missing-command",
        )
    return path


def _capture_path(context: ProbeContext, request: CaptureRequest) -> Path:
    """返回 pcap 路径，并确保父目录存在。"""
    path = request.pcap_path
    if path is None:
        name = uuid.uuid4().hex[:_CAPTURE_ID_LENGTH]
        path = Path(context.pcap_dir) / f"capture-{name}.pcap"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _start_capture_process(command: list[str]) -> subprocess.Popen[bytes]:
    """启动 tcpdump，并拒绝启动后立即退出的进程。"""
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
    except OSError as exc:
        raise ProbeError(
            f"cannot start tcpdump: {exc}",
            code="capture-failed",
        ) from exc
    time.sleep(_STARTUP_GRACE_SECONDS)
    if process.poll() is not None:
        stderr = process.stderr
        error = stderr.read() if stderr is not None else b""
        text = (error or b"").decode("utf-8", "replace").strip()
        raise ProbeError(
            f"tcpdump failed to start: {text}",
            code="capture-failed",
        )
    return process


@contextmanager
def _packet_file(packet: Packet) -> Iterator[Path]:
    """把报文写入临时文件，并在离开上下文时删除。"""
    with tempfile.NamedTemporaryFile(
        prefix="p4nest-packet-", delete=False
    ) as tmp:
        tmp.write(packet.raw)
        packet_file = Path(tmp.name)
    try:
        yield packet_file
    finally:
        packet_file.unlink(missing_ok=True)


def _run_injection(
    command: list[str], *, host: str, timeout: float
) -> None:
    """执行注入命令，并翻译超时与非零退出。"""
    try:
        result = subprocess.run(
            command,
            cwd=str(_REPO_ROOT),
            capture_output=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ProbeError(
            f"host injection timed out on {host}",
            code="inject-timeout",
            retryable=True,
        ) from exc
    if result.returncode != 0:
        details = (result.stderr or b"").decode("utf-8", "replace").strip()
        raise ProbeError(
            f"host injection failed on {host}: {details}",
            code="inject-failed",
        )


class MininetCaptureHandle:
    """一次 tcpdump 抓包。

    Args:
        request: 启动时的抓包请求。
        process: 已启动的 tcpdump 进程。
        path: pcap 输出路径。

    Invariants:
        - ``stop`` 最多真正停止一次；重复调用返回同一结果。
        - ``path`` 在句柄生命周期内稳定。
    """

    def __init__(
        self,
        request: CaptureRequest,
        process: subprocess.Popen[bytes],
        path: Path,
    ) -> None:
        """保存请求、进程与输出路径。"""
        self._request = request
        self._process = process
        self._path = path
        self._result: CaptureResult | None = None

    @property
    def path(self) -> Path:
        """返回正在写入的 pcap 文件。"""
        return self._path

    def stop(self) -> CaptureResult:
        """停止抓包并返回计数、路径与错误。"""
        if self._result is not None:
            return self._result
        process = self._process
        errors: list[str] = []
        stderr = b""
        try:
            _, stderr = process.communicate(timeout=self._request.timeout)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                _, stderr = process.communicate(timeout=_STOP_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                _, stderr = process.communicate()
            errors.append("capture timeout")
        else:
            if process.returncode not in (0, None):
                text = (stderr or b"").decode("utf-8", "replace").strip()
                errors.append(f"tcpdump exited {process.returncode}: {text}")

        text = (stderr or b"").decode("utf-8", "replace")
        received = _parse_captured_count(text)
        log_path = self._write_log(text)
        result = CaptureResult(
            pcap_path=self._path if self._path.exists() else None,
            received_count=received,
            errors=tuple(errors),
            log_path=log_path,
        )
        self._result = result
        return result

    def _write_log(self, text: str) -> Path | None:
        """把 tcpdump stderr 写到 pcap 旁边；为空时忽略。"""
        if not text.strip():
            return None
        log_path = self._path.with_suffix(".log")
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(text, encoding="utf-8")
        except OSError:
            return None
        return log_path


class MininetProbe:
    """用 mnexec 与 tcpdump 实现 ``Probe``。

    Invariants:
        - 每次 ``start_capture`` 返回可停止的句柄。
        - 后端失败翻译成 :class:`ProbeError`。
        - 不解析 pcap，也不构造报文。
    """

    def check(self, context: ProbeContext) -> Sequence[Diagnostic]:
        """检查命令、主机 pid 与接口，不启动任何进程。"""
        diagnostics: list[Diagnostic] = []
        for command in _REQUIRED_COMMANDS:
            if shutil.which(command) is None:
                diagnostics.append(
                    Diagnostic(
                        level="error",
                        code="missing-command",
                        message=f"required command not found: {command}",
                        hint=f"install {command} or add it to PATH",
                        source="mininet-bmv2",
                    )
                )
        for name, host in context.hosts.items():
            if host.pid is None:
                diagnostics.append(
                    Diagnostic(
                        level="error",
                        code="host-not-running",
                        message=f"host is not running: {name}",
                        hint="start the data plane before capturing",
                        source="mininet-bmv2",
                    )
                )
            if not host.interface:
                diagnostics.append(
                    Diagnostic(
                        level="error",
                        code="host-interface-missing",
                        message=f"host has no capture interface: {name}",
                        hint="rebuild the data plane with host interfaces",
                        source="mininet-bmv2",
                    )
                )
        return tuple(diagnostics)

    def start_capture(
        self, context: ProbeContext, request: CaptureRequest
    ) -> CaptureHandle:
        """在主机命名空间内启动 tcpdump。

        Raises:
            ProbeError: 主机未知、未运行，或 tcpdump 启动失败。
        """
        host = _host(context, request.host)
        pid, interface = _require_running(host)
        mnexec = _require_command("mnexec", "cross-process capture")
        path = _capture_path(context, request)
        command = _tcpdump_command(mnexec, pid, interface, request, path)
        process = _start_capture_process(command)
        return MininetCaptureHandle(request, process, path)

    def send_from_host(
        self, context: ProbeContext, host: str, packet: Packet, timeout: float
    ) -> None:
        """通过 mnexec 在主机命名空间内发送一个原始帧。

        Raises:
            ProbeError: 主机未知、未运行，或注入失败。
        """
        runtime = _host(context, host)
        pid, interface = _require_running(runtime)
        mnexec = _require_command("mnexec", "host injection")
        with _packet_file(packet) as packet_file:
            _run_injection(
                _inject_command(mnexec, pid, interface, packet_file),
                host=host,
                timeout=timeout,
            )


def _inject_packet(interface: str, packet_file: Path) -> None:
    """在主机命名空间内把原始帧写到指定接口。

    Args:
        interface: 主机侧接口名。
        packet_file: 存放原始帧的文件。

    Raises:
        OSError: 文件不可读、接口不可绑定或写入失败。
    """
    data = packet_file.read_bytes()
    if not data:
        raise ValueError("empty packet")
    sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    try:
        sock.bind((interface, 0))
        sock.send(data)
    finally:
        sock.close()


def _inject_main(argv: list[str]) -> int:
    """``python -m p4nest.plugins.mininet_bmv2.probe`` 的注入入口。"""
    if len(argv) != 2:
        print("usage: _inject INTERFACE PACKET_FILE", file=sys.stderr)
        return 2
    interface, packet_file = argv
    try:
        _inject_packet(interface, Path(packet_file))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_inject_main(sys.argv[1:]))


__all__ = ["MininetCaptureHandle", "MininetProbe"]
