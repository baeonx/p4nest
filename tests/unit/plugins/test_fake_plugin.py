"""fake 环境插件：manifest、选项与端口工厂。"""

from __future__ import annotations

import pytest

from p4nest.contracts.errors import PluginOptionError
from p4nest.contracts.plugin import EnvironmentPlugin
from p4nest.plugins.fake import MANIFEST, FakePlugin, plugin
from p4nest.plugins.fake.compiler import FakeCompiler
from p4nest.plugins.fake.controlplane import FakeControlPlane
from p4nest.plugins.fake.dataplane import FakeDataPlane


def test_manifest_describes_a_complete_test_environment():
    assert MANIFEST.name == "fake"
    assert MANIFEST.switch_types == ("fake",)
    assert MANIFEST.contract_version == "1.1"
    assert {"compiler", "dataplane", "controlplane"} <= MANIFEST.capabilities


def test_factory_returns_a_new_plugin_instance():
    assert plugin() is not plugin()
    assert isinstance(plugin(), FakePlugin)


def test_plugin_matches_the_environment_protocol():
    assert isinstance(plugin(), EnvironmentPlugin)


def test_validate_options_returns_a_copy():
    options = {"log_dir": "/tmp/run"}

    result = plugin().validate_options(options)
    options["log_dir"] = "/tmp/other"

    assert result == {"log_dir": "/tmp/run"}


def test_validate_options_rejects_unknown_keys():
    with pytest.raises(PluginOptionError, match="unknown"):
        plugin().validate_options({"nope": True})


def test_factories_return_fresh_ports():
    instance = plugin()

    assert isinstance(instance.compiler({}), FakeCompiler)
    assert isinstance(instance.dataplane(), FakeDataPlane)
    assert isinstance(instance.controlplane(), FakeControlPlane)
    assert instance.probe() is None


def test_preflight_returns_no_diagnostics():
    assert plugin().preflight(object(), {}) == ()


def test_importing_fake_plugin_does_not_load_backends():
    import subprocess
    import sys
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[3]
    code = (
        "import sys\n"
        "import p4nest.plugins.fake\n"
        "loaded = [m for m in ('mininet', 'grpc', 'p4') if m in sys.modules]\n"
        "assert not loaded, loaded\n"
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
