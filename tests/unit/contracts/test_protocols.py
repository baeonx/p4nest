from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import get_type_hints

import pytest

from p4nest.contracts.compiler import Compiler
from p4nest.contracts.dataplane import DataPlane, DataPlaneHandle, DataPlaneInfo
from p4nest.contracts.plugin import EnvironmentPlugin, PluginManifest
from p4nest.contracts.probe import Probe, ProbeContext
from p4nest.contracts.traffic import CaptureResult


def manifest() -> PluginManifest:
    return PluginManifest(
        name="fake",
        version="0.1.0",
        contract_version="1.0",
        switch_types=("fake",),
        capabilities=frozenset({"compiler", "dataplane", "controlplane", "probe"}),
    )


class FakePlugin:
    manifest = manifest()

    def validate_options(self, options: dict[str, object]) -> dict[str, object]:
        return dict(options)

    def preflight(self, topology: object, options: object) -> list[object]:
        return []

    def compiler(self, options: object) -> None:
        return None

    def dataplane(self) -> None:
        return None

    def controlplane(self) -> None:
        return None

    def probe(self) -> None:
        return None


class FakeCompiler:
    def check(self) -> list[object]:
        return []

    def fingerprint(self, request: object) -> str:
        return "x"

    def compile(self, request: object) -> object:
        return object()


class FakeHandle:
    state = "started"
    info = DataPlaneInfo(switches={}, hosts={})

    def wait_ready(self, timeout: float) -> None:
        return None

    def serve(self) -> None:
        return None

    def cli(self) -> None:
        return None

    def stop(self) -> None:
        return None


class FakeDataPlane:
    def check(self, request: object) -> list[object]:
        return []

    def start(self, request: object) -> FakeHandle:
        return FakeHandle()


class FakeCaptureHandle:
    path = Path("capture.pcap")

    def stop(self) -> CaptureResult:
        return CaptureResult(pcap_path=self.path)


class FakeProbe:
    def check(self, context: object) -> list[object]:
        return []

    def start_capture(self, context: object, request: object) -> FakeCaptureHandle:
        return FakeCaptureHandle()

    def send_from_host(
        self, context: object, host: str, packet: object, timeout: float
    ) -> None:
        return None


def test_fake_plugin_matches_environment_protocol() -> None:
    assert isinstance(FakePlugin(), EnvironmentPlugin)


def test_plugin_missing_port_factory_does_not_match() -> None:
    class Incomplete:
        manifest = manifest()

        def validate_options(self, options: object) -> object:
            return options

        def preflight(self, topology: object, options: object) -> list[object]:
            return []

    assert not isinstance(Incomplete(), EnvironmentPlugin)


def test_compiler_protocol_is_structural() -> None:
    assert isinstance(FakeCompiler(), Compiler)
    assert not isinstance(object(), Compiler)


def test_data_plane_protocols_are_structural() -> None:
    assert isinstance(FakeDataPlane(), DataPlane)
    assert isinstance(FakeHandle(), DataPlaneHandle)


def test_probe_protocol_is_structural() -> None:
    assert isinstance(FakeProbe(), Probe)


@pytest.mark.parametrize("protocol", [EnvironmentPlugin, Compiler, DataPlane, Probe])
def test_protocols_cannot_be_instantiated(protocol: type[object]) -> None:
    with pytest.raises(TypeError):
        protocol()  # type: ignore[call-arg]


def test_probe_context_exposes_hosts_without_control_surface() -> None:
    names = {field.name for field in dataclasses.fields(ProbeContext)}

    assert names == {"run_dir", "log_dir", "pcap_dir", "hosts", "options"}
    assert "ControlEndpoint" not in str(get_type_hints(ProbeContext))


@pytest.mark.parametrize(
    "method", ["check", "start_capture", "send_from_host"]
)
def test_probe_methods_never_take_a_control_endpoint(method: str) -> None:
    hints = str(get_type_hints(getattr(Probe, method)))

    assert "ControlEndpoint" not in hints
    assert "DataPlaneInfo" not in hints
