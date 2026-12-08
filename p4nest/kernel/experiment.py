"""实验内核：按固定顺序编排生命周期，并在失败时逆序回滚。

Responsibilities:
    - 维护状态机与资源清理栈。
    - 只通过契约调用插件的四个端口。
    - 在每次状态转换时触发 ``run.json`` 写入。

Boundaries:
    - 不 import 具体插件、Mininet、gRPC 或 p4。
    - 不实现编译、抓包、表项编码；这些属于核心服务与插件。
    - 不决定配置文件格式；只接受已校验的 ``LabConfig``。

Thread safety:
    - 同一进程只允许一个活动实验，由非阻塞锁保证。
    - ``stop()`` 可从任意线程调用；清理回调必须幂等。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, NoReturn

from ..contracts.controlplane import ControlChannel
from ..contracts.dataplane import DataPlaneHandle, DataPlaneRequest
from ..contracts.plugin import EnvironmentPlugin
from ..model.run import RunRecord, RunStore
from ..model.runtime import HostRuntime, SwitchRuntime
from .capabilities import ensure_switch_types
from .config import LabConfig
from .errors import (
    CapabilityError,
    ExperimentBusyError,
    InvalidStateTransition,
    KernelError,
)
from .state import ExperimentState, StateMachine

logger = logging.getLogger("p4nest.kernel")


def _now() -> str:
    """返回带时区的 ISO 8601 时间。"""
    return datetime.now(timezone.utc).isoformat()


def _path_str(value: Path | str | None) -> str | None:
    """把可选路径转成字符串。"""
    return str(value) if value is not None else None


class ExperimentKernel:
    """编排一次实验的资源与状态。

    Args:
        plugin: 已通过注册表校验的环境插件。
        config: 已校验的配置；插件选项应已由 ``validate_options`` 归一化。
        topology: 可选拓扑；用于 ``run.json`` 与数据面请求。
        run_store: 可选运行记录写入器。
        run_id: 运行标识；默认取 ``log_dir`` 的目录名。

    Invariants:
        - 状态单向推进，失败进入 ``FAILED`` 后只能清理。
        - 清理顺序与资源创建顺序相反；清理错误不覆盖原始错误。
        - ``stop()`` 幂等；结束后释放内核锁。
    """

    def __init__(
        self,
        plugin: EnvironmentPlugin,
        config: LabConfig,
        *,
        topology: Any | None = None,
        run_store: RunStore | None = None,
        run_id: str | None = None,
    ) -> None:
        """保存插件、配置与可选的运行记录写入器。"""
        self._plugin = plugin
        self._config = config
        self._topology = topology
        self._run_store = run_store
        self._run_id = run_id or (
            Path(config.log_dir).name if config.log_dir is not None else "run"
        )
        self._started_at = _now()
        self._state = StateMachine()
        self._plan: Any | None = None
        self._report: Any | None = None
        self._artifacts: Any | None = None
        self._handle: DataPlaneHandle | None = None
        self._channels: dict[str, ControlChannel] = {}
        self._cleanups: list[tuple[str, Callable[[], None]]] = []
        self._error: str | None = None
        self._busy = False
        self._lock = threading.RLock()

    @property
    def state(self) -> ExperimentState:
        """返回当前生命周期状态。"""
        return self._state.state

    @property
    def plan(self) -> Any | None:
        """返回绑定后的编排计划。"""
        return self._plan

    @property
    def report(self) -> Any | None:
        """返回构建报告。"""
        return self._report

    @property
    def handle(self) -> DataPlaneHandle | None:
        """返回已启动的数据面句柄。"""
        return self._handle

    @property
    def channels(self) -> Mapping[str, ControlChannel]:
        """返回交换机名到控制通道的只读映射。"""
        return MappingProxyType(dict(self._channels))

    @property
    def info(self) -> Any | None:
        """返回数据面运行信息；未启动时为 None。"""
        return self._handle.info if self._handle is not None else None

    @property
    def error(self) -> str | None:
        """返回导致失败的错误摘要。"""
        return self._error

    @property
    def run_store(self) -> RunStore | None:
        """返回运行记录写入器。"""
        return self._run_store

    @property
    def run_id(self) -> str:
        """返回本次运行标识。"""
        return self._run_id

    @property
    def busy(self) -> bool:
        """返回是否已有活动实验。"""
        return self._busy

    def bind_plan(self, topology: Any, plan: Any | None = None) -> None:
        """记录计划并进入 ``PLANNED``。

        Args:
            topology: 本次实验的拓扑。
            plan: 后端中立的编排计划。

        Raises:
            ExperimentBusyError: 已有活动实验。
            InvalidStateTransition: 当前状态不允许进入 ``PLANNED``。
            UnsupportedSwitchTypeError: 计划中的类型未被插件声明。
        """
        with self._lock:
            if self._busy:
                raise ExperimentBusyError(
                    "another experiment is still active; stop it before starting"
                )
            if plan is not None:
                ensure_switch_types(plan, self._plugin.manifest)
            self._topology = topology
            self._plan = plan
            self._state.advance(ExperimentState.PLANNED)
            self._busy = True
        self._persist("planned")

    def mark_built(self, report: Any = None, artifacts: Any = None) -> None:
        """记录构建结果并进入 ``BUILT``。

        Args:
            report: 后端构建报告；内核不解释。
            artifacts: 编译产物。单台交换机共用同一份时传单个对象；
                各交换机程序不同时传 ``{交换机名: 产物}`` 映射。

        Raises:
            InvalidStateTransition: 当前状态不是 ``PLANNED``。
        """
        self._state.advance(ExperimentState.BUILT)
        self._report = report
        self._artifacts = artifacts
        self._persist("built")

    def start(self) -> None:
        """启动数据面并进入 ``STARTED``。

        Raises:
            CapabilityError: 插件没有数据面端口。
            InvalidStateTransition: 当前状态不是 ``BUILT``。
            DataPlaneError: 插件启动失败；内核回滚并重新抛出。
        """
        dataplane = self._plugin.dataplane()
        if dataplane is None:
            self._fail_capability(
                "dataplane",
                f"plugin {self._plugin.manifest.name!r} has no dataplane port",
            )
        request = self._dataplane_request()
        handle = self._step(
            ExperimentState.STARTED, lambda: dataplane.start(request)
        )
        if handle is None:
            raise KernelError("dataplane.start() returned no handle")
        self._handle = handle
        self._push_cleanup("dataplane.stop", handle.stop)
        self._persist("starting")

    def wait_ready(self, timeout: float | None = None) -> None:
        """等待数据面就绪并进入 ``READY``。

        Args:
            timeout: 最长等待秒数；默认取 ``LabConfig.timeout``。

        Raises:
            DataPlaneError: 超时或交换机未就绪；内核回滚并重新抛出。
        """
        seconds = self._config.timeout if timeout is None else timeout
        self._step(
            ExperimentState.READY,
            lambda: self._require_handle().wait_ready(seconds),
        )
        self._persist("started")

    def connect(self) -> None:
        """为每台交换机打开并连接控制通道，进入 ``CONNECTED``。

        Raises:
            CapabilityError: 插件没有控制面端口。
            ControlPlaneError: 任一通道连接失败；内核回滚并重新抛出。
        """
        controlplane = self._plugin.controlplane()
        if controlplane is None:
            self._fail_capability(
                "controlplane",
                f"plugin {self._plugin.manifest.name!r} has no controlplane port",
            )
        options = self._config.plugin_options

        def action() -> None:
            """逐台交换机打开并连接控制通道。"""
            handle = self._require_handle()
            for name, runtime in handle.info.switches.items():
                channel = controlplane.open(runtime.control, options)
                self._channels[name] = channel
                self._push_cleanup(f"channel.close:{name}", channel.close)
                channel.connect()

        self._step(ExperimentState.CONNECTED, action)
        self._persist("started")

    def install(self) -> None:
        """在每条通道上安装已编译 pipeline，进入 ``INSTALLED``。

        Raises:
            KernelError: 没有可安装的产物。
            ControlPlaneError: 任一交换机拒绝；内核回滚并重新抛出。
        """
        def action() -> None:
            """按交换机取产物并安装 pipeline；映射中缺席的交换机跳过。"""
            artifacts = self._artifacts
            if artifacts is None:
                raise KernelError("pipeline artifacts are not available")
            if isinstance(artifacts, Mapping):
                for name, channel in self._channels.items():
                    pipeline = artifacts.get(name)
                    if pipeline is None:
                        continue
                    channel.install_pipeline(pipeline)
                return
            for channel in self._channels.values():
                channel.install_pipeline(artifacts)

        self._step(ExperimentState.INSTALLED, action)
        self._persist("started")

    def apply(self, applier: Callable[[Mapping[str, ControlChannel]], Any]) -> None:
        """调用核心流表服务应用表项，进入 ``FLOWS_APPLIED``。

        Args:
            applier: 接收只读通道映射的调用方；返回值被忽略。

        Raises:
            Exception: 原样重新抛出 ``applier`` 的异常，内核先回滚。
        """
        channels = MappingProxyType(dict(self._channels))
        self._step(ExperimentState.FLOWS_APPLIED, lambda: applier(channels))
        self._persist("started")

    def serve(self) -> None:
        """阻塞运行数据面，直到 ``stop()`` 或致命错误。

        Raises:
            InvalidStateTransition: 当前状态不是 ``FLOWS_APPLIED``。
            Exception: 原样重新抛出数据面的致命错误；内核先回滚。
        """
        if not self._state.can(ExperimentState.SERVING):
            raise InvalidStateTransition(self._state.state, ExperimentState.SERVING)
        handle = self._require_handle()
        self._state.advance(ExperimentState.SERVING)
        self._persist("started")
        try:
            handle.serve()
        except Exception as exc:
            if self._state.state is not ExperimentState.STOPPED:
                self._fail(exc)
            raise

    def stop(self) -> None:
        """逆序清理资源并进入 ``STOPPED``；幂等。

        Note:
            清理错误写入 ``error`` 与日志，但不覆盖原始异常。
        """
        with self._lock:
            if self._state.state is ExperimentState.STOPPED:
                return
            if self._state.state is not ExperimentState.STOPPING:
                self._state.advance(ExperimentState.STOPPING)
            cleanups = list(reversed(self._cleanups))
            self._cleanups.clear()

        errors: list[str] = []
        for label, callback in cleanups:
            try:
                callback()
            except Exception as exc:
                logger.exception("cleanup failed: %s", label)
                errors.append(f"{label}: {exc}")

        if errors:
            summary = "; ".join(errors)
            self._error = f"{self._error}; {summary}" if self._error else summary

        self._state.advance(ExperimentState.STOPPED)
        self._busy = False
        self._persist("error" if self._error else "stopped", suppress=True)

    def _step(self, target: ExperimentState, action: Callable[[], Any]) -> Any:
        """校验转换、执行动作，失败时回滚并重新抛出。"""
        if not self._state.can(target):
            raise InvalidStateTransition(self._state.state, target)
        try:
            result = action()
        except Exception as exc:
            self._fail(exc)
            raise
        self._state.advance(target)
        return result

    def _fail(self, exc: Exception) -> None:
        """进入 ``FAILED``、记录错误并清理已建资源。"""
        self._error = str(exc) or exc.__class__.__name__
        if self._state.can(ExperimentState.FAILED):
            self._state.advance(ExperimentState.FAILED)
        self._persist("error", suppress=True)
        self.stop()

    def _fail_capability(self, capability: str, message: str) -> NoReturn:
        """记录缺失能力、清理并抛出 ``CapabilityError``。"""
        exc = CapabilityError(message, missing=(capability,))
        self._fail(exc)
        raise exc

    def _require_handle(self) -> DataPlaneHandle:
        """返回已启动的数据面句柄。"""
        if self._handle is None:
            raise KernelError("data plane is not started")
        return self._handle

    def _push_cleanup(self, label: str, callback: Callable[[], None]) -> None:
        """登记一个逆序执行的清理动作。"""
        self._cleanups.append((label, callback))

    def _dataplane_request(self) -> DataPlaneRequest:
        """把配置与计划组装成数据面请求。"""
        run_dir = (
            Path(self._config.workdir)
            if self._config.workdir is not None
            else Path.cwd()
        )
        log_dir = (
            Path(self._config.log_dir)
            if self._config.log_dir is not None
            else run_dir / "logs" / self._run_id
        )
        pcap_dir = (
            Path(self._config.pcap_dir)
            if self._config.pcap_dir is not None
            else run_dir / "pcaps"
        )
        flows_path = (
            Path(self._config.flows) if self._config.flows is not None else None
        )
        control_socket = (
            Path(self._config.control_socket)
            if self._config.control_socket is not None
            else None
        )
        return DataPlaneRequest(
            plan=self._plan,
            run_dir=run_dir,
            log_dir=log_dir,
            pcap_dir=pcap_dir,
            flows_path=flows_path,
            control_socket=control_socket,
            options=self._config.plugin_options,
        )

    def _persist(self, status: str, *, suppress: bool = False) -> None:
        """在状态转换后写入运行记录。"""
        if self._run_store is None or self._topology is None:
            return
        try:
            self._run_store.save(self._record(status))
        except Exception:
            logger.exception("failed to write run.json")
            if not suppress:
                raise

    def _record(self, status: str) -> RunRecord:
        """把当前状态投影成 ``RunRecord``。"""
        return RunRecord(
            topology=str(getattr(self._topology, "source", "") or ""),
            topology_name=str(getattr(self._topology, "name", "") or ""),
            run_id=self._run_id,
            status=status,
            plugin=self._plugin.manifest.name,
            contract_version=self._plugin.manifest.contract_version,
            started_at=self._started_at,
            finished_at=_now() if status in ("stopped", "error") else None,
            workdir=_path_str(self._config.workdir),
            build_dir=_path_str(self._config.build_dir),
            log_dir=_path_str(self._config.log_dir),
            pcap_dir=_path_str(self._config.pcap_dir),
            flows_path=_path_str(self._config.flows),
            control_socket=_path_str(self._config.control_socket),
            error=self._error,
            switches=self._switch_records(),
            hosts=self._host_records(),
        )

    def _switch_records(self) -> dict[str, dict[str, Any]]:
        """从 ``DataPlaneInfo`` 提取交换机运行字段，并回填计划中的兼容字段。"""
        info = self.info
        if info is None:
            return {}
        planned = getattr(self._plan, "switches", {}) or {}
        records: dict[str, dict[str, Any]] = {}
        for name, runtime in info.switches.items():
            records[name] = _switch_record(runtime, planned.get(name))
        return records

    def _host_records(self) -> dict[str, dict[str, Any]]:
        """合并数据面主机记录与拓扑中的 IP/MAC。"""
        info = self.info
        records: dict[str, dict[str, Any]] = {}
        if info is not None:
            for name, runtime in info.hosts.items():
                records[name] = _host_record(runtime)
        for name, host in (getattr(self._topology, "hosts", {}) or {}).items():
            record = records.setdefault(name, {})
            record.setdefault("ip", getattr(host, "ip", None))
            record.setdefault("mac", getattr(host, "mac", None))
        return records


def _switch_record(
    runtime: SwitchRuntime, planned: Any | None = None
) -> dict[str, Any]:
    """把一台交换机的运行记录转成可 JSON 化的字典。

    Args:
        runtime: 数据面回填的运行时记录。
        planned: 可选的计划交换机；用于补齐旧 ``run.json`` 的
            ``program``/``p4info_path`` 等兼容字段。

    Returns:
        可直接写入 ``run.json`` 的交换机字典。
    """
    metadata = dict(runtime.metadata)
    switch_type = metadata.pop("switch_type", None)
    record: dict[str, Any] = {
        "switch_type": switch_type,
        "device_id": runtime.control.device_id,
        "control": {
            "kind": runtime.control.kind,
            "address": runtime.control.address,
            "device_id": runtime.control.device_id,
        },
        "pid": runtime.pid,
        "log_file": _path_str(runtime.log_file),
        "console_log": _path_str(runtime.console_log),
    }
    record.update(metadata)
    if planned is not None:
        program = getattr(planned, "program_plan", None)
        record.setdefault("program", getattr(program, "name", None))
        record.setdefault("group", getattr(planned, "group", None))
        record.setdefault(
            "p4info_path", _path_str(getattr(program, "p4info_path", None))
        )
        record.setdefault(
            "json_path", _path_str(getattr(program, "json_path", None))
        )
    return record


def _host_record(runtime: HostRuntime) -> dict[str, Any]:
    """把一台主机的运行记录转成可 JSON 化的字典。"""
    return {
        "pid": runtime.pid,
        "interface": runtime.interface,
        "log_file": _path_str(runtime.log_file),
    }
