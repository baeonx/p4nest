"""``p4nest.build`` 必须保持轻量，不 eager 加载具体插件。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HEAVY_MODULES = ("mininet", "grpc", "p4")
REPO_ROOT = Path(__file__).resolve().parents[2]


def test_importing_build_does_not_load_plugins_or_backends() -> None:
    code = (
        "import sys\n"
        "import p4nest.build\n"
        f"loaded = [m for m in {HEAVY_MODULES!r} if m in sys.modules]\n"
        "assert not loaded, loaded\n"
        "assert 'p4nest.plugins.mininet_bmv2' not in sys.modules\n"
        "assert 'p4nest.plugins.mininet_bmv2.controller' not in sys.modules\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        check=False,
        text=True,
        cwd=REPO_ROOT,
    )

    assert result.returncode == 0, result.stdout + result.stderr
