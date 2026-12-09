"""迁移命令的文件读取与输出路径解析。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..model.errors import FlowError


def load_json(path: Path, label: str) -> Any:
    """读取并解析 JSON 文件，把 I/O 与语法错误翻译成 ``FlowError``。

    Args:
        path: 要读取的文件路径。
        label: 错误信息中使用的文件类型标签，例如 ``"topology"``。

    Returns:
        解析后的 JSON 值。

    Raises:
        FlowError: 文件不可读、编码非法或 JSON 语法错误。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise FlowError(f"cannot read {label} {path}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise FlowError(f"invalid {label} JSON in {path}: {exc}") from exc


def resolve_output(
    base: Path,
    output: str | Path | None,
    *,
    force: bool,
) -> Path:
    """确定 ``flows.json`` 的写入路径并检查覆盖规则。

    Args:
        base: 默认输出与相对输出路径的基准目录。
        output: 调用方指定的输出路径；``None`` 表示 ``base/flows.json``。
        force: 为 ``True`` 时允许覆盖已有文件。

    Returns:
        解析后的绝对输出路径。

    Raises:
        FlowError: 目标已存在且 ``force`` 为 ``False``，或目标本身是目录。
    """
    if output is None:
        output_path = base / "flows.json"
    else:
        candidate = Path(output).expanduser()
        output_path = candidate if candidate.is_absolute() else base / candidate
    output_path = output_path.resolve()
    if output_path.exists() and not force:
        raise FlowError(f"output already exists: {output_path}")
    if output_path.exists() and output_path.is_dir():
        raise FlowError(f"output path is a directory: {output_path}")
    return output_path
