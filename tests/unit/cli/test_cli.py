import json

import pytest

from p4nest import __version__
from p4nest.cli import _build_parser, main


def test_version_flag_prints_version(capsys):
    with pytest.raises(SystemExit) as raised:
        _build_parser().parse_args(["--version"])

    assert raised.value.code == 0
    assert capsys.readouterr().out.strip() == f"p4nest {__version__}"


def test_help_includes_description_and_examples(capsys):
    with pytest.raises(SystemExit) as raised:
        _build_parser().parse_args(["--help"])

    output = capsys.readouterr().out
    assert raised.value.code == 0
    assert "P4 network emulation and switch toolkit." in output
    assert "Examples:" in output
    assert "COMMAND" in output


def test_run_parser_accepts_control():
    args = _build_parser().parse_args(["run", "--topo", "topology.json", "--control"])

    assert args.control is True


def test_run_parser_control_is_opt_in():
    args = _build_parser().parse_args(["run", "--topo", "topology.json"])

    assert args.control is False


def write_topology(tmp_path, payload):
    path = tmp_path / "topology.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def minimal_payload():
    return {
        "name": "t",
        "hosts": {"h1": {"ip": "10.0.0.1/24"}},
        "switches": {"s1": {}},
        "links": [["h1", "s1-p1"]],
    }


def test_main_without_command_prints_help_and_returns_two(capsys):
    assert main([]) == 2
    assert "usage: p4nest" in capsys.readouterr().out


def test_main_rejects_unknown_command(capsys):
    with pytest.raises(SystemExit) as raised:
        main(["bogus"])

    assert raised.value.code == 2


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


class _FakeReport:
    def summary(self) -> str:
        return "fake report"


class _FakeLab:
    def build(self, *, force: bool = False):
        return _FakeReport()

    def run(self, **kwargs):
        return None


def test_cli_maps_plugin_and_options_to_lab(monkeypatch):
    captured = {}

    def from_topology(path, **kwargs):
        captured["path"] = path
        captured.update(kwargs)
        return _FakeLab()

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
        return _FakeLab()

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


def test_plugins_list_prints_builtin_names(capsys):
    assert main(["plugins", "list"]) == 0
    output = capsys.readouterr().out

    assert "mininet-bmv2" in output
    assert "fake" in output


def test_plugins_list_supports_json(capsys):
    assert main(["plugins", "list", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)

    assert {item["name"] for item in payload} == {"fake", "mininet-bmv2"}


def test_plugins_show_prints_manifest(capsys):
    assert main(["plugins", "show", "fake"]) == 0
    output = capsys.readouterr().out

    assert "name: fake" in output
    assert "switch_types: fake" in output
    assert "contract: 1.1" in output
    assert "required_modules: -" in output


def test_plugins_show_rejects_unknown_plugin(capsys):
    assert main(["plugins", "show", "missing"]) == 1
    assert "unknown plugin 'missing'" in capsys.readouterr().err


def write_run_json(tmp_path):
    path = tmp_path / "run.json"
    path.write_text(
        json.dumps(
            {
                "status": "started",
                "control_socket": "/tmp/control.sock",
                "flows_path": "/tmp/flows.json",
                "switches": {
                    "s1": {
                        "grpc_port": 50051,
                        "device_id": 0,
                        "p4info_path": "/tmp/s1.p4info.txtpb",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def test_switch_list_prints_run_json_fields(tmp_path, capsys):
    run = write_run_json(tmp_path)

    assert main(["switch", "list", "--run", str(run)]) == 0
    output = capsys.readouterr().out

    assert "status: started" in output
    assert "control_socket: /tmp/control.sock" in output
    assert "s1: grpc=50051 device_id=0 p4info=/tmp/s1.p4info.txtpb" in output


def test_switch_list_supports_json(tmp_path, capsys):
    run = write_run_json(tmp_path)

    assert main(["switch", "list", "--run", str(run), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)

    assert payload["status"] == "started"
    assert payload["switches"]["s1"]["grpc_port"] == 50051


def test_switch_without_subcommand_returns_one(capsys):
    assert main(["switch"]) == 1
    assert "switch command is required" in capsys.readouterr().err
