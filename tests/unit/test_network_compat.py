"""``p4nest.network`` 旧路径指向 mininet-bmv2 插件实现。"""

from __future__ import annotations

from p4nest.network import Bmv2Switch, MininetNetwork, P4Host, build_network
from p4nest.network.bmv2_switch import Bmv2Switch as LegacySwitch
from p4nest.network.builder import MininetNetwork as LegacyNetwork
from p4nest.network.builder import build_network as legacy_build_network
from p4nest.network.host import P4Host as LegacyHost
from p4nest.plugins.mininet_bmv2.bmv2_switch import Bmv2Switch as PluginSwitch
from p4nest.plugins.mininet_bmv2.builder import MininetNetwork as PluginNetwork
from p4nest.plugins.mininet_bmv2.builder import build_network as plugin_build_network
from p4nest.plugins.mininet_bmv2.host import P4Host as PluginHost


def test_package_exports_point_to_plugin_implementations():
    assert Bmv2Switch is PluginSwitch
    assert P4Host is PluginHost
    assert MininetNetwork is PluginNetwork
    assert build_network is plugin_build_network


def test_submodule_paths_point_to_plugin_implementations():
    assert LegacySwitch is PluginSwitch
    assert LegacyHost is PluginHost
    assert LegacyNetwork is PluginNetwork
    assert legacy_build_network is plugin_build_network
