"""外壳门面：Lab 生命周期、计划适配与错误翻译。

Responsibilities:
    - 选择插件，构建产物，驱动实验内核。
    - 为内核生成安装产物，并把契约错误翻译成 Lab 既有异常。

Boundaries:
    - 不直接 import 具体后端、gRPC 或 P4Runtime。
    - 不实现编译、网络或表项编码。

Thread safety:
    - 每个 ``Lab`` 实例只服务一次实验；不保证并发调用。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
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
        对应的 Lab 既有异常；无法识别时原样返回。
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


class Lab:
    """一次实验的门面：选择插件、构建、启动并暴露控制面。

    Args:
        topology: 已解析拓扑。
        plugin: 插件名、``EnvironmentPlugin`` 实例，或 None；
            None 表示使用内核默认插件。
        plugin_options: 交给插件校验的通用选项，包括编译器与后端选项。

    Responsibilities:
        - 把拓扑与选项交给计划构建器。
        - 通过插件编译器构建产物，并驱动实验内核。

    Boundaries:
        - 不直接 import 具体后端、gRPC 或 P4Runtime。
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
        log_dir: PathLike | None = None,
        pcap_dir: PathLike | None = None,
        quiet: bool = False,
    ) -> None:
        if build not in ("auto", "always", "never"):
            raise BuildError(
                f"invalid build mode {build!r}; expected auto, always, or never"
            )
        self._plugin_options = dict(plugin_options or {})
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
        self.log_dir = log_dir
        self.pcap_dir = pcap_dir
        self.quiet = quiet
        self._plugin = self._resolve_plugin(plugin)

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
        self._started = False
        self._stopped = False
        self._kernel: object | None = None
        self._handle: object | None = None

    @staticmethod
    def _resolve_plugin(
        plugin: str | EnvironmentPlugin | None,
    ) -> EnvironmentPlugin:
        """按名称或实例选择环境插件。

        Args:
            plugin: 插件名、插件实例或 None；``None`` 使用默认插件。

        Returns:
            已通过 manifest/契约校验的插件实例。

        Raises:
            PluginNotFoundError: 名称未知或模块无法导入。
            PluginContractError: 契约版本不兼容。
            ConfigurationError: 传入的对象不是 EnvironmentPlugin。
        """
        if plugin is None:
            from ..kernel import DEFAULT_PLUGIN, PluginRegistry

            return PluginRegistry().resolve(DEFAULT_PLUGIN)
        if isinstance(plugin, str):
            from ..kernel import PluginRegistry

            return PluginRegistry().resolve(plugin)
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

    def _validated_plugin_options(self) -> dict[str, object]:
        """调用插件校验选项，并返回补全默认值的副本。"""
        validated = self._plugin.validate_options(self._plugin_options)
        if not isinstance(validated, Mapping):
            from ..kernel.errors import ConfigurationError

            raise ConfigurationError(
                "plugin validate_options() must return a mapping"
            )
        return dict(validated)

    @property
    def plugin_options(self) -> Mapping[str, object]:
        """返回交给插件的有效选项。"""
        return MappingProxyType(self._validated_plugin_options())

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
        """返回后端数据面句柄暴露的网络对象；没有时为 None。"""
        return self._network

    @property
    def controllers(self) -> Mapping[str, object]:
        """返回交换机名到控制通道的映射。"""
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
        device_id_base = self._validated_plugin_options().get("device_id_base")
        if not isinstance(device_id_base, int):
            device_id_base = 0
        builder = PlanBuilder(
            workdir=self.workdir,
            program=self.program,
            p4info=self.p4info,
            p4_source=self.p4_source,
            build_dir=self.build_dir,
            allow_external_outputs=self.allow_external_outputs,
            default_switch_type=default_switch_type,
            device_id_base=device_id_base,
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
        compiler = self._plugin.compiler(self._validated_plugin_options())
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

    def _ensure_connected(self) -> None:
        if not self._controllers:
            raise ControlPlaneError("Lab.up() must be called first")
        if not all(controller.connected for controller in self._controllers.values()):
            raise ControlPlaneError("not all controllers are connected")

    def _flow_config(self, flows: object) -> object:
        from ..flows.config import FlowConfig

        if isinstance(flows, FlowConfig):
            return flows
        path = self._resolve_flow_path(flows)
        return FlowConfig.from_file(path)

    def apply_flows(self, flows: object | None = None) -> None:
        self._ensure_connected()
        if not self._pipelines_installed:
            raise ControlPlaneError("pipelines are not installed")
        selected = flows if flows is not None else self.flows
        if selected is None:
            return
        from ..flows.apply import apply_flows

        config = self._flow_config(selected)
        apply_flows(self._controllers, config)

    def read_flows(self) -> Mapping[str, object]:
        self._ensure_connected()
        if not self._pipelines_installed:
            raise ControlPlaneError("pipelines are not installed")
        result: dict[str, object] = {}
        for name, switch in self.plan.switches.items():
            if switch.program_plan is None:
                continue
            result[name] = self._controllers[name].read()
        return MappingProxyType(result)

    def controller(self, name: str) -> object:
        """返回一台交换机的控制通道。"""
        if name not in self.plan.switches:
            raise PlanError(f"unknown switch: {name}")
        if not self._controllers:
            raise ControlPlaneError("Lab.up() must be called first")
        try:
            return self._controllers[name]
        except KeyError as exc:
            raise ControlPlaneError(f"control channel is not connected: {name}") from exc

    def cli(self) -> None:
        if self._handle is None:
            raise NetworkError("Lab.up() must be called before cli()")
        self._handle.cli()

    def start_control(self) -> None:
        if self._control_server is not None:
            return
        self._ensure_connected()
        if not self._pipelines_installed:
            raise ControlPlaneError("pipelines are not installed")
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

        plan = self._make_plan()
        self._plan = plan
        self._dirty = False
        self._report = self._build_report(plan, force=force)
        compiler = self._plugin.compiler(self._validated_plugin_options())
        artifacts = (
            artifacts_by_switch(plan, compiler)
            if compiler is not None
            else {}
        )

        self._control_socket = default_socket_path(plan.log_dir)
        self._flows_path = None
        if flows is not None and not isinstance(flows, FlowConfig):
            self._flows_path = self._resolve_flow_path(flows)

        plugin = self._plugin
        # 插件负责补默认值；核心注入的目录与 socket 最后覆盖。
        plugin_options = self._validated_plugin_options()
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
        # run.json 由内核独占写入；数据面按 request 关闭自己的兼容写入。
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
        self._handle = handle
        self._network = getattr(handle, "network", None)
        self._started = True
        kernel.wait_ready()
        kernel.connect()
        self._controllers = dict(kernel.channels)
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
            self._started = False
        else:
            for name, channel in list(self._controllers.items()):
                try:
                    channel.close()
                except Exception as exc:
                    errors.append(exc)
                    logger.exception("failed to close control channel %s", name)
            self._controllers = {}
            self._pipelines_installed = False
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
