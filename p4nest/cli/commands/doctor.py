"""``doctor`` 子命令：检查运行依赖。"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys


def run() -> int:
    """打印运行环境依赖检查结果。

    Returns:
        存在缺失依赖时返回 1，否则返回 0。

    Note:
        当前仍硬编码 Mininet/BMv2 依赖；后续改为读取插件 manifest。
    """
    checks: list[tuple[str, bool, str]] = []
    checks.append(
        (
            "python",
            sys.version_info >= (3, 10),
            f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        )
    )
    for module in ("mininet", "grpc", "p4"):
        checks.append(
            (
                f"module:{module}",
                importlib.util.find_spec(module) is not None,
                "",
            )
        )
    for binary in ("simple_switch_grpc", "p4c-bm2-ss", "tc"):
        path = shutil.which(binary)
        checks.append((f"binary:{binary}", path is not None, path or ""))
    checks.append(("root", hasattr(os, "geteuid") and os.geteuid() == 0, ""))

    failed = False
    for name, ok, detail in checks:
        state = "ok" if ok else "missing"
        if not ok and name != "root":
            failed = True
        suffix = f" ({detail})" if detail else ""
        print(f"[{state}] {name}{suffix}")
    return 1 if failed else 0


__all__ = ["run"]
