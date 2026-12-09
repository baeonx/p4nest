"""C12 构建编排：决定哪些程序需要编译，并汇总构建报告。

Responsibilities:
    - 按 ``auto``/``always``/``never`` 策略决定编译、跳过或报错。
    - 只通过 ``Compiler`` 端口调用编译器，不拼命令行。
    - 汇总每个程序的编译结果，供 ``Lab.build()`` 与 CLI 展示。

Boundaries:
    - 不处理临时文件与产物替换；这些属于编译器实现。
    - 不启动数据面，不写 ``run.json``。
    - 不解释插件选项，只把产物路径原样交给编译器。

Thread safety:
    - 管理器无共享可变状态；并发调用需由调用方提供独立编译器实例。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from ..contracts.compiler import Compiler, CompileRequest
from ..contracts.errors import CompileError
from ..model.errors import BuildError
from ..model.plan import ProgramPlan, TopologyPlan
from ._files import artifact_ok

MODES = ("auto", "always", "never")


class _Reason(Enum):
    """构建结果的原因文本。"""

    MISSING = "missing"
    OUTDATED = "outdated"
    FORCED = "forced"
    UP_TO_DATE = "up-to-date"
    PREBUILT = "prebuilt"
    DISABLED = "disabled"


@dataclass(frozen=True)
class _Action:
    """一次构建决策：是否编译及原因。

    Attributes:
        compile: 是否需要调用编译器。
        reason: 结果原因；写入 :class:`BuildResult` 时取 ``value``。
    """

    compile: bool
    reason: _Reason


@dataclass(frozen=True)
class BuildResult:
    """一个程序在本轮构建中的结果。

    Attributes:
        program: 对应的程序计划。
        switches: 使用该程序的交换机名。
        groups: 这些交换机所属的组。
        compiled: 本轮是否实际调用了编译器。
        reason: ``missing``、``outdated``、``forced``、``up-to-date``、
            ``prebuilt`` 或 ``disabled``。
    """

    program: ProgramPlan
    switches: tuple[str, ...]
    groups: tuple[str, ...]
    compiled: bool
    reason: str


@dataclass(frozen=True)
class BuildReport:
    """一次构建的全部结果。

    Attributes:
        results: 按计划顺序排列的程序结果。
    """

    results: tuple[BuildResult, ...]

    @property
    def compiled_count(self) -> int:
        """返回本轮实际编译的程序数。"""
        return sum(1 for result in self.results if result.compiled)

    def summary(self) -> str:
        """返回适合打印到终端的多行摘要。"""
        lines = []
        for result in self.results:
            groups = ", ".join(result.groups) or "-"
            switches = ", ".join(result.switches)
            lines.append(
                f"{result.program.name}: {result.reason} "
                f"compiled={result.compiled} groups=[{groups}] switches=[{switches}]"
            )
        lines.append(
            f"compiled {self.compiled_count} / {len(self.results)} programs"
        )
        return "\n".join(lines)


class BuildManager:
    """按策略驱动编译器并生成报告。

    Args:
        compiler: 实现 ``Compiler`` 端口的编译器。
        mode: ``auto`` 只编译缺失或过期程序；``always`` 全部重编；
            ``never`` 只校验产物存在。
        force: 等价于一次性 ``always``，但保留 ``auto`` 的预检语义。

    Invariants:
        - ``never`` 模式下缺产物直接报错，不偷偷编译。
        - 编译失败原样报告，不产生部分结果对象。
        - 没有交换机引用的程序不进入报告。

    Thread safety:
        - 每个实验一个实例；不并发调用 ``build``。
    """

    def __init__(
        self,
        compiler: Compiler,
        *,
        mode: str = "auto",
        force: bool = False,
    ) -> None:
        """校验构建模式并保存编译器。

        Raises:
            BuildError: ``mode`` 不是受支持的值。
        """
        if mode not in MODES:
            raise BuildError(
                f"invalid build mode {mode!r}; expected auto, always, or never"
            )
        self.compiler = compiler
        self.mode = mode
        self.force = force

    def build(self, plan: TopologyPlan) -> BuildReport:
        """按计划顺序构建所有被引用的程序。

        Args:
            plan: 拓扑计划，提供程序、产物路径与交换机分组。

        Returns:
            每个程序的结果。

        Raises:
            BuildError: 产物缺失且不允许编译、源文件缺失，或编译失败。
        """
        results: list[BuildResult] = []
        for program in plan.programs:
            switches = plan.switches_for(program)
            if not switches:
                continue
            action = self._action(program)
            if action.compile:
                assert program.source is not None
                self._compile(program, program.source, switches[0], plan)
            results.append(
                BuildResult(
                    program=program,
                    switches=switches,
                    groups=plan.groups_for(program),
                    compiled=action.compile,
                    reason=action.reason.value,
                )
            )
        return BuildReport(tuple(results))

    @property
    def _forced(self) -> bool:
        """返回本轮是否强制重编。"""
        return self.mode == "always" or self.force

    def _action(self, program: ProgramPlan) -> _Action:
        """决定该程序是编译、跳过还是报错；不产生副作用。"""
        missing = self._outputs_missing(program)

        if self.mode == "never":
            if missing:
                raise BuildError(
                    f"program {program.name}: output missing and build mode is never"
                )
            return _Action(False, _Reason.DISABLED)
        if program.source is None:
            if missing:
                raise BuildError(f"program {program.name}: prebuilt output is missing")
            if self._forced:
                raise BuildError(
                    f"program {program.name}: cannot compile without a source"
                )
            return _Action(False, _Reason.PREBUILT)
        if not program.source.is_file():
            raise BuildError(
                f"program {program.name}: source does not exist: {program.source}"
            )
        if self._forced:
            return _Action(True, _Reason.FORCED)
        if missing:
            return _Action(True, _Reason.MISSING)
        if self._is_stale(program):
            return _Action(True, _Reason.OUTDATED)
        return _Action(False, _Reason.UP_TO_DATE)

    def _compile(
        self,
        program: ProgramPlan,
        source: Path,
        switch_name: str,
        plan: TopologyPlan,
    ) -> None:
        """构造编译请求并调用编译器端口。"""
        request = CompileRequest(
            program=program.name,
            source=source,
            output_dir=program.json_path.parent,
            switch_type=plan.switches[switch_name].switch_type,
            # 迁移期桥接：当前计划仍固定 json/p4info 路径，
            # C10 改为逻辑产物键后由插件自行决定布局。
            options={
                "json_path": str(program.json_path),
                "p4info_path": str(program.p4info_path),
            },
        )
        try:
            self.compiler.compile(request)
        except CompileError as exc:
            raise BuildError(str(exc)) from exc

    @staticmethod
    def _outputs_missing(program: ProgramPlan) -> bool:
        """返回 JSON 或 P4Info 是否缺失。"""
        return not (
            artifact_ok(program.json_path) and artifact_ok(program.p4info_path)
        )

    @staticmethod
    def _is_stale(program: ProgramPlan) -> bool:
        """返回源目录中是否有比产物更新的 ``*.p4`` 文件。"""
        if program.source is None:
            return False
        source_files = list(program.source.parent.glob("*.p4"))
        if not source_files:
            source_files = [program.source]
        newest_source = max(path.stat().st_mtime for path in source_files)
        oldest_output = min(
            program.json_path.stat().st_mtime,
            program.p4info_path.stat().st_mtime,
        )
        return newest_source > oldest_output



__all__ = ["BuildManager", "BuildReport", "BuildResult"]
