"""mininet-bmv2 探针端口：命令调用与错误翻译。"""

from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from p4nest.contracts.errors import ProbeError
from p4nest.contracts.probe import Probe, ProbeContext
from p4nest.contracts.traffic import CaptureRequest, Packet
from p4nest.model.runtime import HostRuntime
from p4nest.plugins.mininet_bmv2 import probe as probe_module
from p4nest.plugins.mininet_bmv2.probe import MininetProbe

REPO_ROOT = Path(__file__).resolve().parents[3]


class FakeStream:
    """提供 tcpdump stderr 的最小读取接口。"""

    def __init__(self, data: bytes) -> None:
        self._buffer = io.BytesIO(data)

    def read(self) -> bytes:
        return self._buffer.read()


class FakeProcess:
    """记录 communicate/terminate/kill 的假子进程。"""

    def __init__(
        self,
        *,
        returncode: int = 0,
        stderr: bytes = b"",
        running: bool = False,
        timeouts: int = 0,
    ) -> None:
        self.returncode = returncode
        self._stderr_data = stderr
        self.stderr = FakeStream(stderr)
        self._running = running
        self._timeouts = timeouts
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return None if self._running else self.returncode

    def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
        if self._timeouts:
            self._timeouts -= 1
            raise subprocess.TimeoutExpired("tcpdump", timeout)
        self._running = False
        return b"", self._stderr_data

    def terminate(self) -> None:
        self.terminated = True
        self._running = False

    def kill(self) -> None:
        self.killed = True
        self._running = False


def make_context(
    tmp_path: Path, *, interface: str | None = "h1-eth0", pid: int | None = 101
) -> ProbeContext:
    return ProbeContext(
        run_dir=tmp_path,
        log_dir=tmp_path / "run",
        pcap_dir=tmp_path / "run" / "traffic",
        hosts={"h1": HostRuntime(name="h1", pid=pid, interface=interface)},
        options={},
    )


def make_request(tmp_path: Path, *, count: int = 1) -> CaptureRequest:
    return CaptureRequest(
        host="h1",
        filter="ip",
        count=count,
        timeout=2.0,
        pcap_path=tmp_path / "run" / "traffic" / "capture.pcap",
    )


def test_probe_matches_the_contract() -> None:
    assert isinstance(MininetProbe(), Probe)


def test_check_reports_missing_commands(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(probe_module.shutil, "which", lambda name: None)

    diagnostics = MininetProbe().check(make_context(tmp_path))

    assert {item.code for item in diagnostics} == {"missing-command"}


def test_check_reports_host_without_interface(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(probe_module.shutil, "which", lambda name: f"/usr/bin/{name}")

    diagnostics = MininetProbe().check(make_context(tmp_path, interface=None))

    assert [item.code for item in diagnostics] == ["host-interface-missing"]


def test_check_returns_empty_when_environment_is_ready(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(probe_module.shutil, "which", lambda name: f"/usr/bin/{name}")

    assert MininetProbe().check(make_context(tmp_path)) == ()


def test_start_capture_builds_tcpdump_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    commands: list[list[str]] = []
    process = FakeProcess(running=True)

    monkeypatch.setattr(probe_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(probe_module.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        probe_module.subprocess,
        "Popen",
        lambda command, **kwargs: commands.append(command) or process,
    )

    request = make_request(tmp_path)
    MininetProbe().start_capture(make_context(tmp_path), request)

    assert commands == [
        [
            "/usr/bin/mnexec",
            "-a",
            "101",
            "tcpdump",
            "-i",
            "h1-eth0",
            "-c",
            "1",
            "-U",
            "-Q",
            "in",
            "-w",
            str(request.pcap_path),
            "ip",
        ]
    ]


def test_start_capture_requires_mnexec(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(probe_module.shutil, "which", lambda name: None)

    with pytest.raises(ProbeError, match="mnexec"):
        MininetProbe().start_capture(make_context(tmp_path), make_request(tmp_path))


def test_start_capture_rejects_unknown_host(tmp_path: Path) -> None:
    request = CaptureRequest(host="nope", filter="ip", pcap_path=tmp_path / "x.pcap")

    with pytest.raises(ProbeError, match="unknown host"):
        MininetProbe().start_capture(make_context(tmp_path), request)


def test_start_capture_translates_early_exit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    process = FakeProcess(returncode=1, stderr=b"tcpdump: no such device")

    monkeypatch.setattr(probe_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(probe_module.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(probe_module.subprocess, "Popen", lambda *args, **kwargs: process)

    with pytest.raises(ProbeError, match="failed to start"):
        MininetProbe().start_capture(make_context(tmp_path), make_request(tmp_path))


def test_capture_stop_reports_count_from_tcpdump(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    process = FakeProcess(
        running=True,
        stderr=b"2 packets captured\n2 packets received by filter\n",
    )
    monkeypatch.setattr(probe_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(probe_module.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(probe_module.subprocess, "Popen", lambda *args, **kwargs: process)

    request = make_request(tmp_path, count=2)
    handle = MininetProbe().start_capture(make_context(tmp_path), request)
    assert request.pcap_path is not None
    request.pcap_path.write_bytes(b"pcap")

    result = handle.stop()

    assert result.received_count == 2
    assert result.pcap_path == request.pcap_path
    assert result.errors == ()


def test_capture_stop_terminates_on_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    process = FakeProcess(running=True, timeouts=1)
    monkeypatch.setattr(probe_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(probe_module.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(probe_module.subprocess, "Popen", lambda *args, **kwargs: process)

    handle = MininetProbe().start_capture(make_context(tmp_path), make_request(tmp_path))

    result = handle.stop()

    assert process.terminated is True
    assert "capture timeout" in result.errors


def test_capture_stop_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    process = FakeProcess(running=True)
    monkeypatch.setattr(probe_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(probe_module.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(probe_module.subprocess, "Popen", lambda *args, **kwargs: process)

    handle = MininetProbe().start_capture(make_context(tmp_path), make_request(tmp_path))

    assert handle.stop() == handle.stop()


def test_send_from_host_runs_inject_module_in_namespace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    commands: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(probe_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(probe_module.subprocess, "run", fake_run)

    MininetProbe().send_from_host(
        make_context(tmp_path), "h1", Packet(b"\x00\x01"), 1.0
    )

    assert commands[0][:5] == [
        "/usr/bin/mnexec",
        "-a",
        "101",
        sys.executable,
        "-m",
    ]
    assert commands[0][5:7] == ["p4nest.plugins.mininet_bmv2.probe", "h1-eth0"]
    assert not Path(commands[0][7]).exists()


def test_send_from_host_translates_nonzero_exit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(command, 1, b"", b"permission denied")

    monkeypatch.setattr(probe_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(probe_module.subprocess, "run", fake_run)

    with pytest.raises(ProbeError, match="permission denied"):
        MininetProbe().send_from_host(
            make_context(tmp_path), "h1", Packet(b"\x00\x01"), 1.0
        )


def test_send_from_host_translates_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fake_run(command: list[str], **kwargs: Any) -> None:
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(probe_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(probe_module.subprocess, "run", fake_run)

    with pytest.raises(ProbeError, match="timed out"):
        MininetProbe().send_from_host(
            make_context(tmp_path), "h1", Packet(b"\x00\x01"), 1.0
        )


def test_importing_probe_does_not_load_backends() -> None:
    code = (
        "import sys\n"
        "import p4nest.plugins.mininet_bmv2.probe\n"
        "loaded = [m for m in ('mininet', 'grpc', 'p4') if m in sys.modules]\n"
        "assert not loaded, loaded\n"
        "assert 'p4nest.traffic' not in sys.modules\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        check=False,
        text=True,
        cwd=REPO_ROOT,
    )

    assert result.returncode == 0, result.stdout + result.stderr
