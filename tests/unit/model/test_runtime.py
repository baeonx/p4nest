from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from p4nest.model.runtime import ControlEndpoint, HostRuntime, SwitchRuntime


def endpoint(**overrides: object) -> ControlEndpoint:
    base: dict[str, object] = {
        "switch": "s1",
        "kind": "p4runtime-grpc",
        "address": "127.0.0.1:50051",
        "device_id": 0,
    }
    base.update(overrides)
    return ControlEndpoint(**base)  # type: ignore[arg-type]


def test_endpoint_keeps_backend_neutral_fields() -> None:
    result = endpoint()

    assert result.kind == "p4runtime-grpc"
    assert result.options == {}


@pytest.mark.parametrize("field", ["switch", "kind", "address"])
def test_endpoint_rejects_blank_text(field: str) -> None:
    with pytest.raises(ValueError):
        endpoint(**{field: "  "})


def test_endpoint_rejects_negative_device_id() -> None:
    with pytest.raises(ValueError):
        endpoint(device_id=-1)


def test_switch_runtime_defaults_are_optional() -> None:
    result = SwitchRuntime(name="s1", control=endpoint())

    assert result.pid is None
    assert result.log_file is None
    assert result.console_log is None
    assert result.metadata == {}


def test_host_runtime_defaults_are_optional() -> None:
    result = HostRuntime(name="h1")

    assert result.pid is None
    assert result.interface is None
    assert result.log_file is None


def test_runtime_records_are_frozen() -> None:
    result = endpoint()

    with pytest.raises(FrozenInstanceError):
        result.address = "127.0.0.1:50052"  # type: ignore[misc]
