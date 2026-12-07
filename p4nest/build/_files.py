"""构建包共享的文件系统判定。"""

from __future__ import annotations

from pathlib import Path


def artifact_ok(path: Path) -> bool:
    """确认产物存在且非空。"""
    return path.is_file() and path.stat().st_size > 0
