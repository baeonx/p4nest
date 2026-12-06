from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .errors import PathResolutionError, PlanError
from .paths import PathResolver
from .topology import SwitchSpec, Topology

PathLike = str | Path


@dataclass(frozen=True)
class ProgramOverride:
    source: PathLike
    group: str | None = None


@dataclass(frozen=True)
class ProgramPlan:
    name: str
    source: Path | None
    json_path: Path
    p4info_path: Path


@dataclass(frozen=True)
class SwitchPlan:
    name: str
    switch_type: str
    device_id: int
    grpc_port: int
    thrift_port: int
    bmv2_exe: str
    program_plan: ProgramPlan | None
    group: str | None
    log_file: Path
    pcap_dump: Path
    cpu_port: int | None = None
    priority_queues: str | None = None

    @property
    def program(self) -> Path | None:
        return self.program_plan.json_path if self.program_plan else None

    @property
    def p4info(self) -> Path | None:
        return self.program_plan.p4info_path if self.program_plan else None

    @property
    def p4_source(self) -> Path | None:
        return self.program_plan.source if self.program_plan else None


@dataclass(frozen=True)
class TopologyPlan:
    topology: Topology
    switches: Mapping[str, SwitchPlan]
    programs: tuple[ProgramPlan, ...]
    workdir: Path
    log_dir: Path
    pcap_dir: Path
    build_dir: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "switches", MappingProxyType(dict(self.switches)))
        object.__setattr__(self, "programs", tuple(self.programs))
        object.__setattr__(self, "workdir", Path(self.workdir).expanduser().resolve())
        object.__setattr__(self, "log_dir", Path(self.log_dir).expanduser().resolve())
        object.__setattr__(self, "pcap_dir", Path(self.pcap_dir).expanduser().resolve())
        object.__setattr__(self, "build_dir", Path(self.build_dir).expanduser().resolve())

    def summary(self) -> str:
        lines = [
            f"topology: {self.topology.name}",
            f"workdir: {self.workdir}",
            f"logs: {self.log_dir}",
            f"pcaps: {self.pcap_dir}",
            f"build: {self.build_dir}",
            f"programs: {len(self.programs)}",
        ]
        for program in self.programs:
            source = program.source if program.source is not None else "<prebuilt>"
            lines.append(f"  {program.name}: source={source}")
            lines.append(f"    json={program.json_path}")
            lines.append(f"    p4info={program.p4info_path}")
        lines.append(f"switches: {len(self.switches)}")
        for plan in self.switches.values():
            program = plan.program_plan.name if plan.program_plan else "<no-p4>"
            groups = f" group={plan.group}" if plan.group else ""
            lines.append(
                f"  {plan.name} device_id={plan.device_id} "
                f"grpc={plan.grpc_port} thrift={plan.thrift_port} "
                f"program={program}{groups}"
            )
        return "\n".join(lines)


def _check_duplicates(items: list[tuple[str, str, int]], label: str) -> None:
    seen: dict[int, list[str]] = {}
    for name, field, value in items:
        seen.setdefault(value, []).append(f"{name}.{field}")
    conflicts = {value: owners for value, owners in seen.items() if len(owners) > 1}
    if conflicts:
        details = "; ".join(
            f"{value} -> {', '.join(owners)}"
            for value, owners in sorted(conflicts.items())
        )
        raise PlanError(f"duplicate {label} assignments: {details}")


def _unique_name(base: str, used: set[str]) -> str:
    candidate = base or "program"
    if candidate not in used:
        used.add(candidate)
        return candidate
    index = 2
    while f"{candidate}#{index}" in used:
        index += 1
    name = f"{candidate}#{index}"
    used.add(name)
    return name


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


class PlanBuilder:
    def __init__(
        self,
        *,
        workdir: PathLike | None = None,
        program: PathLike | None = None,
        p4info: PathLike | None = None,
        p4_source: PathLike | None = None,
        build_dir: PathLike | None = None,
        allow_external_outputs: bool = False,
        bmv2_exe: str = "simple_switch_grpc",
        grpc_base: int = 50051,
        thrift_base: int = 9090,
        device_id_base: int = 0,
        log_dir: PathLike | None = None,
        pcap_dir: PathLike | None = None,
    ) -> None:
        if not bmv2_exe or not bmv2_exe.strip():
            raise PlanError("bmv2_exe must not be empty")
        if not 1 <= grpc_base <= 65535:
            raise PlanError("grpc_base must be within 1..65535")
        if not 1 <= thrift_base <= 65535:
            raise PlanError("thrift_base must be within 1..65535")
        if device_id_base < 0:
            raise PlanError("device_id_base must be >= 0")

        self.workdir = (
            Path(workdir).expanduser().resolve() if workdir is not None else None
        )
        self.program = str(program) if program is not None else None
        self.p4info = str(p4info) if p4info is not None else None
        self.p4_source = str(p4_source) if p4_source is not None else None
        self.build_dir = build_dir
        self.allow_external_outputs = allow_external_outputs
        self.bmv2_exe = bmv2_exe
        self.grpc_base = grpc_base
        self.thrift_base = thrift_base
        self.device_id_base = device_id_base
        self.log_dir = log_dir
        self.pcap_dir = pcap_dir

    def build(
        self,
        topology: Topology,
        *,
        assignments: Mapping[str, ProgramOverride] | None = None,
    ) -> TopologyPlan:
        topology.validate()
        assignments = dict(assignments or {})
        unknown = set(assignments).difference(topology.switches)
        if unknown:
            raise PlanError(f"assignments reference unknown switches: {sorted(unknown)}")

        workdir = self.workdir or topology.workdir
        resolver = PathResolver(workdir=workdir, topo_dir=topology.source.parent)
        log_dir = self._resolve_dir(self.log_dir, "logs", workdir)
        pcap_dir = self._resolve_dir(self.pcap_dir, "pcaps", workdir)
        build_dir = self._resolve_dir(self.build_dir, "build", workdir)

        explicit_ports: list[tuple[str, str, int]] = []
        explicit_devices: list[tuple[str, str, int]] = []
        for switch in topology.switches.values():
            if switch.grpc_port is not None:
                explicit_ports.append((switch.name, "grpc_port", switch.grpc_port))
            if switch.thrift_port is not None:
                explicit_ports.append((switch.name, "thrift_port", switch.thrift_port))
            if switch.device_id is not None:
                explicit_devices.append((switch.name, "device_id", switch.device_id))

        _check_duplicates(explicit_ports, "port")
        _check_duplicates(explicit_devices, "device_id")

        used_ports = {value for _, _, value in explicit_ports}
        used_devices = {value for _, _, value in explicit_devices}

        pending: list[
            tuple[SwitchSpec, str | None, ProgramPlan | None, int, int, int]
        ] = []
        program_keys: list[
            tuple[Path | None, Path, Path]
        ] = []
        program_by_key: dict[tuple[Path | None, Path, Path], ProgramPlan] = {}
        used_names: set[str] = set()

        for switch in topology.switches.values():
            grpc_port = self._take_port(switch.grpc_port, used_ports, self.grpc_base)
            thrift_port = self._take_port(
                switch.thrift_port, used_ports, self.thrift_base
            )
            device_id = self._take_device(
                switch.device_id, used_devices, self.device_id_base
            )

            override = assignments.get(switch.name)
            source = self._resolve_source(
                resolver, switch, override, self.p4_source
            )
            group = override.group if override is not None else None

            program_path = self._program_target(
                resolver, switch, source, self.program, build_dir
            )
            p4info_path = self._p4info_target(
                resolver, switch, source, self.p4info, build_dir
            )

            program_plan: ProgramPlan | None = None
            if source is not None:
                if program_path is None or p4info_path is None:
                    raise PlanError(f"switch {switch.name}: cannot derive output paths")
                key = (source, program_path, p4info_path)
            else:
                if (program_path is None) != (p4info_path is None):
                    raise PlanError(
                        f"switch {switch.name}: prebuilt pipeline artifacts are incomplete; "
                        "both p4 and p4info are required"
                    )
                if program_path is None:
                    pending.append(
                        (switch, group, None, grpc_port, thrift_port, device_id)
                    )
                    continue
                self._require_file(program_path, f"switch {switch.name}: p4")
                self._require_file(p4info_path, f"switch {switch.name}: p4info")
                key = (None, program_path, p4info_path)

            self._validate_outputs(
                switch.name,
                program_path,
                p4info_path,
                workdir,
                build_dir,
            )
            if key not in program_by_key:
                base = source.stem if source is not None else program_path.stem
                name = _unique_name(base, used_names)
                program_by_key[key] = ProgramPlan(
                    name=name,
                    source=source,
                    json_path=program_path,
                    p4info_path=p4info_path,
                )
                program_keys.append(key)
            program_plan = program_by_key[key]
            pending.append(
                (switch, group, program_plan, grpc_port, thrift_port, device_id)
            )

        switch_plans: dict[str, SwitchPlan] = {}
        for switch, group, program_plan, grpc_port, thrift_port, device_id in pending:
            switch_plans[switch.name] = SwitchPlan(
                name=switch.name,
                switch_type=switch.switch_type,
                device_id=device_id,
                grpc_port=grpc_port,
                thrift_port=thrift_port,
                bmv2_exe=switch.bmv2_exe or self.bmv2_exe,
                program_plan=program_plan,
                group=group,
                log_file=log_dir / switch.name / "p4.log",
                pcap_dump=pcap_dir,
                cpu_port=switch.cpu_port,
                priority_queues=switch.priority_queues,
            )

        programs = tuple(program_by_key[key] for key in program_keys)
        self._validate_program_outputs(programs, workdir, build_dir)
        return TopologyPlan(
            topology=topology,
            switches=switch_plans,
            programs=programs,
            workdir=workdir,
            log_dir=log_dir,
            pcap_dir=pcap_dir,
            build_dir=build_dir,
        )

    def _resolve_source(
        self,
        resolver: PathResolver,
        switch: SwitchSpec,
        override: ProgramOverride | None,
        default_source: str | None,
    ) -> Path | None:
        override_source = None
        if override is not None:
            override_source = self._resolve(
                resolver,
                override.source,
                f"switch {switch.name}: group source",
                must_exist=True,
            )

        switch_source = None
        if switch.p4_source:
            switch_source = self._resolve(
                resolver,
                switch.p4_source,
                f"switch {switch.name}: p4_source",
                must_exist=True,
            )

        if override_source is not None and switch_source is not None:
            if override_source != switch_source:
                raise PlanError(
                    f"switch {switch.name}: group source {override_source} "
                    f"conflicts with p4_source {switch_source}"
                )
            return override_source
        if override_source is not None:
            return override_source
        if switch_source is not None:
            return switch_source
        if default_source:
            return self._resolve(
                resolver,
                default_source,
                f"switch {switch.name}: default p4_source",
                must_exist=True,
            )
        return None

    def _program_target(
        self,
        resolver: PathResolver,
        switch: SwitchSpec,
        source: Path | None,
        default_program: str | None,
        build_dir: Path,
    ) -> Path | None:
        raw = switch.p4 or switch.program or default_program
        if raw:
            return self._resolve(
                resolver, raw, f"switch {switch.name}: p4", must_exist=False
            )
        if source is not None:
            return (build_dir / f"{source.stem}.json").resolve()
        return None

    def _p4info_target(
        self,
        resolver: PathResolver,
        switch: SwitchSpec,
        source: Path | None,
        default_p4info: str | None,
        build_dir: Path,
    ) -> Path | None:
        raw = switch.p4info or default_p4info
        if raw:
            return self._resolve(
                resolver, raw, f"switch {switch.name}: p4info", must_exist=False
            )
        if source is not None:
            return (build_dir / f"{source.stem}.p4.p4info.txtpb").resolve()
        return None

    def _validate_outputs(
        self,
        switch_name: str,
        program_path: Path,
        p4info_path: Path,
        workdir: Path,
        build_dir: Path,
    ) -> None:
        if program_path == p4info_path:
            raise PlanError(
                f"switch {switch_name}: p4 and p4info must use different paths"
            )
        if not self.allow_external_outputs:
            for path in (program_path, p4info_path):
                if not (_is_within(path, workdir) or _is_within(path, build_dir)):
                    raise PlanError(
                        f"switch {switch_name}: output path {path} is outside "
                        f"workdir ({workdir}) and build_dir ({build_dir})"
                    )

    def _validate_program_outputs(
        self,
        programs: tuple[ProgramPlan, ...],
        workdir: Path,
        build_dir: Path,
    ) -> None:
        json_paths: dict[Path, str] = {}
        p4info_paths: dict[Path, str] = {}
        for program in programs:
            if program.json_path == program.p4info_path:
                raise PlanError(
                    f"program {program.name}: p4 and p4info must use different paths"
                )
            for path, owners in (
                (program.json_path, json_paths),
                (program.p4info_path, p4info_paths),
            ):
                owner = owners.get(path)
                if owner is not None:
                    raise PlanError(
                        f"output path {path} is used by both {owner} and {program.name}"
                    )
                owners[path] = program.name
                if not self.allow_external_outputs and not (
                    _is_within(path, workdir) or _is_within(path, build_dir)
                ):
                    raise PlanError(
                        f"program {program.name}: output path {path} is outside "
                        f"workdir ({workdir}) and build_dir ({build_dir})"
                    )

    @staticmethod
    def _resolve_dir(raw: PathLike | None, default: str, workdir: Path) -> Path:
        path = Path(raw if raw is not None else default).expanduser()
        if not path.is_absolute():
            path = workdir / path
        return path.resolve()

    @staticmethod
    def _resolve(
        resolver: PathResolver,
        raw: PathLike,
        context: str,
        *,
        must_exist: bool,
    ) -> Path:
        try:
            return resolver.resolve(raw, must_exist=must_exist)
        except PathResolutionError as exc:
            raise PlanError(f"{context}: {exc}") from exc

    @staticmethod
    def _require_file(path: Path, context: str) -> None:
        if not path.is_file():
            raise PlanError(f"{context}: file does not exist: {path}")

    @staticmethod
    def _take_port(explicit: int | None, used: set[int], base: int) -> int:
        if explicit is not None:
            return explicit
        value = base
        while value in used:
            value += 1
        if value > 65535:
            raise PlanError("no free port available")
        used.add(value)
        return value

    @staticmethod
    def _take_device(explicit: int | None, used: set[int], base: int) -> int:
        if explicit is not None:
            return explicit
        value = base
        while value in used:
            value += 1
        used.add(value)
        return value
