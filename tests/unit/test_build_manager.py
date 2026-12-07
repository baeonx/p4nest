"""C12 构建编排：构建策略与报告。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from p4nest.build.manager import BuildManager
from p4nest.contracts.compiler import CompileResult, PipelineArtifacts
from p4nest.contracts.errors import CompileError
from p4nest.errors import BuildError
from p4nest.model.plan import ProgramPlan, SwitchPlan, TopologyPlan
from p4nest.model.topology import HostSpec, SwitchSpec, Topology

SOURCE_MTIME = 999_999_999
OUTPUT_MTIME = 1_000_000_000


class FakeCompiler:
    """记录请求并返回固定产物的编译器。"""

    def __init__(self, error: Exception | None = None) -> None:
        self.requests = []
        self.error = error

    def check(self):
        return ()

    def fingerprint(self, request):
        return "fingerprint"

    def compile(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return CompileResult(
            artifacts=PipelineArtifacts(
                kind="fake",
                primary=Path(request.options["json_path"]),
                p4info=Path(request.options["p4info_path"]),
                auxiliary={},
                fingerprint="fingerprint",
            )
        )


def make_plan(
    tmp_path,
    *,
    with_source: bool = True,
    with_outputs: bool = True,
    source_mtime: int = SOURCE_MTIME,
    output_mtime: int = OUTPUT_MTIME,
) -> tuple[TopologyPlan, ProgramPlan]:
    topology = Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches={"s1": SwitchSpec(name="s1")},
        links=(),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )
    source = tmp_path / "main.p4"
    if with_source:
        source.write_text("// p4\n", encoding="utf-8")
        os.utime(source, (source_mtime, source_mtime))
    json_path = tmp_path / "build" / "main.json"
    p4info_path = tmp_path / "build" / "main.p4info.txtpb"
    if with_outputs:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text("{}", encoding="utf-8")
        p4info_path.write_text("p4info", encoding="utf-8")
        for path in (json_path, p4info_path):
            os.utime(path, (output_mtime, output_mtime))
    program = ProgramPlan(
        name="main",
        source=source if with_source else None,
        json_path=json_path,
        p4info_path=p4info_path,
    )
    switch = SwitchPlan(
        name="s1",
        switch_type="bmv2",
        device_id=0,
        grpc_port=50051,
        thrift_port=9090,
        bmv2_exe="simple_switch_grpc",
        program_plan=program,
        group=None,
        log_file=tmp_path / "logs" / "s1" / "p4.log",
        pcap_dump=tmp_path / "pcaps",
    )
    plan = TopologyPlan(
        topology=topology,
        switches={"s1": switch},
        programs=(program,),
        workdir=tmp_path,
        log_dir=tmp_path / "logs",
        pcap_dir=tmp_path / "pcaps",
        build_dir=tmp_path / "build",
    )
    return plan, program


def test_missing_outputs_are_compiled(tmp_path):
    plan, program = make_plan(tmp_path, with_outputs=False)
    compiler = FakeCompiler()

    report = BuildManager(compiler).build(plan)

    assert len(compiler.requests) == 1
    assert report.results[0].compiled is True
    assert report.results[0].reason == "missing"
    assert report.results[0].program is program


def test_up_to_date_outputs_are_not_compiled(tmp_path):
    plan, _ = make_plan(tmp_path)
    compiler = FakeCompiler()

    report = BuildManager(compiler).build(plan)

    assert compiler.requests == []
    assert report.results[0].compiled is False
    assert report.results[0].reason == "up-to-date"


def test_newer_source_triggers_recompile(tmp_path):
    plan, _ = make_plan(tmp_path, source_mtime=OUTPUT_MTIME + 1)
    compiler = FakeCompiler()

    report = BuildManager(compiler).build(plan)

    assert len(compiler.requests) == 1
    assert report.results[0].reason == "outdated"


def test_always_mode_recompiles_up_to_date_program(tmp_path):
    plan, _ = make_plan(tmp_path)
    compiler = FakeCompiler()

    report = BuildManager(compiler, mode="always").build(plan)

    assert len(compiler.requests) == 1
    assert report.results[0].reason == "forced"


def test_never_mode_rejects_missing_outputs(tmp_path):
    plan, _ = make_plan(tmp_path, with_outputs=False)

    with pytest.raises(BuildError, match="build mode is never"):
        BuildManager(FakeCompiler(), mode="never").build(plan)


def test_prebuilt_program_is_not_compiled(tmp_path):
    plan, _ = make_plan(tmp_path, with_source=False)
    compiler = FakeCompiler()

    report = BuildManager(compiler).build(plan)

    assert compiler.requests == []
    assert report.results[0].reason == "prebuilt"


def test_prebuilt_program_without_outputs_is_an_error(tmp_path):
    plan, _ = make_plan(tmp_path, with_source=False, with_outputs=False)

    with pytest.raises(BuildError, match="prebuilt output is missing"):
        BuildManager(FakeCompiler()).build(plan)


def test_compiler_failure_is_reported_as_build_error(tmp_path):
    plan, _ = make_plan(tmp_path, with_outputs=False)
    compiler = FakeCompiler(error=CompileError("p4c exploded"))

    with pytest.raises(BuildError, match="p4c exploded"):
        BuildManager(compiler).build(plan)


def test_compile_request_carries_program_and_explicit_outputs(tmp_path):
    plan, program = make_plan(tmp_path, with_outputs=False)
    compiler = FakeCompiler()

    BuildManager(compiler).build(plan)

    request = compiler.requests[0]
    assert request.program == "main"
    assert request.source == program.source
    assert request.output_dir == program.json_path.parent
    assert request.switch_type == "bmv2"
    assert request.options["json_path"] == str(program.json_path)
    assert request.options["p4info_path"] == str(program.p4info_path)


def test_report_counts_compiled_programs(tmp_path):
    plan, _ = make_plan(tmp_path, with_outputs=False)
    compiler = FakeCompiler()

    report = BuildManager(compiler).build(plan)

    assert report.compiled_count == 1
    assert "compiled 1 / 1 programs" in report.summary()


def test_summary_includes_reason_text(tmp_path):
    plan, _ = make_plan(tmp_path, with_outputs=False)

    report = BuildManager(FakeCompiler()).build(plan)

    assert "main: missing compiled=True" in report.summary()
