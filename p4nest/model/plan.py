"""编排计划：程序、交换机、运行目录与计划构建器。

Responsibilities:
    - 描述一次实验要编译什么、每台交换机运行什么。
    - 从拓扑解析程序源、产物路径与 device ID。
    - 冻结路径与映射，供内核、插件与外壳共享。

Boundaries:
    - 不解析拓扑文件，也不决定端口分配；这些属于环境插件。
    - 不依赖 Mininet、gRPC 或 P4Runtime。

Thread safety:
    - 值对象不可变；``__post_init__`` 之后不再改变。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from .errors import PathResolutionError, PlanError
from .paths import PathResolver
from .topology import SwitchSpec, Topology

PathLike = str | Path


@dataclass(frozen=True)
class ProgramOverride:
    """为一组交换机指定统一的程序源。

    Attributes:
        source: P4 源文件路径，相对工作目录或拓扑目录解析。
        group: 产生该覆盖的组名；为 ``None`` 表示未分组。
    """

    source: PathLike
    group: str | None = None


@dataclass(frozen=True)
class ProgramPlan:
    """一个逻辑程序的编译目标与产物路径。

    Attributes:
        name: 逻辑程序名；同一程序被多台交换机共享时只出现一次。
        source: P4 源文件；``None`` 表示使用预编译产物。
        json_path: BMv2 JSON 产物路径。
        p4info_path: P4Info 产物路径。
    """

    name: str
    source: Path | None
    json_path: Path
    p4info_path: Path


@dataclass(frozen=True)
class SwitchPlan:
    """一台交换机在本次实验中的运行参数。

    Attributes:
        name: 交换机名。
        switch_type: 后端类型。
        device_id: P4Runtime device ID。
        program_plan: 该交换机使用的程序；``None`` 表示无 P4。
        group: 所属组名。
        log_file: 交换机日志路径。
        pcap_dump: 抓包输出目录。
        cpu_port: CPU 端口号。
        priority_queues: 优先级队列配置。
    """

    name: str
    switch_type: str
    device_id: int
    program_plan: ProgramPlan | None
    group: str | None
    log_file: Path
    pcap_dump: Path
    cpu_port: int | None = None
    priority_queues: str | None = None

    @property
    def program(self) -> Path | None:
        """返回 BMv2 JSON 路径；无程序时为 ``None``。"""
        return self.program_plan.json_path if self.program_plan else None

    @property
    def p4info(self) -> Path | None:
        """返回 P4Info 路径；无程序时为 ``None``。"""
        return self.program_plan.p4info_path if self.program_plan else None

    @property
    def p4_source(self) -> Path | None:
        """返回 P4 源文件路径；使用预编译产物时为 ``None``。"""
        return self.program_plan.source if self.program_plan else None


@dataclass(frozen=True)
class TopologyPlan:
    """拓扑、程序与目录的完整编排结果。

    Attributes:
        topology: 源拓扑。
        switches: 交换机名到 :class:`SwitchPlan` 的只读映射。
        programs: 去重后的程序计划元组。
        workdir: 工作目录绝对路径。
        log_dir: 日志目录绝对路径。
        pcap_dir: 抓包目录绝对路径。
        build_dir: 构建产物目录绝对路径。

    Invariants:
        - ``switches`` 与 ``programs`` 在构造时冻结。
        - 四个目录字段都是绝对路径。
    """

    topology: Topology
    switches: Mapping[str, SwitchPlan]
    programs: tuple[ProgramPlan, ...]
    workdir: Path
    log_dir: Path
    pcap_dir: Path
    build_dir: Path

    def __post_init__(self) -> None:
        """冻结映射与元组，并把目录转成绝对路径。"""
        object.__setattr__(self, "switches", MappingProxyType(dict(self.switches)))
        object.__setattr__(self, "programs", tuple(self.programs))
        object.__setattr__(self, "workdir", Path(self.workdir).expanduser().resolve())
        object.__setattr__(self, "log_dir", Path(self.log_dir).expanduser().resolve())
        object.__setattr__(self, "pcap_dir", Path(self.pcap_dir).expanduser().resolve())
        object.__setattr__(
            self, "build_dir", Path(self.build_dir).expanduser().resolve()
        )

    def switches_for(self, program: ProgramPlan) -> tuple[str, ...]:
        """返回使用 ``program`` 的交换机名，按拓扑顺序。

        Args:
            program: 程序计划；按值比较。

        Returns:
            交换机名元组；没有交换机使用时为空。
        """
        return tuple(
            name
            for name, switch in self.switches.items()
            if switch.program_plan == program
        )

    def groups_for(self, program: ProgramPlan) -> tuple[str, ...]:
        """返回使用 ``program`` 的交换机所属组，去重并保持顺序。

        Args:
            program: 程序计划；按值比较。

        Returns:
            组名元组；未分组的交换机不产生条目。
        """
        groups: list[str] = []
        for name in self.switches_for(program):
            group = self.switches[name].group
            if group is not None and group not in groups:
                groups.append(group)
        return tuple(groups)

    def summary(self) -> str:
        """返回适合打印到终端的多行计划摘要。"""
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
                f"program={program}{groups}"
            )
        return "\n".join(lines)


def _check_duplicates(items: list[tuple[str, str, int]], label: str) -> None:
    """确认同一字段的取值没有重复。"""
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
    """生成当前批次内未占用的程序名。"""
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
    """判断 ``path`` 是否位于 ``root`` 之下。"""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


class PlanBuilder:
    """把拓扑与程序选项构建成 :class:`TopologyPlan`。

    Invariants:
        - 不修改传入的拓扑。
        - 单次 ``build`` 内分配的端口与 device ID 唯一。

    Thread safety:
        - 只读自身配置，可由同一线程反复调用。
    """

    def __init__(
        self,
        *,
        workdir: PathLike | None = None,
        program: PathLike | None = None,
        p4info: PathLike | None = None,
        p4_source: PathLike | None = None,
        build_dir: PathLike | None = None,
        allow_external_outputs: bool = False,
        default_switch_type: str | None = "bmv2",
        device_id_base: int = 0,
        log_dir: PathLike | None = None,
        pcap_dir: PathLike | None = None,
    ) -> None:
        """保存全局默认值与路径选项。

        Args:
            workdir: 工作目录；缺省使用拓扑的 ``workdir``。
            program: 默认 BMv2 JSON 路径。
            p4info: 默认 P4Info 路径。
            p4_source: 默认 P4 源文件。
            build_dir: 构建产物目录。
            allow_external_outputs: 是否允许产物写到工作区外。
            default_switch_type: 拓扑省略 ``switch_type`` 时使用的类型；
                ``None`` 表示必须由拓扑显式声明。
            device_id_base: device ID 起始值。
            log_dir: 日志目录。
            pcap_dir: 抓包目录。

        Raises:
            PlanError: 默认类型为空，或 device 基准值越界。
        """
        if default_switch_type is not None and not default_switch_type.strip():
            raise PlanError("default_switch_type must not be empty")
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
        self.default_switch_type = default_switch_type
        self.device_id_base = device_id_base
        self.log_dir = log_dir
        self.pcap_dir = pcap_dir

    def build(
        self,
        topology: Topology,
        *,
        assignments: Mapping[str, ProgramOverride] | None = None,
    ) -> TopologyPlan:
        """构建拓扑计划。

        Args:
            topology: 已解析的拓扑。
            assignments: 交换机名到程序覆盖的映射。

        Returns:
            路径已解析、device ID 已分配的计划。

        Raises:
            PlanError: 覆盖引用未知交换机、device ID 冲突或产物路径非法。
        """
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

        explicit_devices: list[tuple[str, str, int]] = []
        for switch in topology.switches.values():
            if switch.device_id is not None:
                explicit_devices.append((switch.name, "device_id", switch.device_id))

        _check_duplicates(explicit_devices, "device_id")
        used_devices = {value for _, _, value in explicit_devices}

        pending: list[
            tuple[SwitchSpec, str | None, ProgramPlan | None, int]
        ] = []
        program_keys: list[
            tuple[Path | None, Path, Path]
        ] = []
        program_by_key: dict[tuple[Path | None, Path, Path], ProgramPlan] = {}
        used_names: set[str] = set()

        for switch in topology.switches.values():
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
                    pending.append((switch, group, None, device_id))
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
            pending.append((switch, group, program_plan, device_id))

        switch_plans: dict[str, SwitchPlan] = {}
        for switch, group, program_plan, device_id in pending:
            switch_plans[switch.name] = SwitchPlan(
                name=switch.name,
                switch_type=self._switch_type(switch),
                device_id=device_id,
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

    def _switch_type(self, switch: SwitchSpec) -> str:
        """返回交换机类型；省略时使用计划默认值。

        Raises:
            PlanError: 拓扑与构建器都没有给出类型。
        """
        switch_type = switch.switch_type or self.default_switch_type
        if switch_type is None:
            raise PlanError(f"switch {switch.name}: switch_type is required")
        return switch_type

    def _resolve_source(
        self,
        resolver: PathResolver,
        switch: SwitchSpec,
        override: ProgramOverride | None,
        default_source: str | None,
    ) -> Path | None:
        """按覆盖、交换机、全局默认的顺序解析 P4 源文件。"""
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
        """解析 BMv2 JSON 输出路径。"""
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
        """解析 P4Info 输出路径。"""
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
        """校验单台交换机的产物路径。"""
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
        """校验跨程序产物路径不冲突且位于允许目录。"""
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
        """把目录选项解析成绝对路径。"""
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
        """调用路径解析器并翻译异常。"""
        try:
            return resolver.resolve(raw, must_exist=must_exist)
        except PathResolutionError as exc:
            raise PlanError(f"{context}: {exc}") from exc

    @staticmethod
    def _require_file(path: Path, context: str) -> None:
        """确认预编译产物文件存在。"""
        if not path.is_file():
            raise PlanError(f"{context}: file does not exist: {path}")

    @staticmethod
    def _take_device(explicit: int | None, used: set[int], base: int) -> int:
        """返回显式 device ID，或分配下一个空闲 ID。"""
        if explicit is not None:
            return explicit
        value = base
        while value in used:
            value += 1
        used.add(value)
        return value

__all__ = [
    "PlanBuilder",
    "ProgramOverride",
    "ProgramPlan",
    "SwitchPlan",
    "TopologyPlan",
]
