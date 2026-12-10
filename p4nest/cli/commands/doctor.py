"""``doctor`` 子命令：按插件 manifest 检查运行依赖。

Responsibilities:
    - 检查 Python 版本与 root 权限。
    - 解析已注册插件，并检查 manifest 声明的模块与命令。
    - 汇总插件解析失败，避免一个坏插件中断整轮检查。

Boundaries:
    - 只报告缺失依赖，不安装、不启动任何资源。
    - 不解释插件选项，也不读取拓扑或 flows。

Side effects:
    向 stdout 打印检查结果。

Thread safety:
    无共享可变状态；每次调用独立执行。
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys

from ...contracts.errors import ContractError
from ...kernel import PluginRegistry
from ...model.errors import P4NestError


def run(*, registry: PluginRegistry | None = None) -> int:
    """检查运行环境依赖。

    Args:
        registry: 插件注册表；``None`` 时使用默认注册表。

    Returns:
        存在缺失依赖时返回 1，否则返回 0。

    Side effects:
        向 stdout 打印每项检查结果。
    """
    if registry is None:
        registry = PluginRegistry()

    version = (
        f"{sys.version_info.major}.{sys.version_info.minor}"
        f".{sys.version_info.micro}"
    )
    checks: list[tuple[str, bool, str]] = [
        ("python", sys.version_info >= (3, 10), version)
    ]
    checks.extend(_plugin_checks(registry))
    checks.append(("root", hasattr(os, "geteuid") and os.geteuid() == 0, ""))

    failed = False
    for name, ok, detail in checks:
        state = "ok" if ok else "missing"
        if not ok and name != "root":
            failed = True
        suffix = f" ({detail})" if detail else ""
        print(f"[{state}] {name}{suffix}")
    return 1 if failed else 0


def _plugin_checks(registry: PluginRegistry) -> list[tuple[str, bool, str]]:
    """按 manifest 收集插件、Python 模块与外部命令检查项。

    Args:
        registry: 已发现插件的注册表。

    Returns:
        ``(名称, 是否可用, 详情)`` 列表；同一模块或命令只检查一次。

    Side effects:
        解析插件会导入插件模块；依赖缺失时记录为失败项。
    """
    plugin_checks: list[tuple[str, bool, str]] = []
    modules: dict[str, bool] = {}
    commands: dict[str, str | None] = {}
    for name in registry.names():
        try:
            plugin = registry.resolve(name)
        except (P4NestError, ContractError) as exc:
            plugin_checks.append((f"plugin:{name}", False, str(exc)))
            continue

        manifest = plugin.manifest
        plugin_checks.append((f"plugin:{name}", True, manifest.version))
        for module in manifest.required_modules:
            modules.setdefault(module, importlib.util.find_spec(module) is not None)
        for command in manifest.required_commands:
            commands.setdefault(command, shutil.which(command))

    plugin_checks.extend(
        (f"module:{module}", ok, "")
        for module, ok in modules.items()
    )
    plugin_checks.extend(
        (f"binary:{command}", path is not None, path or "")
        for command, path in commands.items()
    )
    return plugin_checks


__all__ = ["run"]
