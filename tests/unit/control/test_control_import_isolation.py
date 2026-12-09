"""控制组件必须与后端和旧 p4rt 层解耦。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HEAVY_MODULES = ("mininet", "grpc", "p4")
REPO_ROOT = Path(__file__).resolve().parents[3]


def test_importing_control_does_not_load_backends_or_p4rt() -> None:
    code = (
        "import sys\n"
        "import p4nest.control\n"
        "import p4nest.control.service\n"
        "import p4nest.control.recovery\n"
        f"loaded = [m for m in {HEAVY_MODULES!r} if m in sys.modules]\n"
        "assert not loaded, loaded\n"
        "assert 'p4nest.plugins.mininet_bmv2.controller' not in sys.modules\n"
        "assert 'p4nest.shell.lab' not in sys.modules\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        check=False,
        text=True,
        cwd=REPO_ROOT,
    )

    assert result.returncode == 0, result.stdout + result.stderr
