"""switch 子命令与 run.json 输出。"""

from __future__ import annotations

import json

from _helpers import write_run_json

from p4nest.cli import main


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
