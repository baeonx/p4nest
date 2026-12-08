from types import SimpleNamespace

import pytest

from p4nest.contracts.errors import PluginContractError
from p4nest.contracts.plugin import PluginManifest
from p4nest.kernel import registry as registry_module
from p4nest.kernel.errors import PluginConflictError, PluginNotFoundError
from p4nest.kernel.registry import PluginRegistry


class FakePlugin:
    def __init__(self, *, contract_version="1.0", switch_types=("fake",), capabilities=()):
        self.manifest = PluginManifest(
            name="fake",
            version="0.1.0",
            contract_version=contract_version,
            switch_types=switch_types,
            capabilities=frozenset(capabilities),
        )

    def validate_options(self, options):
        return dict(options)

    def preflight(self, topology, options):
        return []

    def compiler(self):
        return None

    def dataplane(self):
        return None

    def controlplane(self):
        return None

    def probe(self):
        return None


def entry_point(name, target, dist="demo-dist"):
    return SimpleNamespace(name=name, value=target, dist=SimpleNamespace(name=dist))


def test_discover_merges_builtins_and_entry_points():
    registry = PluginRegistry(entry_points=lambda: [entry_point("demo", "demo.module:plugin")])

    assert registry.names() == ("demo", "fake", "mininet-bmv2")
    assert registry.describe("demo").source == "entry-point:demo-dist"


def test_duplicate_names_raise_conflict_with_both_sources():
    registry = PluginRegistry(entry_points=lambda: [entry_point("fake", "other:plugin")])

    with pytest.raises(PluginConflictError) as raised:
        registry.names()

    message = str(raised.value)
    assert "fake" in message
    assert "builtin" in message
    assert "entry-point:demo-dist" in message


def test_names_does_not_import_plugin_modules():
    registry = PluginRegistry(
        entry_points=lambda: [entry_point("broken", "module_that_does_not_exist:plugin")]
    )

    assert "broken" in registry.names()


def test_resolve_imports_factory_and_checks_contract(monkeypatch):
    plugin = FakePlugin()
    monkeypatch.setattr(
        registry_module,
        "import_module",
        lambda name: SimpleNamespace(plugin=lambda: plugin),
    )
    registry = PluginRegistry(entry_points=list)

    assert registry.resolve("fake") is plugin


def test_resolve_rejects_incompatible_contract(monkeypatch):
    plugin = FakePlugin(contract_version="2.0")
    monkeypatch.setattr(
        registry_module,
        "import_module",
        lambda name: SimpleNamespace(plugin=lambda: plugin),
    )
    registry = PluginRegistry(entry_points=list)

    with pytest.raises(PluginContractError, match="not compatible"):
        registry.resolve("fake")


def test_resolve_reports_missing_module(monkeypatch):
    def missing(name):
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(registry_module, "import_module", missing)
    registry = PluginRegistry(entry_points=list)

    with pytest.raises(PluginNotFoundError, match="could not import"):
        registry.resolve("fake")


def test_resolve_returns_a_new_instance_each_time(monkeypatch):
    calls = []

    def factory():
        calls.append(True)
        return FakePlugin()

    monkeypatch.setattr(
        registry_module, "import_module", lambda name: SimpleNamespace(plugin=factory)
    )
    registry = PluginRegistry(entry_points=list)

    first = registry.resolve("fake")
    second = registry.resolve("fake")

    assert first is not second
    assert len(calls) == 2


def test_builtin_plugins_resolve_without_entry_points():
    registry = PluginRegistry(entry_points=lambda: ())

    fake = registry.resolve("fake")
    mininet = registry.resolve("mininet-bmv2")

    assert fake.manifest.name == "fake"
    assert mininet.manifest.name == "mininet-bmv2"


def test_owner_of_switch_type_reports_conflicts(monkeypatch):
    plugins = {
        "a.module": SimpleNamespace(plugin=lambda: FakePlugin(switch_types=("shared",))),
        "b.module": SimpleNamespace(plugin=lambda: FakePlugin(switch_types=("shared",))),
    }
    monkeypatch.setattr(registry_module, "import_module", plugins.__getitem__)
    registry = PluginRegistry(
        entry_points=lambda: [
            entry_point("a", "a.module:plugin"),
            entry_point("b", "b.module:plugin"),
        ]
    )
    registry.resolve("a")
    registry.resolve("b")

    with pytest.raises(PluginConflictError, match="shared"):
        registry.owner_of_switch_type("shared")


def test_owner_of_switch_type_returns_none_for_unknown_type(monkeypatch):
    monkeypatch.setattr(
        registry_module,
        "import_module",
        lambda name: SimpleNamespace(plugin=lambda: FakePlugin(switch_types=("fake",))),
    )
    registry = PluginRegistry(entry_points=list)
    registry.resolve("fake")

    assert registry.owner_of_switch_type("bmv2") is None
