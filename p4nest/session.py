from __future__ import annotations

import logging
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, Sequence

from .build import BuildManager, BuildReport, P4Compiler
from .errors import (
    BuildError,
    ControlPlaneError,
    FlowError,
    NetworkError,
    PathResolutionError,
    PlanError,
)
from .group import SwitchCollection, SwitchGroup
from .paths import PathResolver
from .plan import PlanBuilder, ProgramOverride, TopologyPlan
from .topology import SwitchSpec, Topology

logger = logging.getLogger("p4nest.session")

PathLike = str | Path


class Lab:
    def __init__(
        self,
        topology: Topology,
        *,
        workdir: PathLike | None = None,
        program: PathLike | None = None,
        p4info: PathLike | None = None,
        p4_source: PathLike | None = None,
        flows: PathLike | None = None,
        build: str = "auto",
        build_dir: PathLike | None = None,
        allow_external_outputs: bool = False,
        p4c: str = "p4c-bm2-ss",
        p4c_args: Sequence[str] = (),
        bmv2_exe: str = "simple_switch_grpc",
        grpc_base: int = 50051,
        thrift_base: int = 9090,
        device_id_base: int = 0,
        log_dir: PathLike | None = None,
        pcap_dir: PathLike | None = None,
        quiet: bool = False,
    ) -> None:
        if build not in ("auto", "always", "never"):
            raise BuildError(
                f"invalid build mode {build!r}; expected auto, always, or never"
            )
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
        self.p4c = p4c
        self.p4c_args = tuple(p4c_args)
        self.bmv2_exe = bmv2_exe
        self.grpc_base = grpc_base
        self.thrift_base = thrift_base
        self.device_id_base = device_id_base
        self.log_dir = log_dir
        self.pcap_dir = pcap_dir
        self.quiet = quiet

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

    @classmethod
    def from_topology(
        cls,
        path: PathLike,
        *,
        workdir: PathLike | None = None,
        name: str | None = None,
        program: PathLike | None = None,
        p4info: PathLike | None = None,
        p4_source: PathLike | None = None,
        flows: PathLike | None = None,
        build: str = "auto",
        build_dir: PathLike | None = None,
        allow_external_outputs: bool = False,
        p4c: str = "p4c-bm2-ss",
        p4c_args: Sequence[str] = (),
        bmv2_exe: str = "simple_switch_grpc",
        grpc_base: int = 50051,
        thrift_base: int = 9090,
        device_id_base: int = 0,
        log_dir: PathLike | None = None,
        pcap_dir: PathLike | None = None,
        quiet: bool = False,
    ) -> "Lab":
        topology = Topology.from_file(path, workdir=workdir, name=name)
        return cls(
            topology,
            workdir=workdir,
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

        builder = PlanBuilder(
            workdir=self.workdir,
            program=self.program,
            p4info=self.p4info,
            p4_source=self.p4_source,
            build_dir=self.build_dir,
            allow_external_outputs=self.allow_external_outputs,
            bmv2_exe=self.bmv2_exe,
            grpc_base=self.grpc_base,
            thrift_base=self.thrift_base,
            device_id_base=self.device_id_base,
            log_dir=self.log_dir,
            pcap_dir=self.pcap_dir,
        )
        return builder.build(self.topology, assignments=assignments)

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
            from .flows.config import FlowConfig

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

    def build(self, *, force: bool = False) -> BuildReport:
        self._ensure_buildable()
        plan = self._make_plan()
        manager = BuildManager(
            P4Compiler(self.p4c, extra_args=self.p4c_args),
            mode=self.build_mode,
            force=force,
        )
        report = manager.build(plan)
        self._plan = plan
        self._report = report
        self._dirty = False
        return report

    def start(self) -> None:
        if self._stopped:
            raise NetworkError("Lab has already stopped; create a new Lab")
        if self._started:
            raise NetworkError("Lab has already started")
        if self._dirty or self._plan is None:
            self.build()
        elif not all(self._artifacts_ok(program) for program in self.plan.programs):
            self.build()

        from .flows.config import FlowConfig
        from .network import build_network
        from .control.server import default_socket_path

        self._control_socket = default_socket_path(self.plan.log_dir)
        self._flows_path = None
        if self.flows is not None and not isinstance(self.flows, FlowConfig):
            self._flows_path = self._resolve_flow_path(self.flows)
        self._network = build_network(
            self.plan,
            flows_path=self._flows_path,
            control_socket=self._control_socket,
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
        if self._controllers and all(
            controller.connected for controller in self._controllers.values()
        ):
            return

        from .p4rt import Bmv2Controller

        controllers: dict[str, object] = {}
        try:
            for name, switch in self.plan.switches.items():
                controller = Bmv2Controller(
                    name=name,
                    address=f"127.0.0.1:{switch.grpc_port}",
                    device_id=switch.device_id,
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
        from .flows.config import FlowConfig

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
        from .flows.apply import apply_flows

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
            from .control.server import default_socket_path

            self._control_socket = default_socket_path(self.plan.log_dir)
        from .control.server import ControlServer
        from .control.service import ControlService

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
            from .shell.lab import translate_error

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
        from .build import BuildManager, P4Compiler
        from .control.server import default_socket_path
        from .flows.apply import apply_flows
        from .flows.config import FlowConfig
        from .kernel import ExperimentKernel, LabConfig
        from .plugins.mininet_bmv2 import (
            Bmv2Channel,
            MininetBmv2Plugin,
            MininetHandle,
        )
        from .shell.lab import artifacts_by_switch

        plan = self._make_plan()
        self._plan = plan
        self._dirty = False
        compiler = P4Compiler(self.p4c, extra_args=self.p4c_args)
        self._report = BuildManager(
            compiler, mode=self.build_mode, force=force
        ).build(plan)

        self._control_socket = default_socket_path(plan.log_dir)
        self._flows_path = None
        if flows is not None and not isinstance(flows, FlowConfig):
            self._flows_path = self._resolve_flow_path(flows)

        plugin = MininetBmv2Plugin(p4c=self.p4c, p4c_args=self.p4c_args)
        config = LabConfig(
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
            quiet=self.quiet,
            timeout=10.0,
            plugin_options={
                "log_dir": str(plan.log_dir),
                "control_socket": str(self._control_socket),
            },
        )
        kernel = ExperimentKernel(plugin, config, topology=self.topology)
        self._kernel = kernel
        kernel.bind_plan(self.topology, plan)
        kernel.mark_built(self._report, artifacts_by_switch(plan, compiler))
        kernel.start()
        handle = kernel.handle
        self._network = handle.network if isinstance(handle, MininetHandle) else None
        self._started = True
        kernel.wait_ready()
        self._ready = True
        kernel.connect()
        self._controllers = {
            name: channel.controller
            for name, channel in kernel.channels.items()
            if isinstance(channel, Bmv2Channel)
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

    def __enter__(self) -> "Lab":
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
