"""环境插件：能力声明与端口工厂。"""

from __future__ import annotations

from p4nest.plugins.mininet_bmv2.compiler import P4Compiler
from p4nest.plugins.mininet_bmv2.controlplane import Bmv2ControlPlane
from p4nest.plugins.mininet_bmv2.dataplane import MininetDataPlane
from p4nest.plugins.mininet_bmv2.options import (
    DEFAULT_BMV2_EXE,
    DEFAULT_DEVICE_ID_BASE,
    DEFAULT_GRPC_BASE,
    DEFAULT_THRIFT_BASE,
)
from p4nest.plugins.mininet_bmv2.plugin import MANIFEST, MininetBmv2Plugin
from p4nest.plugins.mininet_bmv2.probe import MininetProbe


def test_manifest_capabilities_match_available_ports():
    plugin = MininetBmv2Plugin()

    assert "compiler" in MANIFEST.capabilities
    assert isinstance(plugin.compiler({}), P4Compiler)
    assert "dataplane" in MANIFEST.capabilities
    assert isinstance(plugin.dataplane(), MininetDataPlane)
    assert "controlplane" in MANIFEST.capabilities
    assert isinstance(plugin.controlplane(), Bmv2ControlPlane)
    assert "probe" in MANIFEST.capabilities
    assert "pcap" in MANIFEST.capabilities
    assert isinstance(plugin.probe(), MininetProbe)
    assert "action_profile" in MANIFEST.capabilities
    assert "packet_out" in MANIFEST.capabilities


def test_validate_options_returns_a_copy():
    plugin = MininetBmv2Plugin()
    options = {"log_dir": "/tmp/run"}

    result = plugin.validate_options(options)
    options["log_dir"] = "/tmp/other"

    assert result["log_dir"] == "/tmp/run"
    assert result["bmv2_exe"] == DEFAULT_BMV2_EXE
    assert result["grpc_base"] == DEFAULT_GRPC_BASE
    assert result["thrift_base"] == DEFAULT_THRIFT_BASE
    assert result["device_id_base"] == DEFAULT_DEVICE_ID_BASE


def test_preflight_returns_no_diagnostics():
    assert MininetBmv2Plugin().preflight(object(), {}) == ()


def test_factories_return_fresh_instances():
    plugin = MininetBmv2Plugin()

    assert plugin.compiler({}) is not plugin.compiler({})
    assert plugin.dataplane() is not plugin.dataplane()
    assert plugin.controlplane() is not plugin.controlplane()
    assert plugin.probe() is not plugin.probe()
