"""用假 p4c 可执行文件验证编译器端口的进程适配。"""

from __future__ import annotations

from pathlib import Path

import pytest

from p4nest.contracts.compiler import CompileRequest
from p4nest.contracts.errors import CompileError
from p4nest.plugins.mininet_bmv2.compiler import P4Compiler

FAKE_P4C = """#!/usr/bin/env python3
import sys
from pathlib import Path

args = sys.argv[1:]
json_out = Path(args[args.index("-o") + 1])
p4info_out = Path(args[args.index("--p4runtime-files") + 1])
json_out.write_text("{}", encoding="utf-8")
p4info_out.write_text("p4info", encoding="utf-8")
"""

FAILING_P4C = """#!/usr/bin/env python3
import sys

sys.stderr.write("syntax error\\n")
sys.exit(3)
"""


def write_executable(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return path


def make_request(tmp_path, options=None) -> CompileRequest:
    source = tmp_path / "main.p4"
    source.write_text("// p4\n", encoding="utf-8")
    return CompileRequest(
        program="main",
        source=source,
        output_dir=tmp_path / "build",
        switch_type="bmv2",
        options=options or {},
    )


def test_compile_derives_outputs_from_source_stem(tmp_path):
    executable = write_executable(tmp_path / "p4c", FAKE_P4C)
    compiler = P4Compiler(str(executable))

    result = compiler.compile(make_request(tmp_path))

    primary = tmp_path / "build" / "main.json"
    p4info = tmp_path / "build" / "main.p4.p4info.txtpb"
    assert result.artifacts.kind == "bmv2"
    assert result.artifacts.primary == primary
    assert result.artifacts.p4info == p4info
    assert primary.read_text(encoding="utf-8") == "{}"
    assert p4info.read_text(encoding="utf-8") == "p4info"


def test_compile_honors_explicit_output_paths(tmp_path):
    executable = write_executable(tmp_path / "p4c", FAKE_P4C)
    compiler = P4Compiler(str(executable))
    json_path = tmp_path / "custom" / "pipeline.json"
    p4info_path = tmp_path / "custom" / "pipeline.txtpb"
    request = make_request(
        tmp_path,
        {"json_path": str(json_path), "p4info_path": str(p4info_path)},
    )

    result = compiler.compile(request)

    assert result.artifacts.primary == json_path
    assert result.artifacts.p4info == p4info_path
    assert json_path.is_file()
    assert p4info_path.is_file()


def test_non_zero_exit_becomes_compile_error(tmp_path):
    executable = write_executable(tmp_path / "p4c", FAILING_P4C)
    compiler = P4Compiler(str(executable))

    with pytest.raises(CompileError, match="exit code: 3"):
        compiler.compile(make_request(tmp_path))
