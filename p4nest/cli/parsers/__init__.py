"""CLI 参数模块：按命令族组织参数声明。"""

from __future__ import annotations

from .admin import (
    add_admin_parsers,
    add_doctor_parser,
    add_migrate_parser,
    add_plugins_parsers,
    add_validate_parser,
)
from .lab import add_build_parser, add_lab_parsers, add_run_parser
from .switch import add_switch_parsers

__all__ = [
    "add_admin_parsers",
    "add_build_parser",
    "add_doctor_parser",
    "add_lab_parsers",
    "add_migrate_parser",
    "add_plugins_parsers",
    "add_run_parser",
    "add_switch_parsers",
    "add_validate_parser",
]
