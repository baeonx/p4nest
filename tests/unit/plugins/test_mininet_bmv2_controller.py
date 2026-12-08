"""mininet-bmv2 控制器：插件实现与旧路径兼容。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from p4nest.p4rt.controller import Bmv2Controller as LegacyController
from p4nest.p4rt.controller import SwitchController as LegacySwitchController
from p4nest.plugins.mininet_bmv2.controller import Bmv2Controller, SwitchController


def test_legacy_p4rt_path_reexports_the_plugin_controller():
    assert LegacyController is Bmv2Controller
    assert LegacySwitchController is SwitchController


def test_p4rt_package_does_not_eager_load_plugin_controller():
    repo_root = Path(__file__).resolve().parents[3]
    code = (
        "import sys\n"
        "import p4nest.p4rt\n"
        "assert 'p4nest.plugins.mininet_bmv2.controller' not in sys.modules\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        check=False,
        text=True,
        cwd=repo_root,
    )

    assert result.returncode == 0, result.stdout + result.stderr
