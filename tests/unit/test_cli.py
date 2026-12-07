import json

import pytest

from p4nest.cli import _build_parser, main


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
