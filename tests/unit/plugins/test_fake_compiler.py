"""fake 编译器：确定性 fingerprint 与占位产物。"""

from __future__ import annotations

import pytest

from p4nest.contracts.compiler import Compiler, CompileRequest
from p4nest.contracts.errors import CompileError
from p4nest.plugins.fake.compiler import FakeCompiler


def make_request(tmp_path, source_text: str = "// p4\n") -> CompileRequest:
    source = tmp_path / "main.p4"
    source.write_text(source_text, encoding="utf-8")
    output_dir = tmp_path / "build"
    return CompileRequest(
        program="main",
        source=source,
        output_dir=output_dir,
        switch_type="bmv2",
        options={
            "json_path": str(output_dir / "main.json"),
            "p4info_path": str(output_dir / "main.p4info.txtpb"),
        },
    )


def test_check_returns_no_diagnostics():
    assert FakeCompiler().check() == ()


def test_compiler_matches_the_compiler_protocol():
    assert isinstance(FakeCompiler(), Compiler)


def test_compile_writes_both_artifacts(tmp_path):
    request = make_request(tmp_path)

    result = FakeCompiler().compile(request)

    assert result.artifacts.kind == "fake"
    assert result.artifacts.primary == tmp_path / "build" / "main.json"
    assert result.artifacts.p4info == tmp_path / "build" / "main.p4info.txtpb"
    assert result.artifacts.primary.is_file()
    assert result.artifacts.p4info.is_file()
    assert result.compiler_version == "fake-0"


def test_fingerprint_is_stable_for_the_same_input(tmp_path):
    request = make_request(tmp_path)
    compiler = FakeCompiler()

    assert compiler.fingerprint(request) == compiler.fingerprint(request)


def test_fingerprint_changes_with_source(tmp_path):
    compiler = FakeCompiler()
    first = compiler.fingerprint(make_request(tmp_path, "// one\n"))
    second = compiler.fingerprint(make_request(tmp_path, "// two\n"))

    assert first != second


def test_compile_requires_output_paths(tmp_path):
    request = make_request(tmp_path)
    request = CompileRequest(
        program=request.program,
        source=request.source,
        output_dir=request.output_dir,
        switch_type=request.switch_type,
        options={},
    )

    with pytest.raises(CompileError, match="json_path"):
        FakeCompiler().compile(request)
