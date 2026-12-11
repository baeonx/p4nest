"""外壳门面：Lab 生命周期、计划适配与错误翻译。

Responsibilities:
    - 选择插件，构建产物，驱动实验内核。
    - 保留旧 build/start/connect 方法作为 Mininet 兼容路径。
    - 为内核生成安装产物，并把契约错误翻译成 legacy 异常。

Boundaries:
    - 不直接 import Mininet、gRPC 或 P4Runtime。
    - 不实现编译、网络或表项编码。

Thread safety:
    - 每个 ``Lab`` 实例只服务一次实验；不保证并发调用。
"""

from __future__ import annotations

import logging
import warnings
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Self

from ..build import BuildManager, BuildReport
from ..contracts.compiler import Compiler, CompileRequest, PipelineArtifacts
from ..contracts.errors import (
    CompileError as ContractCompileError,
)
from ..contracts.errors import (
    ControlPlaneError as ContractControlPlaneError,
)
from ..contracts.errors import (
    DataPlaneError,
)
from ..contracts.plugin import EnvironmentPlugin
from ..kernel.errors import KernelError
from ..model.errors import (
    BuildError,
    ControlPlaneError,
    FlowError,
    NetworkError,
    PathResolutionError,
    PlanError,
)
from ..model.groups import SwitchCollection, SwitchGroup
from ..model.paths import PathResolver
from ..model.plan import (
    PlanBuilder,
    ProgramOverride,
    ProgramPlan,
    TopologyPlan,
)
from ..model.topology import SwitchSpec, Topology

logger = logging.getLogger("p4nest.shell.lab")

PathLike = str | Path


def artifacts_by_switch(
    plan: TopologyPlan, compiler: Compiler
) -> dict[str, PipelineArtifacts]:
    """为每台有程序的交换机生成安装产物。

    Args:
        plan: 已构建的拓扑计划。
        compiler: 用于计算产物指纹的编译器端口。

    Returns:
        交换机名到产物的映射；无 P4 程序的交换机不出现。

    Raises:
        CompileError: 源文件在构建后消失，无法计算指纹。
    """
    result: dict[str, PipelineArtifacts] = {}
    for name, switch in plan.switches.items():
        program = switch.program_plan
        if program is None:
            continue
        result[name] = PipelineArtifacts(
            kind=switch.switch_type,
            primary=program.json_path,
            p4info=program.p4info_path,
            auxiliary={},
            fingerprint=_fingerprint(program, switch.switch_type, compiler),
        )
    return result


def translate_error(exc: BaseException) -> BaseException:
    """把内核/契约错误翻译成 ``Lab`` 既有异常。

    Args:
        exc: 原始异常。

    Returns:
        对应的 legacy 异常；无法识别时原样返回。
    """
    if isinstance(exc, ContractCompileError):
        return BuildError(str(exc))
    if isinstance(exc, ContractControlPlaneError):
        return ControlPlaneError(str(exc))
    if isinstance(exc, DataPlaneError):
        return NetworkError(str(exc))
    if isinstance(exc, KernelError):
        return NetworkError(str(exc))
    return exc


def _fingerprint(program: ProgramPlan, switch_type: str, compiler: Compiler) -> str:
    """返回产物指纹；预编译程序没有源码时为空串。"""
    if program.source is None:
        return ""
    request = CompileRequest(
        program=program.name,
        source=program.source,
        output_dir=program.json_path.parent,
        switch_type=switch_type,
        options={},
    )
    return compiler.fingerprint(request)


def _coerce_p4c_args(value: Sequence[str] | str | None) -> tuple[str, ...]:
    """把新旧入口的 p4c 参数归一化为字符串元组。"""
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    try:
        items = tuple(value)
    except TypeError as exc:
        raise BuildError("p4c_args must be a sequence of strings") from exc
    if not all(isinstance(item, str) for item in items):
        raise BuildError("p4c_args must contain strings")
    return items


class Lab:
    """一次实验的门面：选择插件、构建、启动并暴露控制面。

    Args:
        topology: 已解析拓扑。
        plugin: 插件名、``EnvironmentPlugin`` 实例，或 None；
            None 表示默认 ``mininet-bmv2``。
        plugin_options: 交给插件校验的通用选项；旧后端参数仍可用。
        p4c: 已弃用的编译器路径；新代码应使用
            ``plugin_options={"p4c": ...}``。
        p4c_args: 已弃用的附加编译参数。
        bmv2_exe: 已弃用的 BMv2 可执行文件。
        grpc_base: 已弃用的 gRPC 端口基准。
        thrift_base: 已弃用的 Thrift 端口基准。
        device_id_base: 已弃用的 device ID 基准。

    Responsibilities:
        - 把拓扑与选项交给计划构建器。
        - 通过插件编译器构建产物，并驱动实验内核。
        - 保留旧版 build/start/connect 方法作为 Mininet 兼容路径。

    Boundaries:
        - 不直接 import Mininet、gRPC 或 P4Runtime。
        - 不实现编译、网络或表项编码。

    Thread safety:
        - 每个 ``Lab`` 实例只服务一次实验；不保证并发调用。
    """

    def __init__(
        self,
        topology: Topology,
        *,
        plugin: str | EnvironmentPlugin | None = None,
        plugin_options: Mapping[str, object] | None = None,
        workdir: PathLike | None = None,
        program: PathLike | None = None,
        p4info: PathLike | None = None,
        p4_source: PathLike | None = None,
        flows: PathLike | None = None,
        build: str = "auto",
        build_dir: PathLike | None = None,
        allow_external_outputs: bool = False,
        p4c: str | None = None,
        p4c_args: Sequence[str] = (),
        bmv2_exe: str | None = None,
        grpc_base: int | None = None,
        thrift_base: int | None = None,
        device_id_base: int | None = None,
        log_dir: PathLike | None = None,
        pcap_dir: PathLike | None = None,
        quiet: bool = False,
    ) -> None:
        if build not in ("auto", "always", "never"):
            raise BuildError(
                f"invalid build mode {build!r}; expected auto, always, or never"
            )
        extra_options = dict(plugin_options or {})
        legacy_p4c = p4c
        legacy_p4c_args = p4c_args
        # 只有按名称选择 mininet-bmv2 时，新入口的 p4c 才能配置插件实例。
        if plugin is None or plugin == "mininet-bmv2":
            p4c = extra_options.pop("p4c", p4c)
            p4c_args = extra_options.pop("p4c_args", p4c_args)
        self._warn_legacy_options(
            p4c=legacy_p4c,
            p4c_args=legacy_p4c_args,
            bmv2_exe=bmv2_exe,
            grpc_base=grpc_base,
            thrift_base=thrift_base,
            device_id_base=device_id_base,
        )
        effective_p4c = "p4c-bm2-ss" if p4c is None else p4c
        if not isinstance(effective_p4c, str) or not effective_p4c.strip():
            raise BuildError("p4c must be a non-empty string")
        self.topology = topology
        self.workdir = (
            Path(workdir).expanduser().resolve()
            if workdir is not None
            else topology.workdir
        )
        self.program = program
        self.p4info = p4info
        self.p4_source = p4_source
        self.flows = flows
        self.build_mode = build
        self.build_dir = build_dir
        self.allow_external_outputs = allow_external_outputs
        self.p4c = effective_p4c
        self.p4c_args = _coerce_p4c_args(p4c_args)
        self.log_dir = log_dir
        self.pcap_dir = pcap_dir
        self.quiet = quiet
        self._extra_plugin_options = dict(extra_options)
        self._plugin = self._resolve_plugin(
            plugin, p4c=self.p4c, p4c_args=self.p4c_args
        )
        self._plugin_options = self._resolve_backend_options(
            bmv2_exe=bmv2_exe,
            grpc_base=grpc_base,
            thrift_base=thrift_base,
            device_id_base=device_id_base,
        )
        self.bmv2_exe = self._plugin_options["bmv2_exe"]
        self.grpc_base = self._plugin_options["grpc_base"]
        self.thrift_base = self._plugin_options["thrift_base"]
        self.device_id_base = self._plugin_options["device_id_base"]

        self._resolver = PathResolver(self.workdir, topology.source.parent)
        self._switches = SwitchCollection(topology.switches)
        self._groups: dict[str, SwitchGroup] = {}
        self._switch_group: dict[str, str] = {}
        self._plan: TopologyPlan | None = None
        self._report: BuildReport | None = None
        self._dirty = True
        self._network: object | None = None
        self._controllers: dict[str, object] = {}
        self._control_server: object | None = None
        self._control_service: object | None = None
        self._control_socket: Path | None = None
        self._flows_path: Path | None = None
        self._pipelines_installed = False
        self._ready = False
        self._started = False
        self._stopped = False
        self._kernel: object | None = None

    def _resolve_backend_options(
        self,
        *,
        bmv2_exe: str | None,
        grpc_base: int | None,
        thrift_base: int | None,
        device_id_base: int | None,
    ) -> dict[str, object]:
        """把旧后端参数交给插件补默认值。

        Note:
            插件是这些默认值的唯一来源；``Lab`` 只保留旧参数入口。
        """
        from ..plugins.mininet_bmv2.options import normalize_options

        raw = {
            key: value
            for key, value in {
                "bmv2_exe": bmv2_exe,
                "grpc_base": grpc_base,
                "thrift_base": thrift_base,
                "device_id_base": device_id_base,
            }.items()
            if value is not None
        }
        return normalize_options(raw)

    @staticmethod
    def _warn_legacy_options(
        *,
        p4c: str | None,
        p4c_args: Sequence[str],
        bmv2_exe: str | None,
        grpc_base: int | None,
        thrift_base: int | None,
        device_id_base: int | None,
    ) -> None:
        """在显式使用旧后端参数时发出弃用警告。"""
        if not (
            p4c is not None
            or p4c_args
            or bmv2_exe is not None
            or grpc_base is not None
            or thrift_base is not None
            or device_id_base is not None
        ):
            return
        from ..kernel.config import LEGACY_OPTION_WARNING

        warnings.warn(LEGACY_OPTION_WARNING, DeprecationWarning, stacklevel=3)

    @staticmethod
    def _resolve_plugin(
        plugin: str | EnvironmentPlugin | None,
        *,
        p4c: str,
        p4c_args: Sequence[str],
    ) -> EnvironmentPlugin:
        """按名称或实例选择环境插件。

        Args:
            plugin: 插件名、插件实例或 None。
            p4c: 默认 Mininet 插件使用的编译器。
            p4c_args: 默认 Mininet 插件的附加编译参数。

        Returns:
            已通过 manifest/契约校验的插件实例。

        Raises:
            PluginNotFoundError: 名称未知或模块无法导入。
            PluginContractError: 契约版本不兼容。
            ConfigurationError: 传入的对象不是 EnvironmentPlugin。
        """
        if plugin is None:
            from ..plugins.mininet_bmv2 import MininetBmv2Plugin

            return MininetBmv2Plugin(p4c=p4c, p4c_args=p4c_args)
        if isinstance(plugin, str):
            from ..kernel import PluginRegistry

            resolved = PluginRegistry().resolve(plugin)
            if resolved.manifest.name == "mininet-bmv2":
                from ..plugins.mininet_bmv2 import MininetBmv2Plugin

                return MininetBmv2Plugin(p4c=p4c, p4c_args=p4c_args)
            return resolved
        if not isinstance(plugin, EnvironmentPlugin):
            from ..kernel.errors import ConfigurationError

            raise ConfigurationError(
                "plugin must be a plugin name or an EnvironmentPlugin instance"
            )
        return plugin

    @property
    def plugin(self) -> EnvironmentPlugin:
        """返回本次实验使用的环境插件。"""
        return self._plugin

    @property
    def plugin_name(self) -> str:
        """返回本次实验使用的插件名。"""
        return self._plugin.manifest.name

    @classmethod
    def from_topology(
        cls,
        path: PathLike,
        *,
        workdir: PathLike | None = None,
        name: str | None = None,
        plugin: str | EnvironmentPlugin | None = None,
        plugin_options: Mapping[str, object] | None = None,
        program: PathLike | None = None,
        p4info: PathLike | None = None,
        p4_source: PathLike | None = None,
        flows: PathLike | None = None,
        build: str = "auto",
        build_dir: PathLike | None = None,
        allow_external_outputs: bool = False,
        p4c: str | None = None,
        p4c_args: Sequence[str] = (),
        bmv2_exe: str | None = None,
        grpc_base: int | None = None,
        thrift_base: int | None = None,
        device_id_base: int | None = None,
        log_dir: PathLike | None = None,
        pcap_dir: PathLike | None = None,
        quiet: bool = False,
    ) -> Lab:
        """从 ``topology.json`` 创建 ``Lab``。

        Args:
            path: 拓扑文件路径。
            workdir: 工作目录；缺省由拓扑解析。
            name: 覆盖拓扑名。
            plugin: 插件名、插件实例或 None。
            plugin_options: 交给插件校验的通用选项。
            其余参数保持旧版语义。

        Returns:
            新的 ``Lab`` 实例。

        Raises:
            PathResolutionError: 拓扑文件不存在。
            TopologyError: 拓扑 JSON 或字段非法。
        """
        topology = Topology.from_file(path, workdir=workdir, name=name)
        return cls(
            topology,
            workdir=workdir,
            plugin=plugin,
            plugin_options=plugin_options,
            program=program,
            p4info=p4info,
            p4_source=p4_source,
            flows=flows,
            build=build,
            build_dir=build_dir,
            allow_external_outputs=allow_external_outputs,
            p4c=p4c,
            p4c_args=p4c_args,
            bmv2_exe=bmv2_exe,
            grpc_base=grpc_base,
            thrift_base=thrift_base,
            device_id_base=device_id_base,
            log_dir=log_dir,
            pcap_dir=pcap_dir,
            quiet=quiet,
        )

    @property
    def switches(self) -> SwitchCollection:
        return self._switches

    @property
    def groups(self) -> Mapping[str, SwitchGroup]:
        return MappingProxyType(self._groups)

    @property
    def plan(self) -> TopologyPlan:
        if self._plan is None:
            raise PlanError("Lab.build() must be called before accessing plan")
        return self._plan

    @property
    def report(self) -> BuildReport | None:
        return self._report

    @property
    def network(self) -> object | None:
        return self._network

    @property
    def controllers(self) -> Mapping[str, object]:
        return MappingProxyType(dict(self._controllers))

    def create_group(self, name: str) -> SwitchGroup:
        self._ensure_mutable()
        if not name or not name.strip():
            raise PlanError("group name must not be empty")
        if name in self._groups:
            raise PlanError(f"group already exists: {name}")
        group = SwitchGroup(name, self)
        self._groups[name] = group
        self._dirty = True
        return group

    def _ensure_buildable(self) -> None:
        if self._started:
            raise NetworkError("Lab has already started; build is not allowed")
        if self._stopped:
            raise NetworkError("Lab has already stopped; create a new Lab")

    def _ensure_mutable(self) -> None:
        if self._started:
            raise PlanError("cannot modify groups after Lab.start()")
        if self._stopped:
            raise PlanError("cannot modify groups after Lab.stop()")

    def _backend_options(self) -> dict[str, object]:
        """返回旧后端参数对应的插件选项。"""
        return {
            "bmv2_exe": self.bmv2_exe,
            "grpc_base": self.grpc_base,
            "thrift_base": self.thrift_base,
            "device_id_base": self.device_id_base,
        }

    def _make_plan(self) -> TopologyPlan:
        assignments: dict[str, ProgramOverride] = {}
        for group in self._groups.values():
            if not group.switches:
                raise PlanError(f"group {group.name!r} has no switches")
            if group.program_source is None:
                raise PlanError(f"group {group.name!r} has no program")
            for name in group.switches:
                assignments[name] = ProgramOverride(
                    source=group.program_source,
                    group=group.name,
                )

        manifest = self._plugin.manifest
        default_switch_type = (
            manifest.switch_types[0]
            if len(manifest.switch_types) == 1
            else None
        )
        builder = PlanBuilder(
            workdir=self.workdir,
            program=self.program,
            p4info=self.p4info,
            p4_source=self.p4_source,
            build_dir=self.build_dir,
            allow_external_outputs=self.allow_external_outputs,
            default_switch_type=default_switch_type,
            device_id_base=self.device_id_base,
            log_dir=self.log_dir,
            pcap_dir=self.pcap_dir,
        )
        plan = builder.build(self.topology, assignments=assignments)
        from ..kernel import ensure_switch_types
        from ..kernel.errors import UnsupportedSwitchTypeError

        try:
            ensure_switch_types(plan, manifest)
        except UnsupportedSwitchTypeError as exc:
            raise PlanError(str(exc)) from exc
        return plan

    @staticmethod
    def _artifacts_ok(program: object) -> bool:
        json_path = getattr(program, "json_path", None)
        p4info_path = getattr(program, "p4info_path", None)
        if json_path is None or p4info_path is None:
            return False
        return all(
            path.is_file() and path.stat().st_size > 0
            for path in (json_path, p4info_path)
        )

    def _resolve_flow_path(self, flows: PathLike) -> Path:
        return self._resolver.resolve(flows, must_exist=True)

    def _preflight(self, flows: object | None) -> None:
        plan = self._make_plan()
        if flows is not None:
            from ..flows.config import FlowConfig

            if isinstance(flows, FlowConfig):
                config = flows
            else:
                config = FlowConfig.from_file(self._resolve_flow_path(flows))
            unknown = set(config.entries).difference(plan.switches)
            if unknown:
                raise FlowError(
                    f"flows reference unknown switches: {sorted(unknown)}"
                )
            for switch, entries in config.entries.items():
                if entries and plan.switches[switch].program_plan is None:
                    raise PlanError(
                        f"switch {switch} has flows but no ProgramPlan"
                    )

        for program in plan.programs:
            if self._artifacts_ok(program):
                continue
            if program.source is not None and self.build_mode != "never":
                continue
            raise PlanError(
                f"program {program.name}: artifacts are missing and cannot be built"
            )

    def preflight(self) -> None:
        self._preflight(self.flows)

    def _build_report(
        self, plan: TopologyPlan, *, force: bool
    ) -> BuildReport:
        """按计划构建产物；插件无编译器且无程序时返回空报告。

        Args:
            plan: 已生成的拓扑计划。
            force: 是否强制重新构建。

        Returns:
            本次构建报告。

        Raises:
            BuildError: 插件没有编译器，但计划包含 P4 程序。
        """
        compiler = self._plugin.compiler()
        if compiler is None:
            if plan.programs:
                raise BuildError(
                    f"plugin {self.plugin_name!r} does not provide a compiler"
                )
            return BuildReport(())
        return BuildManager(
            compiler,
            mode=self.build_mode,
            force=force,
        ).build(plan)

    def build(self, *, force: bool = False) -> BuildReport:
        self._ensure_buildable()
        plan = self._make_plan()
        report = self._build_report(plan, force=force)
        self._plan = plan
        self._report = report
        self._dirty = False
        return report

    def start(self) -> None:
        if self._stopped:
            raise NetworkError("Lab has already stopped; create a new Lab")
        if self._started:
            raise NetworkError("Lab has already started")
        if self.plugin_name != "mininet-bmv2":
            raise NetworkError(
                "Lab.start() is legacy; use Lab.up() with this plugin"
            )
        if self._dirty or self._plan is None or not all(self._artifacts_ok(program) for program in self.plan.programs):
            self.build()

        from ..control.server import default_socket_path
        from ..flows.config import FlowConfig
        from ..plugins.mininet_bmv2.builder import build_network

        self._control_socket = default_socket_path(self.plan.log_dir)
        self._flows_path = None
        if self.flows is not None and not isinstance(self.flows, FlowConfig):
            self._flows_path = self._resolve_flow_path(self.flows)
        options = dict(self._backend_options())
        options.update(self._extra_plugin_options)
        self._network = build_network(
            self.plan,
            flows_path=self._flows_path,
            control_socket=self._control_socket,
            options=options,
        )
        self._network.start()
        self._started = True

    def wait_ready(self, timeout: float = 10.0) -> None:
        if not self._started or self._network is None:
            raise NetworkError("Lab.start() must be called before wait_ready()")
        self._network.wait_ready(timeout)
        self._ready = True

    def _ensure_connected(self) -> None:
        if not self._controllers:
            raise ControlPlaneError("Lab.connect() must be called first")
        if not all(controller.connected for controller in self._controllers.values()):
            raise ControlPlaneError("not all controllers are connected")

    def connect(self) -> None:
        if not self._started or self._network is None:
            raise NetworkError("Lab.start() must be called before connect()")
        if not self._ready:
            raise NetworkError("Lab.wait_ready() must be called before connect()")
        if self.plugin_name != "mininet-bmv2":
            raise NetworkError(
                "Lab.connect() is legacy; use Lab.up() with this plugin"
            )
        if self._controllers and all(
            controller.connected for controller in self._controllers.values()
        ):
            return

        from ..plugins.mininet_bmv2.controller import Bmv2Controller

        controllers: dict[str, object] = {}
        try:
            for name in self.plan.switches:
                runtime = self._network.switches[name]
                controller = Bmv2Controller(
                    name=name,
                    address=f"127.0.0.1:{runtime.grpc_port}",
                    device_id=runtime.device_id,
                    request_dump=self.plan.log_dir / name / "requests.txt",
                )
                controller.connect()
                controllers[name] = controller
        except Exception:
            for controller in controllers.values():
                try:
                    controller.disconnect()
                except Exception:
                    logger.exception("failed to disconnect controller during rollback")
            self._controllers = {}
            raise
        self._controllers = controllers

    def install_pipelines(self) -> None:
        self._ensure_connected()
        if self.plugin_name != "mininet-bmv2":
            raise NetworkError(
                "Lab.install_pipelines() is legacy; use Lab.up() with this plugin"
            )
        if self._pipelines_installed:
            raise ControlPlaneError("pipelines are already installed")
        for name, switch in self.plan.switches.items():
            program = switch.program_plan
            if program is None:
                continue
            controller = self._controllers[name]
            controller.install_pipeline(program.p4info_path, program.json_path)
        self._pipelines_installed = True

    def _flow_config(self, flows: object) -> object:
        from ..flows.config import FlowConfig

        if isinstance(flows, FlowConfig):
            return flows
        path = self._resolve_flow_path(flows)
        return FlowConfig.from_file(path)

    def apply_flows(self, flows: object | None = None) -> None:
        self._ensure_connected()
        if not self._pipelines_installed:
            raise ControlPlaneError("Lab.install_pipelines() must be called first")
        selected = flows if flows is not None else self.flows
        if selected is None:
            return
        from ..flows.apply import apply_flows

        config = self._flow_config(selected)
        apply_flows(self._controllers, config)

    def read_flows(self) -> Mapping[str, object]:
        self._ensure_connected()
        if not self._pipelines_installed:
            raise ControlPlaneError("Lab.install_pipelines() must be called first")
        result: dict[str, object] = {}
        for name, switch in self.plan.switches.items():
            if switch.program_plan is None:
                continue
            result[name] = self._controllers[name].read()
        return MappingProxyType(result)

    def controller(self, name: str) -> object:
        if name not in self.plan.switches:
            raise PlanError(f"unknown switch: {name}")
        if not self._controllers:
            raise ControlPlaneError("Lab.connect() must be called first")
        try:
            return self._controllers[name]
        except KeyError as exc:
            raise ControlPlaneError(f"controller is not connected: {name}") from exc

    def cli(self) -> None:
        if self._network is None:
            raise NetworkError("Lab.start() must be called before cli()")
        self._network.net.CLI()

    def start_control(self) -> None:
        if self._control_server is not None:
            return
        self._ensure_connected()
        if not self._pipelines_installed:
            raise ControlPlaneError("Lab.install_pipelines() must be called first")
        if self._control_socket is None:
            from ..control.server import default_socket_path

            self._control_socket = default_socket_path(self.plan.log_dir)
        from ..control.server import ControlServer
        from ..control.service import ControlService

        service = ControlService(
            self._controllers,
            flows_path=self._flows_path,
            log_dir=self.plan.log_dir,
        )
        server = ControlServer(
            service,
            socket_path=self._control_socket,
            lock_path=self.plan.log_dir / "control.lock",
        )
        try:
            server.start()
        except Exception:
            service.stop()
            raise
        self._control_service = service
        self._control_server = server

    def up(
        self,
        *,
        flows: object | None = None,
        force: bool = False,
        start_control: bool = True,
    ) -> None:
        if self._started:
            raise NetworkError("Lab has already started")
        if self._stopped:
            raise NetworkError("Lab has already stopped; create a new Lab")
        selected = flows if flows is not None else self.flows
        self._preflight(selected)
        try:
            self._up_with_kernel(selected, force=force, start_control=start_control)
        except BaseException as exc:
            if (
                self._kernel is not None
                or self._network is not None
                or self._controllers
                or self._started
            ):
                try:
                    self.stop()
                except Exception:
                    logger.exception("Lab.stop() failed while bringing up Lab")

            translated = translate_error(exc)
            if translated is exc:
                raise
            raise translated from exc

    def _up_with_kernel(
        self,
        flows: object | None,
        *,
        force: bool,
        start_control: bool,
    ) -> None:
        """通过 ``ExperimentKernel`` 启动一次实验。"""
        from ..control.server import default_socket_path
        from ..flows.apply import apply_flows
        from ..flows.config import FlowConfig
        from ..kernel import (
            ExperimentKernel,
            LabConfig,
            prepare_plugin_options,
        )
        from ..model.run import RunStore
        from ..plugins.mininet_bmv2 import Bmv2Channel

        plan = self._make_plan()
        self._plan = plan
        self._dirty = False
        compiler = self._plugin.compiler()
        if compiler is None:
            if plan.programs:
                raise BuildError(
                    f"plugin {self.plugin_name!r} does not provide a compiler"
                )
            self._report = BuildReport(())
            artifacts: dict[str, object] = {}
        else:
            self._report = BuildManager(
                compiler, mode=self.build_mode, force=force
            ).build(plan)
            artifacts = artifacts_by_switch(plan, compiler)

        self._control_socket = default_socket_path(plan.log_dir)
        self._flows_path = None
        if flows is not None and not isinstance(flows, FlowConfig):
            self._flows_path = self._resolve_flow_path(flows)

        plugin = self._plugin
        plugin_options: dict[str, object] = {}
        if self.plugin_name == "mininet-bmv2":
            plugin_options.update(self._backend_options())
        # 新入口优先于旧后端默认值；核心注入的目录与 socket 最后覆盖。
        plugin_options.update(self._extra_plugin_options)
        plugin_options["log_dir"] = str(plan.log_dir)
        plugin_options["control_socket"] = str(self._control_socket)
        config = LabConfig(
            plugin=self.plugin_name,
            workdir=self.workdir,
            build=self.build_mode,
            program=self.program,
            p4info=self.p4info,
            p4_source=self.p4_source,
            flows=self._flows_path,
            build_dir=self.build_dir,
            allow_external_outputs=self.allow_external_outputs,
            log_dir=plan.log_dir,
            pcap_dir=plan.pcap_dir,
            control_socket=self._control_socket,
            quiet=self.quiet,
            timeout=10.0,
            plugin_options=plugin_options,
        )
        config = prepare_plugin_options(config, plugin)
        # run.json 由内核独占写入；Mininet 数据面通过 write_run_json=False
        # 关闭自己的兼容写入。旧 Lab.start() 仍走 builder 默认写入。
        run_store = RunStore(plan.log_dir)
        kernel = ExperimentKernel(
            plugin,
            config,
            topology=self.topology,
            run_store=run_store,
        )
        self._kernel = kernel
        kernel.bind_plan(self.topology, plan)
        kernel.mark_built(self._report, artifacts)
        kernel.start()
        handle = kernel.handle
        self._network = getattr(handle, "network", None)
        self._started = True
        kernel.wait_ready()
        self._ready = True
        kernel.connect()
        self._controllers = {
            name: (
                channel.controller
                if isinstance(channel, Bmv2Channel)
                else channel
            )
            for name, channel in kernel.channels.items()
        }
        kernel.install()
        self._pipelines_installed = True

        flow_config = self._flow_config(flows) if flows is not None else None

        def apply_flows_to_controllers(channels: object) -> None:
            if flow_config is not None:
                apply_flows(self._controllers, flow_config)

        kernel.apply(apply_flows_to_controllers)
        if start_control:
            self.start_control()

    def run(
        self,
        *,
        cli: bool = True,
        read_only: bool = False,
        force: bool = False,
        control: bool = False,
    ) -> Mapping[str, object] | None:
        if self._started:
            raise NetworkError("Lab has already started")
        if self._stopped:
            raise NetworkError("Lab has already stopped; create a new Lab")
        if control and (read_only or not cli):
            raise ControlPlaneError(
                "control service requires an interactive CLI "
                "(cli=True, read_only=False); remove --no-cli/--read-only"
            )
        result: Mapping[str, object] | None = None
        try:
            self.up(force=force, start_control=control)
            if read_only:
                result = self.read_flows()
            elif cli:
                self.cli()
        except BaseException:
            try:
                self.stop()
            except Exception:
                logger.exception("Lab.stop() failed while handling an exception")
            raise
        else:
            self.stop()
            return result

    def stop(self) -> None:
        if self._stopped:
            return
        had_state = (
            bool(self._controllers)
            or self._network is not None
            or self._started
            or self._kernel is not None
        )
        errors: list[Exception] = []
        server = self._control_server
        if server is not None:
            try:
                server.stop()
            except Exception as exc:
                errors.append(exc)
                logger.exception("failed to stop control server")
        self._control_server = None
        self._control_service = None

        kernel = self._kernel
        if kernel is not None:
            try:
                kernel.stop()
            except Exception as exc:
                errors.append(exc)
                logger.exception("failed to stop experiment kernel")
            self._kernel = None
            self._controllers = {}
            self._pipelines_installed = False
            self._ready = False
            self._started = False
        else:
            for name, controller in list(self._controllers.items()):
                try:
                    controller.disconnect()
                except Exception as exc:
                    errors.append(exc)
                    logger.exception("failed to disconnect controller %s", name)
            self._controllers = {}
            self._pipelines_installed = False
            self._ready = False
            self._started = False
            if self._network is not None:
                try:
                    self._network.stop()
                except Exception as exc:
                    errors.append(exc)
                    logger.exception("failed to stop network")
        if had_state:
            self._stopped = True
        if errors:
            raise NetworkError(
                "errors while stopping Lab: "
                + "; ".join(str(error) for error in errors)
            ) from errors[0]

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            self.stop()
        else:
            try:
                self.stop()
            except Exception:
                logger.exception("Lab.stop() failed while handling an exception")

    def _switch_name(self, item: str | SwitchSpec) -> str:
        if isinstance(item, SwitchSpec):
            name = item.name
        elif isinstance(item, str):
            name = item
        else:
            raise PlanError(f"switch must be a name or SwitchSpec, got {item!r}")
        if name not in self._switches:
            raise PlanError(f"unknown switch: {name}")
        return name

    def _add_switch_to_group(
        self, group: SwitchGroup, name: str, move: bool
    ) -> None:
        self._ensure_mutable()
        if self._groups.get(group.name) is not group:
            raise PlanError(f"group does not belong to this Lab: {group.name}")
        current = self._switch_group.get(name)
        if current == group.name:
            return
        if current is not None:
            if not move:
                raise PlanError(
                    f"switch {name} already belongs to group {current}; "
                    "use move=True to move it"
                )
            old_group = self._groups[current]
            old_group._switches.remove(name)
        group._switches.append(name)
        self._switch_group[name] = group.name
        self._dirty = True

    def _remove_switch_from_group(self, group: SwitchGroup, name: str) -> None:
        self._ensure_mutable()
        if self._switch_group.get(name) != group.name:
            raise PlanError(f"switch {name} does not belong to group {group.name}")
        group._switches.remove(name)
        del self._switch_group[name]
        self._dirty = True

    def _assign_group_program(
        self, group: SwitchGroup, source: PathLike
    ) -> None:
        self._ensure_mutable()
        if self._groups.get(group.name) is not group:
            raise PlanError(f"group does not belong to this Lab: {group.name}")
        try:
            resolved = self._resolver.resolve(source, must_exist=True)
        except PathResolutionError as exc:
            raise PlanError(
                f"group {group.name}: program source: {exc}"
            ) from exc
        if group.program_source is not None and group.program_source != resolved:
            logger.warning(
                "group %s: replacing program source %s with %s",
                group.name,
                group.program_source,
                resolved,
            )
        group.program_source = resolved
        self._dirty = True

    def __repr__(self) -> str:
        return (
            f"Lab(topology={self.topology.name!r}, "
            f"switches={len(self._switches)}, groups={len(self._groups)})"
        )


__all__ = ["Lab", "artifacts_by_switch", "translate_error"]
