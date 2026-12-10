"""``doctor`` 按插件 manifest 检查依赖的行为测试。"""

from __future__ import annotations

from types import SimpleNamespace

from p4nest.cli.commands import doctor
from p4nest.contracts.plugin import PluginManifest
from p4nest.kernel.errors import PluginNotFoundError


def manifest(**overrides: object) -> PluginManifest:
    base: dict[str, object] = {
        "name": "demo",
        "version": "1.0.0",
        "contract_version": "1.1",
        "switch_types": ("fake",),
        "capabilities": frozenset({"compiler"}),
    }
    base.update(overrides)
    return PluginManifest(**base)  # type: ignore[arg-type]


class FakeRegistry:
    """只实现 doctor 用到的 ``names``/``resolve``。"""

    def __init__(
        self,
        plugins: dict[str, SimpleNamespace],
        *,
        broken: tuple[str, ...] = (),
    ) -> None:
        self._plugins = plugins
        self._broken = set(broken)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted((*self._plugins, *self._broken)))

    def resolve(self, name: str) -> SimpleNamespace:
        if name in self._broken:
            raise PluginNotFoundError(f"unknown plugin {name!r}")
        return self._plugins[name]


def test_doctor_checks_manifest_modules_and_commands(
    monkeypatch, capsys
) -> None:
    plugin = SimpleNamespace(
        manifest=manifest(
            required_modules=("json", "missing_module_xyz"),
            required_commands=("sh", "missing_command_xyz"),
        )
    )
    monkeypatch.setattr(
        doctor.importlib.util,
        "find_spec",
        lambda name: object() if name == "json" else None,
    )
    monkeypatch.setattr(
        doctor.shutil,
        "which",
        lambda name: f"/bin/{name}" if name == "sh" else None,
    )

    assert doctor.run(registry=FakeRegistry({"demo": plugin})) == 1
    output = capsys.readouterr().out

    assert "[ok] plugin:demo (1.0.0)" in output
    assert "[ok] module:json" in output
    assert "[missing] module:missing_module_xyz" in output
    assert "[ok] binary:sh (/bin/sh)" in output
    assert "[missing] binary:missing_command_xyz" in output


def test_doctor_dedupes_shared_dependencies(monkeypatch, capsys) -> None:
    plugins = {
        name: SimpleNamespace(
            manifest=manifest(name=name, required_modules=("json",))
        )
        for name in ("alpha", "beta")
    }
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: object())

    assert doctor.run(registry=FakeRegistry(plugins)) == 0
    output = capsys.readouterr().out

    assert output.count("module:json") == 1


def test_doctor_reports_unresolvable_plugin_and_continues(capsys) -> None:
    plugin = SimpleNamespace(manifest=manifest())
    registry = FakeRegistry({"good": plugin}, broken=("broken",))

    assert doctor.run(registry=registry) == 1
    output = capsys.readouterr().out

    assert "[missing] plugin:broken" in output
    assert "unknown plugin 'broken'" in output
    assert "[ok] plugin:good (1.0.0)" in output


def test_doctor_returns_zero_when_dependencies_are_present(
    monkeypatch, capsys
) -> None:
    plugin = SimpleNamespace(
        manifest=manifest(
            required_modules=("json",),
            required_commands=("sh",),
        )
    )
    monkeypatch.setattr(doctor.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(doctor.shutil, "which", lambda name: f"/bin/{name}")

    assert doctor.run(registry=FakeRegistry({"demo": plugin})) == 0
    output = capsys.readouterr().out
    assert "[missing] module:" not in output
    assert "[missing] binary:" not in output
