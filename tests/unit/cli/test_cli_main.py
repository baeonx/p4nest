"""CLI 入口、帮助与版本输出。"""

from __future__ import annotations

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


def test_main_without_command_prints_help_and_returns_two(capsys):
    assert main([]) == 2
    assert "usage: p4nest" in capsys.readouterr().out


def test_main_rejects_unknown_command(capsys):
    with pytest.raises(SystemExit) as raised:
        main(["bogus"])

    assert raised.value.code == 2
