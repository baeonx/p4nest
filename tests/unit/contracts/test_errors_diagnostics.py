from __future__ import annotations

import pytest

from p4nest.contracts.diagnostics import Diagnostic
from p4nest.contracts.errors import (
    CompileError,
    ContractError,
    ControlPlaneError,
    DataPlaneError,
    PluginContractError,
    PluginError,
    PluginLoadError,
    PluginOptionError,
    ProbeError,
    UnsupportedOperation,
)


def test_contract_error_carries_stable_fields() -> None:
    error = ContractError(
        "boom",
        code="example",
        retryable=True,
        hint="try again",
        details={"k": "v"},
    )

    assert str(error) == "boom"
    assert error.code == "example"
    assert error.retryable is True
    assert error.hint == "try again"
    assert error.details == {"k": "v"}


def test_contract_error_defaults_are_safe() -> None:
    error = ContractError("boom")

    assert error.code == "contract-error"
    assert error.retryable is False
    assert error.hint is None
    assert error.details == {}


def test_details_are_copied_not_shared() -> None:
    source = {"k": "v"}
    error = ContractError("boom", details=source)
    source["k"] = "changed"

    assert error.details == {"k": "v"}


def test_plugin_errors_share_the_contract_base() -> None:
    for cls in (PluginLoadError, PluginContractError, PluginOptionError):
        assert issubclass(cls, PluginError)
        assert issubclass(cls, ContractError)
        assert issubclass(cls, ContractError)


def test_port_errors_inherit_contract_error() -> None:
    for cls in (CompileError, DataPlaneError, ControlPlaneError, ProbeError):
        assert issubclass(cls, ContractError)


def test_default_codes_are_stable() -> None:
    assert PluginContractError("x").code == "plugin-contract"
    assert PluginLoadError("x").code == "plugin-load"
    assert PluginOptionError("x").code == "plugin-option"
    assert UnsupportedOperation("x").code == "unsupported-operation"
    assert UnsupportedOperation("x").retryable is False


def test_diagnostic_keeps_optional_fields() -> None:
    diagnostic = Diagnostic(
        level="warning",
        code="missing-command",
        message="p4c not found",
        hint="install p4c",
        source="doctor",
    )

    assert diagnostic.level == "warning"
    assert diagnostic.hint == "install p4c"
    assert diagnostic.source == "doctor"


def test_diagnostic_rejects_unknown_level() -> None:
    with pytest.raises(ValueError):
        Diagnostic(level="fatal", code="x", message="boom")  # type: ignore[arg-type]
