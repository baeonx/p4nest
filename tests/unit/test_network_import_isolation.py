"""``p4nest.network`` 旧路径是懒加载兼容层。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HEAVY_MODULES = ("mininet", "grpc", "p4")
REPO_ROOT = Path(__file__).resolve().parents[2]


def test_importing_network_does_not_load_mininet() -> None:
    code = (
        "import sys\n"
        "import p4nest.network\n"
        f"loaded = [m for m in {HEAVY_MODULES!r} if m in sys.modules]\n"
        "assert not loaded, loaded\n"
        "assert 'p4nest.plugins.mininet_bmv2.builder' not in sys.modules\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        check=False,
        text=True,
        cwd=REPO_ROOT,
    )

    assert result.returncode == 0, result.stdout + result.stderr
