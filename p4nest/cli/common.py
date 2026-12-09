"""CLI 共享的解析与输出辅助。

Responsibilities:
    - 读取 JSON 文件并翻译为 ``P4NestError``。
    - 解析 ``--plugin-opt KEY=VALUE``。
    - 统一 JSON 输出格式。

Boundaries:
    - 不执行命令、不访问网络、不导入插件实现。

Thread safety:
    - 纯函数；无共享可变状态。
"""

from __future__ import annotations

import json
from pathlib import Path

from ..model.errors import P4NestError


def read_json(path: str, label: str) -> object:
    """读取 JSON 文件。

    Args:
        path: 文件路径。
        label: 错误信息中的文件类型。

    Returns:
        已解析的 JSON 值。

    Raises:
        P4NestError: 文件不可读或 JSON 非法。
    """
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise P4NestError(f"cannot read {label} {path}: {exc}") from exc


def parse_plugin_options(items: list[str] | None) -> dict[str, object]:
    """解析 ``--plugin-opt KEY=VALUE`` 列表。

    Args:
        items: 原始 ``KEY=VALUE`` 文本；``None`` 表示没有提供。

    Returns:
        键到值的字典；值优先按 JSON 解析，失败时保留字符串。

    Raises:
        P4NestError: 缺少 ``=`` 或键为空。
    """
    options: dict[str, object] = {}
    for item in items or ():
        key, separator, raw = item.partition("=")
        if not separator or not key.strip():
            raise P4NestError(
                f"invalid --plugin-opt {item!r}; expected KEY=VALUE"
            )
        try:
            value: object = json.loads(raw)
        except json.JSONDecodeError:
            value = raw
        options[key.strip()] = value
    return options


def print_json(value: object) -> None:
    """按统一格式打印 JSON。"""
    print(json.dumps(value, indent=2, ensure_ascii=False))


__all__ = ["parse_plugin_options", "print_json", "read_json"]
