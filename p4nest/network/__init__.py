"""Mininet 网络实现的兼容入口。

Responsibilities:
    - 保留 ``p4nest.network`` 旧 import 路径。
    - 按需转发到 ``plugins.mininet_bmv2`` 的实现。

Boundaries:
    - 模块导入不加载 Mininet；只有访问导出名时才加载。
    - 新代码应直接从插件导入。

Thread safety:
    - 仅转发属性，无可变状态。
"""

from __future__ import annotations

_EXPORTS = {
    "P4Host": ("..plugins.mininet_bmv2.host", "P4Host"),
    "Bmv2Switch": ("..plugins.mininet_bmv2.bmv2_switch", "Bmv2Switch"),
    "MininetNetwork": ("..plugins.mininet_bmv2.builder", "MininetNetwork"),
    "build_network": ("..plugins.mininet_bmv2.builder", "build_network"),
}

__all__ = ["Bmv2Switch", "MininetNetwork", "P4Host", "build_network"]


def __getattr__(name: str):
    """按需加载插件实现并缓存到模块命名空间。

    Args:
        name: 请求的导出名。

    Returns:
        对应的插件实现。

    Raises:
        AttributeError: 名称不在兼容清单中。
    """
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute = target
    from importlib import import_module

    value = getattr(import_module(module_name, __package__), attribute)
    globals()[name] = value
    return value
