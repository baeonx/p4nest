"""build / run / validate 命令与参数映射。"""

from __future__ import annotations

import pytest
from _helpers import FakeLab, minimal_payload, write_topology

from p4nest.cli import _build_parser, main


def test_run_parser_accepts_control():
    args = _build_parser().parse_args(["run", "--topo", "topology.json", "--control"])

    assert args.control is True


def test_run_parser_control_is_opt_in():
    args = _build_parser().parse_args(["run", "--topo", "topology.json"])

    assert args.control is False


def test_validate_prints_topology_summary(tmp_path, capsys):
    path = write_topology(tmp_path, minimal_payload())

    assert main(["validate", "--topo", str(path), "--workdir", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "topology: t hosts=1 switches=1 links=1\n"


def test_validate_reports_missing_topology(tmp_path, capsys):
    missing = tmp_path / "missing.json"

    assert main(["validate", "--topo", str(missing)]) == 1
    assert "error: topology file does not exist" in capsys.readouterr().err


def test_validate_reports_invalid_json(tmp_path, capsys):
    path = tmp_path / "bad.json"
    path.write_text("{", encoding="utf-8")

    assert main(["validate", "--topo", str(path)]) == 1
    assert "error:" in capsys.readouterr().err


def test_build_parser_accepts_plugin_and_options():
    args = _build_parser().parse_args(
        [
            "build",
            "--topo",
            "topology.json",
            "--plugin",
            "fake",
            "--plugin-opt",
            "grpc_base=60001",
        ]
    )

    assert args.plugin == "fake"
    assert args.plugin_opt == ["grpc_base=60001"]


def test_run_parser_accepts_plugin_and_options():
    args = _build_parser().parse_args(
        [
            "run",
            "--topo",
            "topology.json",
            "--plugin",
            "mininet-bmv2",
            "--plugin-opt",
            "bmv2_exe=/opt/simple_switch_grpc",
        ]
    )

    assert args.plugin == "mininet-bmv2"
    assert args.plugin_opt == ["bmv2_exe=/opt/simple_switch_grpc"]


def test_cli_maps_plugin_and_options_to_lab(monkeypatch):
    captured = {}

    def from_topology(path, **kwargs):
        captured["path"] = path
        captured.update(kwargs)
        return FakeLab()

    monkeypatch.setattr("p4nest.cli.commands.lab.Lab.from_topology", from_topology)

    assert (
        main(
            [
                "build",
                "--topo",
                "topology.json",
                "--plugin",
                "mininet-bmv2",
                "--plugin-opt",
                "grpc_base=60001",
                "--plugin-opt",
                "bmv2_exe=/opt/simple_switch_grpc",
            ]
        )
        == 0
    )
    assert captured["plugin"] == "mininet-bmv2"
    assert captured["plugin_options"] == {
        "grpc_base": 60001,
        "bmv2_exe": "/opt/simple_switch_grpc",
    }


def test_cli_rejects_malformed_plugin_option(capsys):
    assert main(["build", "--topo", "topology.json", "--plugin-opt", "grpc_base"]) == 1
    assert "KEY=VALUE" in capsys.readouterr().err


def test_cli_maps_p4c_plugin_option_to_lab(monkeypatch):
    captured = {}

    def from_topology(path, **kwargs):
        captured.update(kwargs)
        return FakeLab()

    monkeypatch.setattr("p4nest.cli.commands.lab.Lab.from_topology", from_topology)

    assert (
        main(
            [
                "build",
                "--topo",
                "topology.json",
                "--plugin",
                "mininet-bmv2",
                "--plugin-opt",
                "p4c=/opt/p4c",
            ]
        )
        == 0
    )
    assert captured["plugin_options"] == {"p4c": "/opt/p4c"}


@pytest.mark.parametrize(
    "legacy_args",
    [
        ["--p4c", "/opt/p4c"],
        ["--p4c-arg=--target"],
        ["--bmv2-exe", "/opt/simple_switch_grpc"],
        ["--grpc-base", "60001"],
        ["--thrift-base", "7001"],
        ["--device-id-base", "7"],
    ],
)
def test_cli_rejects_removed_backend_flags(legacy_args):
    with pytest.raises(SystemExit) as raised:
        _build_parser().parse_args(
            ["run", "--topo", "topology.json", *legacy_args]
        )

    assert raised.value.code == 2
