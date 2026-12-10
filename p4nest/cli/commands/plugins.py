"""``plugins`` 子命令：列出与查看环境插件。"""

from __future__ import annotations

import argparse

from ...model.errors import P4NestError
from ..common import print_json


def run(args: argparse.Namespace) -> int:
    """执行 ``plugins list/show``。

    Args:
        args: 已解析的命令行参数。

    Returns:
        进程退出码。

    Raises:
        P4NestError: 缺少子命令，或插件未知/无法加载。
    """
    from ...kernel import PluginRegistry

    registry = PluginRegistry()
    command = args.plugins_command
    if command == "list":
        descriptors = [registry.describe(name) for name in registry.names()]
        payload = [
            {
                "name": descriptor.name,
                "source": descriptor.source,
                "target": descriptor.target,
            }
            for descriptor in descriptors
        ]
        if args.json:
            print_json(payload)
        else:
            for descriptor in descriptors:
                print(f"{descriptor.name} ({descriptor.source})")
        return 0

    if command == "show":
        descriptor = registry.describe(args.name)
        manifest = registry.resolve(args.name).manifest
        payload = {
            "name": manifest.name,
            "version": manifest.version,
            "contract_version": manifest.contract_version,
            "source": descriptor.source,
            "target": descriptor.target,
            "switch_types": list(manifest.switch_types),
            "capabilities": sorted(manifest.capabilities),
            "required_commands": list(manifest.required_commands),
            "required_modules": list(manifest.required_modules),
            "description": manifest.description,
        }
        if args.json:
            print_json(payload)
            return 0
        print(f"name: {payload['name']}")
        print(f"version: {payload['version']}")
        print(f"contract: {payload['contract_version']}")
        print(f"source: {payload['source']}")
        print(f"target: {payload['target']}")
        print(f"switch_types: {', '.join(payload['switch_types'])}")
        print(f"capabilities: {', '.join(payload['capabilities'])}")
        print(
            "required_commands: "
            + (", ".join(payload["required_commands"]) or "-")
        )
        print(
            "required_modules: "
            + (", ".join(payload["required_modules"]) or "-")
        )
        print(f"description: {payload['description']}")
        return 0

    raise P4NestError("plugins command is required (list or show)")


__all__ = ["run"]
