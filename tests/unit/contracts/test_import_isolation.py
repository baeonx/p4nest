from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HEAVY_MODULES = ("mininet", "grpc", "p4")
REPO_ROOT = Path(__file__).resolve().parents[3]


def test_importing_contracts_does_not_load_backends() -> None:
    code = (
        "import sys\n"
        "import p4nest.contracts\n"
        f"loaded = [m for m in {HEAVY_MODULES!r} if m in sys.modules]\n"
        "assert not loaded, loaded\n"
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


def test_contracts_export_the_public_vocabulary() -> None:
    from p4nest import contracts

    for name in (
        "CONTRACT_VERSION",
        "Compiler",
        "DataPlane",
        "ControlPlane",
        "Probe",
        "EnvironmentPlugin",
        "PluginManifest",
        "Diagnostic",
        "ContractError",
        "ControlEndpoint",
    ):
        assert hasattr(contracts, name), name
