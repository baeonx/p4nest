from __future__ import annotations

import pytest

from p4nest.contracts import CONTRACT_VERSION, ensure_contract_compatible
from p4nest.contracts.errors import PluginContractError


def test_contract_version_is_frozen_at_1_1() -> None:
    assert CONTRACT_VERSION == "1.1"


def test_same_version_is_compatible() -> None:
    ensure_contract_compatible("1.1")


def test_older_minor_is_compatible() -> None:
    ensure_contract_compatible("1.0", kernel_version="1.1")


def test_newer_minor_is_rejected() -> None:
    with pytest.raises(PluginContractError) as excinfo:
        ensure_contract_compatible("1.2", kernel_version="1.1")

    assert excinfo.value.code == "contract-version-mismatch"


def test_major_mismatch_is_rejected() -> None:
    with pytest.raises(PluginContractError) as excinfo:
        ensure_contract_compatible("2.0")

    assert excinfo.value.code == "contract-version-mismatch"
    assert excinfo.value.hint


@pytest.mark.parametrize("bad", ["", "1", "one.two", "1.0.0", " 1.0"])
def test_malformed_version_is_rejected(bad: str) -> None:
    with pytest.raises(PluginContractError) as excinfo:
        ensure_contract_compatible(bad)

    assert excinfo.value.code == "invalid-contract-version"
