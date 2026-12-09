import pytest

from p4nest.model.errors import ControlPlaneError
from p4nest.model.topology import HostSpec, SwitchSpec, Topology
from p4nest.shell.lab import Lab


def make_lab(tmp_path) -> Lab:
    topology = Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches={"s1": SwitchSpec(name="s1")},
        links=(),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )
    return Lab(topology)


def test_run_starts_control_only_when_requested(monkeypatch, tmp_path):
    lab = make_lab(tmp_path)
    calls = {}

    def fake_up(*, force=False, start_control=True):
        calls["up"] = (force, start_control)

    monkeypatch.setattr(lab, "up", fake_up)
    monkeypatch.setattr(lab, "cli", lambda: calls.setdefault("cli", True))
    monkeypatch.setattr(lab, "stop", lambda: calls.setdefault("stop", True))

    assert lab.run(control=True) is None

    assert calls["up"] == (False, True)
    assert calls["cli"] is True
    assert calls["stop"] is True


def test_run_leaves_control_disabled_by_default(monkeypatch, tmp_path):
    lab = make_lab(tmp_path)
    calls = {}

    def fake_up(*, force=False, start_control=True):
        calls["up"] = (force, start_control)

    monkeypatch.setattr(lab, "up", fake_up)
    monkeypatch.setattr(lab, "cli", lambda: calls.setdefault("cli", True))
    monkeypatch.setattr(lab, "stop", lambda: calls.setdefault("stop", True))

    assert lab.run() is None

    assert calls["up"] == (False, False)
    assert calls["cli"] is True
    assert calls["stop"] is True


@pytest.mark.parametrize(
    ("cli", "read_only"),
    [(False, False), (True, True)],
)
def test_run_rejects_control_without_interactive_cli(
    monkeypatch, tmp_path, cli, read_only
):
    lab = make_lab(tmp_path)
    monkeypatch.setattr(lab, "up", lambda **kwargs: pytest.fail("up must not run"))

    with pytest.raises(ControlPlaneError, match="interactive CLI"):
        lab.run(cli=cli, read_only=read_only, control=True)
