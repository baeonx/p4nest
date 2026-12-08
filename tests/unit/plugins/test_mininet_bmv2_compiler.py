"""mininet-bmv2 编译器：插件实现与旧路径兼容。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from p4nest.build.compiler import P4Compiler as LegacyCompiler
from p4nest.plugins.mininet_bmv2.compiler import P4Compiler


def test_legacy_build_path_reexports_the_plugin_compiler():
    assert LegacyCompiler is P4Compiler


def test_plugin_compiler_does_not_import_build_package():
    repo_root = Path(__file__).resolve().parents[3]
    code = (
        "import sys\n"
        "import p4nest.plugins.mininet_bmv2.compiler\n"
        "assert 'p4nest.build' not in sys.modules\n"
        "loaded = [m for m in ('mininet', 'grpc', 'p4') if m in sys.modules]\n"
        "assert not loaded, loaded\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        check=False,
        text=True,
        cwd=repo_root,
    )

    assert result.returncode == 0, result.stdout + result.stderr
