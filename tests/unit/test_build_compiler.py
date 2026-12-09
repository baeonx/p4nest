"""编译器端口的纯逻辑测试。"""

from __future__ import annotations

from p4nest.contracts.compiler import CompileRequest
from p4nest.plugins.mininet_bmv2.compiler import P4Compiler


def make_request(tmp_path, text: str = "// p4\n") -> CompileRequest:
    source = tmp_path / "main.p4"
    source.write_text(text, encoding="utf-8")
    return CompileRequest(
        program="main",
        source=source,
        output_dir=tmp_path / "build",
        switch_type="bmv2",
        options={},
    )


def test_fingerprint_is_stable_for_the_same_input(tmp_path):
    compiler = P4Compiler()
    request = make_request(tmp_path)

    assert compiler.fingerprint(request) == compiler.fingerprint(request)


def test_fingerprint_changes_when_source_changes(tmp_path):
    compiler = P4Compiler()

    first = compiler.fingerprint(make_request(tmp_path, "// one\n"))
    second = compiler.fingerprint(make_request(tmp_path, "// two\n"))

    assert first != second
