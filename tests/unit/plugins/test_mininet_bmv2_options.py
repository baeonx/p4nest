"""``mininet-bmv2`` 插件选项：默认值与校验。"""

from __future__ import annotations

import pytest

from p4nest.contracts.errors import PluginOptionError
from p4nest.plugins.mininet_bmv2.options import (
    DEFAULT_BMV2_EXE,
    DEFAULT_DEVICE_ID_BASE,
    DEFAULT_GRPC_BASE,
    DEFAULT_THRIFT_BASE,
    normalize_options,
)


def test_normalize_options_fills_backend_defaults():
    options = normalize_options({"log_dir": "/tmp/run"})

    assert options["log_dir"] == "/tmp/run"
    assert options["bmv2_exe"] == DEFAULT_BMV2_EXE
    assert options["grpc_base"] == DEFAULT_GRPC_BASE
    assert options["thrift_base"] == DEFAULT_THRIFT_BASE
    assert options["device_id_base"] == DEFAULT_DEVICE_ID_BASE
    assert options["cpu_port"] is None
    assert options["priority_queues"] is None


def test_normalize_options_keeps_explicit_values():
    options = normalize_options(
        {
            "bmv2_exe": "/opt/simple_switch_grpc",
            "grpc_base": 60001,
            "thrift_base": 7001,
            "device_id_base": 7,
            "cpu_port": 255,
            "priority_queues": 8,
        }
    )

    assert options["bmv2_exe"] == "/opt/simple_switch_grpc"
    assert options["grpc_base"] == 60001
    assert options["thrift_base"] == 7001
    assert options["device_id_base"] == 7
    assert options["cpu_port"] == 255
    assert options["priority_queues"] == "8"


@pytest.mark.parametrize("value", [0, 65536, True, "50051"])
def test_normalize_options_rejects_invalid_grpc_base(value):
    with pytest.raises(PluginOptionError, match="grpc_base"):
        normalize_options({"grpc_base": value})


@pytest.mark.parametrize("value", [0, 65536, True, "255"])
def test_normalize_options_rejects_invalid_cpu_port(value):
    with pytest.raises(PluginOptionError, match="cpu_port"):
        normalize_options({"cpu_port": value})


def test_normalize_options_rejects_empty_priority_queues():
    with pytest.raises(PluginOptionError, match="priority_queues"):
        normalize_options({"priority_queues": "   "})


def test_normalize_options_rejects_negative_device_id_base():
    with pytest.raises(PluginOptionError, match="device_id_base"):
        normalize_options({"device_id_base": -1})


def test_normalize_options_rejects_empty_executable():
    with pytest.raises(PluginOptionError, match="bmv2_exe"):
        normalize_options({"bmv2_exe": "   "})


def test_normalize_options_rejects_unknown_keys():
    with pytest.raises(PluginOptionError, match="unknown"):
        normalize_options({"nope": True})
