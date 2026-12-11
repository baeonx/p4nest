"""plugins 子命令输出。"""

from __future__ import annotations

import json

from p4nest.cli import main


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
