from __future__ import annotations

import logging
import os
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

from mininet.node import Switch

from ..errors import NetworkError

logger = logging.getLogger("p4nest.network")


def _port_ready(host: str, port: int, timeout: float = 0.2) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _tail(path: Path, lines: int = 20) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


class Bmv2Switch(Switch):
    def __init__(
        self,
        name: str,
        sw_path: str,
        json_path: Path | None,
        grpc_port: int,
        thrift_port: int,
        device_id: int,
        log_file: Path,
        console_log: Path,
        pcap_dump: Path,
        *,
        log_level: str = "info",
        cpu_port: int | None = None,
        priority_queues: str | None = None,
        enable_debugger: bool = False,
        **kwargs,
    ) -> None:
        Switch.__init__(self, name, **kwargs)
        self.sw_path = sw_path
        self.json_path = Path(json_path) if json_path is not None else None
        self.grpc_port = grpc_port
        self.thrift_port = thrift_port
        self.device_id = device_id
        self.log_file = Path(log_file)
        self.console_log = Path(console_log)
        self.pcap_dump = Path(pcap_dump)
        self.log_level = log_level
        self.cpu_port = cpu_port
        self.priority_queues = priority_queues
        self.enable_debugger = enable_debugger
        self.nanomsg = (
            f"ipc:///tmp/p4nest-{os.getpid()}-{device_id}-log.ipc"
        )
        self._proc_lock = threading.Lock()
        self.proc: subprocess.Popen | None = None

    @property
    def process_pid(self) -> int | None:
        with self._proc_lock:
            return self.proc.pid if self.proc is not None else None

    def _build_args(self) -> list[str]:
        args = [self.sw_path]
        for port, intf in self.intfs.items():
            if not intf.IP():
                args.extend(["-i", f"{port}@{intf.name}"])

        args.extend(["--pcap", str(self.pcap_dump)])
        args.extend(["--thrift-port", str(self.thrift_port)])
        args.extend(["--device-id", str(self.device_id)])
        args.extend(["--nanolog", self.nanomsg])
        args.append("--log-console")
        args.extend(["--log-level", self.log_level])
        if self.enable_debugger:
            args.append("--debugger")

        if self.json_path is not None:
            args.append(str(self.json_path))
        else:
            args.append("--no-p4")

        args.append("--")
        args.extend(["--grpc-server-addr", f"127.0.0.1:{self.grpc_port}"])
        if self.cpu_port is not None:
            args.extend(["--cpu-port", str(self.cpu_port)])
        if self.priority_queues is not None:
            args.extend(["--priority-queues", str(self.priority_queues)])
        return args

    def _cleanup_legacy_log(self) -> None:
        if self.log_file.is_symlink():
            try:
                self.log_file.unlink()
            except OSError as exc:
                logger.warning("%s: cannot remove old log symlink: %s", self.name, exc)
        legacy = self.log_file.with_name("." + self.log_file.name + ".txt")
        try:
            legacy.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("%s: cannot remove legacy log %s: %s", self.name, legacy, exc)

    def start(self, controllers) -> None:
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self.console_log.parent.mkdir(parents=True, exist_ok=True)
        self.pcap_dump.mkdir(parents=True, exist_ok=True)
        self._cleanup_legacy_log()
        args = self._build_args()
        command = " ".join(args)
        logger.info("starting %s: %s", self.name, command)

        try:
            with open(self.log_file, "wb") as p4_log, open(
                self.console_log, "wb"
            ) as console:
                console.write((command + "\n").encode("utf-8"))
                console.flush()
                proc = subprocess.Popen(
                    args,
                    stdout=p4_log,
                    stderr=console,
                    start_new_session=True,
                )
        except OSError as exc:
            raise NetworkError(
                f"{self.name}: failed to start {self.sw_path}: {exc}"
            ) from exc

        with self._proc_lock:
            self.proc = proc

    def is_running(self) -> bool:
        with self._proc_lock:
            proc = self.proc
        return proc is not None and proc.poll() is None

    def _failure_tail(self) -> str:
        parts: list[str] = []
        for path in (self.console_log, self.log_file):
            tail = _tail(path)
            if tail:
                parts.append(f"{path.name}:\n{tail}")
        return "\n".join(parts)

    def wait_ready(self, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._proc_lock:
                proc = self.proc
            if proc is None:
                raise NetworkError(
                    f"{self.name}: process was not started; "
                    f"see {self.console_log}"
                )
            code = proc.poll()
            if code is not None:
                raise NetworkError(
                    f"{self.name}: exited with code {code} "
                    f"before gRPC port {self.grpc_port} was ready\n"
                    f"{self._failure_tail()}"
                )
            if _port_ready("127.0.0.1", self.grpc_port):
                return
            time.sleep(0.1)

        raise NetworkError(
            f"{self.name}: gRPC port {self.grpc_port} not ready after "
            f"{timeout:.1f}s; see {self.console_log} and {self.log_file}\n"
            f"{self._failure_tail()}"
        )

    def stop(self) -> None:
        with self._proc_lock:
            proc = self.proc
            self.proc = None
        if proc is None:
            self._cleanup_nanomsg()
            return
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    logger.warning("%s did not exit after SIGKILL", self.name)
        self._cleanup_nanomsg()

    def _cleanup_nanomsg(self) -> None:
        if self.nanomsg.startswith("ipc://"):
            try:
                Path(self.nanomsg[len("ipc://") :]).unlink(missing_ok=True)
            except OSError:
                pass

    def describe(self) -> None:
        print("**********")
        print(self.name)
        print(f"gRPC port: {self.grpc_port}")
        print(f"thrift port: {self.thrift_port}")
        print(f"device_id: {self.device_id}")
        print(f"p4 log: {self.log_file}")
        print(f"console log: {self.console_log}")
        print("**********")
