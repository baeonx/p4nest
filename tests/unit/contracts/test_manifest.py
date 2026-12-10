from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from p4nest.contracts.errors import PluginContractError
from p4nest.contracts.plugin import PluginManifest


def manifest(**overrides: object) -> PluginManifest:
    base: dict[str, object] = {
        "name": "fake",
        "version": "0.1.0",
        "contract_version": "1.0",
        "switch_types": ("bmv2",),
        "capabilities": frozenset({"compiler"}),
    }
    base.update(overrides)
    return PluginManifest(**base)  # type: ignore[arg-type]


def test_minimal_manifest_is_valid() -> None:
    result = manifest()

    assert result.name == "fake"
    assert result.description == ""
    assert result.required_commands == ()
    assert result.required_modules == ()
    assert result.provides == {}
    assert result.requires == {}


def test_required_modules_is_normalized_to_tuple() -> None:
    assert manifest(required_modules=["grpc", "p4"]).required_modules == (
        "grpc",
        "p4",
    )

    with pytest.raises(PluginContractError) as excinfo:
        manifest(required_modules=1)

    assert excinfo.value.code == "invalid-manifest"


@pytest.mark.parametrize("field", ["name", "version", "contract_version"])
def test_blank_text_fields_are_rejected(field: str) -> None:
    with pytest.raises(PluginContractError) as excinfo:
        manifest(**{field: "   "})

    assert excinfo.value.code == "invalid-manifest"


def test_empty_switch_types_is_rejected() -> None:
    with pytest.raises(PluginContractError) as excinfo:
        manifest(switch_types=())

    assert excinfo.value.code == "invalid-manifest"


def test_duplicate_switch_types_are_rejected() -> None:
    with pytest.raises(PluginContractError) as excinfo:
        manifest(switch_types=("bmv2", "bmv2"))

    assert excinfo.value.code == "invalid-manifest"


def test_unknown_capability_is_rejected() -> None:
    with pytest.raises(PluginContractError) as excinfo:
        manifest(capabilities=frozenset({"teleport"}))

    assert excinfo.value.code == "unknown-capability"
    assert excinfo.value.details["unknown"] == ("teleport",)


def test_provides_and_requires_must_map_strings_to_strings() -> None:
    with pytest.raises(PluginContractError) as excinfo:
        manifest(provides={"compiler": 1})

    assert excinfo.value.code == "invalid-manifest"


def test_manifest_is_frozen() -> None:
    result = manifest()

    with pytest.raises(FrozenInstanceError):
        result.name = "changed"  # type: ignore[misc]
