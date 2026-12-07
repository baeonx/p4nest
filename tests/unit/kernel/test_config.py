import warnings
from dataclasses import FrozenInstanceError

import pytest

from p4nest.contracts.errors import PluginOptionError
from p4nest.kernel.config import (
    DEFAULT_PLUGIN,
    LabConfig,
    legacy_plugin_options,
    prepare_plugin_options,
)
from p4nest.kernel.errors import ConfigurationError


class FakePlugin:
    def __init__(self, *, fail_on=None):
        self.fail_on = fail_on
        self.seen = None

    def validate_options(self, options):
        self.seen = dict(options)
        if self.fail_on is not None:
            raise PluginOptionError(f"unknown option: {self.fail_on}")
        return {**options, "validated": True}


def test_defaults_keep_the_legacy_plugin():
    config = LabConfig()

    assert config.plugin == DEFAULT_PLUGIN == "mininet-bmv2"
    assert config.build == "auto"
    assert config.plugin_options == {}


def test_invalid_build_mode_is_rejected():
    with pytest.raises(ConfigurationError, match="invalid build mode"):
        LabConfig(build="sometimes")


@pytest.mark.parametrize("timeout", [0, -1.0])
def test_non_positive_timeout_is_rejected(timeout):
    with pytest.raises(ConfigurationError, match="timeout"):
        LabConfig(timeout=timeout)


def test_plugin_options_are_frozen():
    config = LabConfig(plugin_options={"p4c": "p4c-bm2-ss"})

    with pytest.raises(TypeError):
        config.plugin_options["p4c"] = "other"


def test_config_itself_is_frozen():
    config = LabConfig()

    with pytest.raises(FrozenInstanceError):
        config.plugin = "fake"


def test_legacy_options_only_include_values_that_were_provided():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        options = legacy_plugin_options(p4c="p4c-bm2-ss", grpc_base=50051)

    assert options == {"p4c": "p4c-bm2-ss", "grpc_base": 50051}
    assert [item.category for item in caught] == [DeprecationWarning]


def test_legacy_options_without_values_do_not_warn():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert legacy_plugin_options() == {}

    assert caught == []


def test_with_plugin_options_returns_a_new_frozen_config():
    config = LabConfig()
    updated = config.with_plugin_options({"p4c": "x"})

    assert updated is not config
    assert updated.plugin_options == {"p4c": "x"}
    assert config.plugin_options == {}
    with pytest.raises(TypeError):
        updated.plugin_options["p4c"] = "y"


def test_prepare_plugin_options_delegates_to_the_plugin():
    plugin = FakePlugin()
    config = LabConfig(plugin_options={"p4c": "x"})

    prepared = prepare_plugin_options(config, plugin)

    assert plugin.seen == {"p4c": "x"}
    assert prepared.plugin_options == {"p4c": "x", "validated": True}
    assert config.plugin_options == {"p4c": "x"}


def test_prepare_plugin_options_propagates_plugin_errors():
    plugin = FakePlugin(fail_on="bogus")

    with pytest.raises(PluginOptionError, match="bogus"):
        prepare_plugin_options(LabConfig(plugin_options={"bogus": 1}), plugin)
