"""Mininet 网络构建器：把 ``TopologyPlan`` 变成运行中的网络。

Responsibilities:
    - 创建 Mininet 拓扑、交换机、主机与链路。
    - 启动 BMv2 进程并等待控制面就绪。
    - 默认由网络自身写 ``run.json``；内核接管写入时用
      ``write_run_json=False`` 关闭。

Boundaries:
    - 不编译 P4、不安装表项、不实现控制面协议。
    - 只在插件内部使用；核心通过 ``DataPlane`` 端口调用。

Thread safety:
    - 一个实例服务一次实验；``stop`` 可从信号处理器调用。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Self

from mininet.link import TCLink
from mininet.net import Mininet
from mininet.topo import Topo

from ...model.errors import NetworkError, PrerequisiteError
from ...model.plan import TopologyPlan
from .bmv2_switch import Bmv2Switch
from .host import P4Host
from .options import (
    DEFAULT_BMV2_EXE,
    DEFAULT_GRPC_BASE,
    DEFAULT_THRIFT_BASE,
)

logger = logging.getLogger("p4nest.plugins.mininet_bmv2")

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_HOST_COMMAND_TIMEOUT = 10.0
_HOST_OUTPUT_LIMIT = 64 * 1024


def _safe_name(name: str) -> bool:
    """返回名称是否安全（仅字母数字、下划线、点和连字符）。"""
    return bool(_SAFE_NAME_RE.match(name)) and name not in (".", "..")


def _port_available(port: int) -> bool:
    """返回 TCP 端口是否可绑定。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _option_port(options: Mapping[str, object], key: str, default: int) -> int:
    """读取并校验端口基准。"""
    value = options.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise NetworkError(f"option {key!r} must be an integer")
    if not 1 <= value <= 65535:
        raise NetworkError(f"option {key!r} must be within 1..65535")
    return value


def _option_optional_port(
    options: Mapping[str, object], key: str
) -> int | None:
    """读取可选的 1..65535 端口选项。"""
    value = options.get(key)
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= 65535
    ):
        raise NetworkError(
            f"option {key!r} must be an integer within 1..65535"
        )
    return value


def _option_priority_queues(
    options: Mapping[str, object],
) -> str | None:
    """读取可选的优先级队列配置。"""
    value = options.get("priority_queues")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise NetworkError(
            "option 'priority_queues' must be a string or integer"
        )
    text = str(value)
    if not text.strip():
        raise NetworkError("option 'priority_queues' must not be empty")
    return text


def _option_executable(options: Mapping[str, object]) -> str:
    """读取并校验 BMv2 可执行文件。"""
    value = options.get("bmv2_exe", DEFAULT_BMV2_EXE)
    if not isinstance(value, str) or not value.strip():
        raise NetworkError("option 'bmv2_exe' must be a non-empty string")
    return value


def _take_port(used: set[int], base: int) -> int:
    """分配下一个空闲端口。"""
    value = base
    while value in used:
        value += 1
    if value > 65535:
        raise NetworkError("no free port available")
    used.add(value)
    return value


def _resolve_switch_ports(
    plan: TopologyPlan, options: Mapping[str, object]
) -> dict[str, tuple[int, int]]:
    """按插件选项基准为每台交换机分配 gRPC/Thrift 端口。"""
    used: set[int] = set()
    grpc_base = _option_port(options, "grpc_base", DEFAULT_GRPC_BASE)
    thrift_base = _option_port(options, "thrift_base", DEFAULT_THRIFT_BASE)
    result: dict[str, tuple[int, int]] = {}
    for name in plan.topology.switches:
        result[name] = (
            _take_port(used, grpc_base),
            _take_port(used, thrift_base),
        )
    return result


class _PlanTopo(Topo):
    """把 ``TopologyPlan`` 翻译成 Mininet 拓扑。"""
    def __init__(
        self, plan: TopologyPlan, options: Mapping[str, object] | None = None
    ) -> None:
        """按计划添加交换机、主机与链路。

        Raises:
            NetworkError: 链路端点组合或端口配置不受支持。
        """
        Topo.__init__(self)
        settings = options or {}
        default_executable = _option_executable(settings)
        cpu_port = _option_optional_port(settings, "cpu_port")
        priority_queues = _option_priority_queues(settings)
        ports = _resolve_switch_ports(plan, settings)
        for name, switch in plan.switches.items():
            console_log = plan.log_dir / name / "console.log"
            grpc_port, thrift_port = ports[name]
            executable = default_executable
            self.addSwitch(
                name,
                cls=Bmv2Switch,
                sw_path=executable,
                json_path=switch.program,
                grpc_port=grpc_port,
                thrift_port=thrift_port,
                device_id=switch.device_id,
                log_file=switch.log_file,
                console_log=console_log,
                pcap_dump=switch.pcap_dump,
                log_level="info",
                cpu_port=cpu_port,
                priority_queues=priority_queues,
            )

        for name, host in plan.topology.hosts.items():
            kwargs = {"ip": host.ip}
            if host.mac:
                kwargs["mac"] = host.mac
            self.addHost(name, **kwargs)

        for link in plan.topology.links:
            a, b = link.a, link.b
            if a.kind == "host" and b.kind == "switch":
                self.addLink(
                    a.name,
                    b.name,
                    delay=link.latency,
                    bw=link.bandwidth,
                    port2=b.port,
                )
            elif a.kind == "switch" and b.kind == "host":
                self.addLink(
                    b.name,
                    a.name,
                    delay=link.latency,
                    bw=link.bandwidth,
                    port2=a.port,
                )
            elif a.kind == "switch" and b.kind == "switch":
                self.addLink(
                    a.name,
                    b.name,
                    delay=link.latency,
                    bw=link.bandwidth,
                    port1=a.port,
                    port2=b.port,
                )
            else:
                raise NetworkError(
                    f"unsupported link endpoints: {link.a} <-> {link.b}"
                )


class MininetNetwork:
    """一次 Mininet 实验的网络生命周期。"""
    _active_lock = threading.Lock()
    _active_network: MininetNetwork | None = None

    def __init__(
        self,
        plan: TopologyPlan,
        net: Mininet,
        switches: Mapping[str, Bmv2Switch],
        hosts: Mapping[str, P4Host],
        *,
        flows_path: str | Path | None = None,
        control_socket: str | Path | None = None,
        write_run_json: bool = True,
    ) -> None:
        """保存计划、Mininet 对象与运行目录。

        Args:
            plan: 后端中立的拓扑计划。
            net: 已构建但未启动的 Mininet 网络。
            switches: 交换机名到运行实例的映射。
            hosts: 主机名到运行实例的映射。
            flows_path: 可选初始 ``flows.json`` 路径。
            control_socket: 可选运行时控制 socket 路径。
            write_run_json: 是否由网络自身写 ``run.json``；内核接管时传
                ``False``。
        """
        self.plan = plan
        self.net = net
        self.switches = dict(switches)
        self.hosts = dict(hosts)
        self.log_dir = plan.log_dir
        self.pcap_dir = plan.pcap_dir
        self.flows_path = Path(flows_path).resolve() if flows_path is not None else None
        self.control_socket = str(control_socket) if control_socket is not None else None
        self._persist_run_json = write_run_json

        self._state = "NEW"
        self._lifecycle_lock = threading.RLock()
        self._serve_lock = threading.Lock()
        self._serving = False
        self._stop_event = threading.Event()
        self._started_at: str | None = None
        self._log_handler: logging.Handler | None = None

    @property
    def state(self) -> str:
        """返回网络生命周期状态。"""
        return self._state

    def start(self) -> None:
        """创建目录、启动网络，并按配置写 ``run.json``。

        Raises:
            PrerequisiteError: 环境不满足 Mininet 要求。
            NetworkError: Mininet 启动失败。
        """
        with self._lifecycle_lock:
            if self._state != "NEW":
                raise NetworkError(
                    f"cannot start network in state {self._state!r}"
                )
            self._state = "STARTING"
            try:
                self._claim_active()
                self._preflight()
                self._create_dirs()
                self._configure_logging()
                self._started_at = datetime.now(timezone.utc).isoformat()
                self._write_run_json("starting")
                self.net.start()
                self._run_host_commands()
                self._state = "STARTED"
                self._write_run_json("started")
                logger.info("network %s started", self.plan.topology.name)
            except BaseException:
                errors = self._stop_locked()
                self._state = "STOPPED"
                self._release_active()
                try:
                    self._write_run_json(
                        "error", error="; ".join(errors) or "start failed"
                    )
                except OSError:
                    logger.exception("failed to write run.json")
                finally:
                    self._teardown_logging()
                raise

    def wait_ready(self, timeout: float = 10.0) -> None:
        """等待所有交换机就绪。

        Raises:
            NetworkError: 网络未启动或交换机未就绪。
        """
        with self._lifecycle_lock:
            if self._state != "STARTED":
                raise NetworkError(
                    f"cannot wait for readiness in state {self._state!r}"
                )

        deadline = time.monotonic() + timeout
        try:
            for switch in self.switches.values():
                remaining = max(0.1, deadline - time.monotonic())
                switch.wait_ready(remaining)
        except BaseException:
            logger.exception("network readiness failed")
            self.stop()
            raise

    def wait_forever(self, poll_interval: float = 1.0) -> None:
        """阻塞运行，直到 ``stop`` 或收到信号。

        Raises:
            NetworkError: 状态非法、交换机提前退出或停止失败。
        """
        with self._serve_lock:
            if self._serving:
                raise NetworkError("wait_forever() is already running")
            self._serving = True

        with self._lifecycle_lock:
            if self._state != "STARTED":
                self._serving = False
                raise NetworkError(
                    f"cannot wait forever in state {self._state!r}"
                )

        old_handlers: dict[int, object] = {}
        error: Exception | None = None

        def _handle_signal(signum, frame) -> None:
            """收到终止信号时设置停止事件。"""
            self._stop_event.set()

        try:
            if threading.current_thread() is threading.main_thread():
                for sig in (signal.SIGINT, signal.SIGTERM):
                    old_handlers[sig] = signal.getsignal(sig)
                    signal.signal(sig, _handle_signal)

            while not self._stop_event.wait(poll_interval):
                for switch in self.switches.values():
                    if not switch.is_running():
                        raise NetworkError(
                            f"{switch.name} exited unexpectedly; "
                            f"see {switch.console_log}"
                        )
        except NetworkError as exc:
            error = exc
        finally:
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)
            with self._serve_lock:
                self._serving = False
            try:
                self.stop()
            except NetworkError as exc:
                if error is None:
                    error = exc

        if error is not None:
            raise error

    def stop(self) -> None:
        """停止网络，并按配置写 ``run.json``；幂等。

        Raises:
            NetworkError: 停止过程中有资源清理失败。
        """
        self._stop_event.set()
        with self._lifecycle_lock:
            if self._state == "STOPPED":
                return
            self._state = "STOPPING"
            errors = self._stop_locked()
            self._state = "STOPPED"
            try:
                self._write_run_json(
                    "error" if errors else "stopped",
                    error="; ".join(errors) if errors else None,
                )
            except OSError:
                logger.exception("failed to write run.json")
            self._release_active()
            self._teardown_logging()
            if errors:
                raise NetworkError("; ".join(errors))

    def _stop_locked(self) -> list[str]:
        """停止所有交换机与 Mininet，返回错误列表。"""
        errors: list[str] = []
        for switch in self.switches.values():
            try:
                switch.stop()
            except Exception as exc:
                errors.append(f"{switch.name}: {exc}")
                logger.exception("failed to stop %s", switch.name)
        try:
            self.net.stop()
        except Exception as exc:
            errors.append(f"mininet: {exc}")
            logger.exception("failed to stop mininet")
        return errors

    def _claim_active(self) -> None:
        """登记本进程的活动网络。

        Raises:
            PrerequisiteError: 已有活动网络。
        """
        with MininetNetwork._active_lock:
            if MininetNetwork._active_network is not None:
                raise PrerequisiteError(
                    "another MininetNetwork is already active in this process"
                )
            MininetNetwork._active_network = self

    def _release_active(self) -> None:
        """释放活动网络登记。"""
        with MininetNetwork._active_lock:
            if MininetNetwork._active_network is self:
                MininetNetwork._active_network = None

    def _preflight(self) -> None:
        """检查 root、tc、可执行文件、端口与名称安全。

        Raises:
            PrerequisiteError: 环境不满足要求。
        """
        if os.geteuid() != 0:
            raise PrerequisiteError("Mininet requires root privileges")
        if shutil.which("tc") is None:
            raise PrerequisiteError("tc is required by TCLink")

        for name, runtime in self.switches.items():
            if not _safe_name(name):
                raise PrerequisiteError(f"unsafe switch name: {name!r}")
            executable = runtime.sw_path
            resolved = (
                executable
                if os.path.isabs(executable)
                else shutil.which(executable)
            )
            if not resolved or not os.access(resolved, os.X_OK):
                raise PrerequisiteError(
                    f"{name}: bmv2 executable not found or not executable: "
                    f"{executable}"
                )
            if "grpc" not in Path(resolved).name:
                raise PrerequisiteError(
                    f"{name}: only simple_switch_grpc is supported in v1 "
                    f"(got {resolved})"
                )
            if runtime.json_path is not None and not runtime.json_path.is_file():
                raise PrerequisiteError(
                    f"{name}: JSON program does not exist: {runtime.json_path}"
                )
            for label, port in (
                ("gRPC", runtime.grpc_port),
                ("thrift", runtime.thrift_port),
            ):
                if not _port_available(port):
                    raise PrerequisiteError(
                        f"{name}: {label} port {port} is already in use"
                    )

        for name in self.plan.topology.hosts:
            if not _safe_name(name):
                raise PrerequisiteError(f"unsafe host name: {name!r}")

        for link in self.plan.topology.links:
            if link.bandwidth is not None and link.bandwidth > 1000:
                logger.warning(
                    "link %s <-> %s bandwidth %s exceeds TCLink's typical "
                    "1000 Mbit limit",
                    link.a,
                    link.b,
                    link.bandwidth,
                )

    def _create_dirs(self) -> None:
        """创建日志、抓包与交换机目录。

        Raises:
            PrerequisiteError: 目录无法创建。
        """
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self.pcap_dir.mkdir(parents=True, exist_ok=True)
            (self.log_dir / "hosts").mkdir(parents=True, exist_ok=True)
            for name in self.switches:
                (self.log_dir / name).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise PrerequisiteError(
                f"cannot create log/pcap directories: {exc}"
            ) from exc

    def _configure_logging(self) -> None:
        """安装本次运行的 p4nest 文件日志处理器。"""
        logger_obj = logging.getLogger("p4nest")
        for handler in list(logger_obj.handlers):
            if getattr(handler, "_p4nest_owned", False):
                logger_obj.removeHandler(handler)
                handler.close()

        handler = logging.FileHandler(
            self.log_dir / "p4nest.log", mode="w", encoding="utf-8"
        )
        handler.setLevel(logging.INFO)
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s %(message)s"
            )
        )
        handler._p4nest_owned = True  # type: ignore[attr-defined]
        logger_obj.addHandler(handler)
        logger_obj.setLevel(logging.INFO)
        self._log_handler = handler

    def _teardown_logging(self) -> None:
        """移除并关闭本次运行的日志处理器。"""
        handler = self._log_handler
        if handler is None:
            return
        logger_obj = logging.getLogger("p4nest")
        logger_obj.removeHandler(handler)
        handler.close()
        self._log_handler = None

    def _run_host_commands(self) -> None:
        """在主机命名空间内执行拓扑声明的命令。"""
        hosts_dir = self.log_dir / "hosts"
        for name, host_spec in self.plan.topology.hosts.items():
            if not host_spec.commands:
                continue
            host = self.hosts[name]
            path = hosts_dir / f"{name}.log"
            with open(path, "w", encoding="utf-8") as log_file:
                for command in host_spec.commands:
                    log_file.write(f"$ {command}\n")
                    log_file.flush()
                    timed_out = False
                    rc = -1
                    output = ""
                    try:
                        proc = host.popen(
                            command,
                            shell=True,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            preexec_fn=os.setpgrp,
                        )
                        try:
                            output, _ = proc.communicate(
                                timeout=_HOST_COMMAND_TIMEOUT
                            )
                            rc = proc.returncode
                        except subprocess.TimeoutExpired:
                            timed_out = True
                            try:
                                os.killpg(proc.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                            output = proc.communicate()[0] or ""
                    except OSError as exc:
                        output = str(exc)

                    if output:
                        log_file.write(output[:_HOST_OUTPUT_LIMIT])
                        if len(output) > _HOST_OUTPUT_LIMIT:
                            log_file.write("\n[truncated]\n")
                        if not output.endswith("\n"):
                            log_file.write("\n")
                    log_file.write(
                        f"[rc={rc}{' timeout' if timed_out else ''}]\n"
                    )
                    log_file.flush()
                    if timed_out or rc != 0:
                        logger.warning(
                            "%s command failed or timed out: %s",
                            name,
                            command,
                        )

    def _host_interface(self, name: str) -> str:
        """返回主机默认接口名；未启动时回退到 ``eth0``。"""
        if self._state != "STARTED" or name not in self.hosts:
            return "eth0"
        intf = self.hosts[name].defaultIntf()
        return intf.name if intf is not None else "eth0"

    def _write_run_json(
        self, status: str, error: str | None = None
    ) -> None:
        """按配置原子写入 ``run.json``。"""
        if not self._persist_run_json:
            return
        if not self.log_dir.exists():
            return
        switches: dict[str, dict[str, object]] = {}
        for name, switch in self.plan.switches.items():
            runtime = self.switches[name]
            program = switch.program_plan
            switches[name] = {
                "grpc_port": runtime.grpc_port,
                "thrift_port": runtime.thrift_port,
                "device_id": runtime.device_id,
                "program": program.name if program is not None else None,
                "group": switch.group,
                "pid": runtime.process_pid,
                "p4info_path": (
                    str(program.p4info_path) if program is not None else None
                ),
                "json_path": (
                    str(program.json_path) if program is not None else None
                ),
                "log_file": str(switch.log_file),
                "console_log": str(self.log_dir / name / "console.log"),
            }
        data = {
            "topology": str(self.plan.topology.source),
            "topology_name": self.plan.topology.name,
            "run_id": self.log_dir.name,
            "status": status,
            "started_at": self._started_at,
            "finished_at": (
                datetime.now(timezone.utc).isoformat()
                if status in ("stopped", "error")
                else None
            ),
            "workdir": str(self.plan.workdir),
            "build_dir": str(self.plan.build_dir),
            "log_dir": str(self.log_dir),
            "pcap_dir": str(self.pcap_dir),
            "flows_path": str(self.flows_path) if self.flows_path is not None else None,
            "control_socket": self.control_socket,
            "error": error,
            "switches": switches,
            "hosts": {
                name: {
                    "ip": host.ip,
                    "mac": host.mac,
                    "pid": getattr(self.hosts.get(name), "pid", None),
                    "interface": self._host_interface(name),
                    "log_file": str(
                        self.log_dir / "hosts" / f"{name}.log"
                    ),
                }
                for name, host in self.plan.topology.hosts.items()
            },
        }
        tmp = self.log_dir / "run.json.tmp"
        tmp.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, self.log_dir / "run.json")

    def __enter__(self) -> Self:
        """进入上下文并返回自身。"""
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        """退出上下文并停止网络。"""
        self.stop()


def build_network(
    plan: TopologyPlan,
    *,
    flows_path: str | Path | None = None,
    control_socket: str | Path | None = None,
    options: Mapping[str, object] | None = None,
    write_run_json: bool = True,
) -> MininetNetwork:
    """按计划构建并返回 ``MininetNetwork``。

    Args:
        plan: 后端中立的拓扑计划。
        flows_path: 可选初始 ``flows.json``。
        control_socket: 可选运行时控制 socket。
        options: 已由插件校验的选项；缺省使用 BMv2 默认值。
        write_run_json: 是否由网络自身写 ``run.json``；内核接管时传
            ``False``。

    Raises:
        NetworkError: 节点名不安全、端口重复或链路配置非法。
    """
    for name in list(plan.switches) + list(plan.topology.hosts):
        if not _safe_name(name):
            raise NetworkError(f"unsafe node name: {name!r}")
    topo = _PlanTopo(plan, options)
    net = Mininet(
        topo=topo,
        link=TCLink,
        host=P4Host,
        switch=Bmv2Switch,
        controller=None,
    )
    switches = {name: net.get(name) for name in plan.switches}
    hosts = {name: net.get(name) for name in plan.topology.hosts}
    return MininetNetwork(
        plan,
        net,
        switches,
        hosts,
        flows_path=flows_path,
        control_socket=control_socket,
        write_run_json=write_run_json,
    )
