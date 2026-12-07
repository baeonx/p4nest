"""编排计划值对象：程序、交换机与运行目录。

Responsibilities:
    - 描述一次实验要编译什么、每台交换机运行什么。
    - 冻结路径与映射，供内核、插件与外壳共享。

Boundaries:
    - 不解析拓扑文件，也不决定端口分配；这些属于计划构建器。
    - 不依赖 Mininet、gRPC 或 P4Runtime。

Thread safety:
    - 值对象不可变；``__post_init__`` 之后不再改变。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from .topology import Topology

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
        grpc_port: P4Runtime gRPC 端口。
        thrift_port: Thrift 端口。
        bmv2_exe: BMv2 可执行文件。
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
                f"grpc={plan.grpc_port} thrift={plan.thrift_port} "
                f"program={program}{groups}"
            )
        return "\n".join(lines)


__all__ = [
    "ProgramOverride",
    "ProgramPlan",
    "SwitchPlan",
    "TopologyPlan",
]
