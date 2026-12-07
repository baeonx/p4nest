"""插件注册表：发现、校验并按名称解析环境插件。

Responsibilities:
    - 把内置描述与 ``p4nest.plugins`` entry point 合并成唯一清单。
    - 只在 ``resolve()`` 时导入插件模块并调用工厂。
    - 校验 manifest、契约版本与结构协议。

Boundaries:
    - 发现阶段不 import 插件，保证 ``import p4nest`` 不拉起 Mininet。
    - 不缓存插件实例；每次实验由工厂新建。
    - 不解释插件选项，也不启动任何资源。

Thread safety:
    - 发现与解析都不是线程安全的；内核在单线程初始化阶段使用。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from importlib import import_module, metadata
from typing import Any

from ..contracts.errors import PluginLoadError
from ..contracts.plugin import EnvironmentPlugin, PluginDescriptor, PluginManifest
from ..contracts.version import ensure_contract_compatible
from .errors import PluginConflictError, PluginNotFoundError

ENTRY_POINT_GROUP = "p4nest.plugins"

BUILTINS: tuple[PluginDescriptor, ...] = (
    PluginDescriptor(
        name="mininet-bmv2",
        target="p4nest.plugins.mininet_bmv2:plugin",
        source="builtin",
    ),
    PluginDescriptor(
        name="fake",
        target="p4nest.plugins.fake:plugin",
        source="builtin",
    ),
)


def _default_entry_points() -> Iterable[Any]:
    """返回 ``p4nest.plugins`` 组下的 entry point 对象。"""
    try:
        discovered = metadata.entry_points()
    except Exception:  # noqa: BLE001 - 元数据损坏时保持核心可用
        return ()
    if hasattr(discovered, "select"):
        return tuple(discovered.select(group=ENTRY_POINT_GROUP))
    return tuple(discovered.get(ENTRY_POINT_GROUP, ()))


def _entry_point_descriptor(entry_point: Any) -> PluginDescriptor:
    """把 entry point 转成不导入模块的描述符。"""
    dist = getattr(entry_point, "dist", None)
    dist_name = getattr(dist, "name", None)
    source = f"entry-point:{dist_name}" if dist_name else "entry-point"
    return PluginDescriptor(
        name=str(entry_point.name),
        target=str(entry_point.value),
        source=source,
    )


class PluginRegistry:
    """按名称解析环境插件。

    Args:
        entry_points: 返回 entry point 对象的可调用对象；测试可注入。
        builtins: 内置描述符，默认 :data:`BUILTINS`。

    Invariants:
        - 同名描述符冲突立即报错，不静默覆盖。
        - ``names()``/``describe()`` 不导入插件模块。
    """

    def __init__(
        self,
        *,
        entry_points: Callable[[], Iterable[Any]] | None = None,
        builtins: tuple[PluginDescriptor, ...] = BUILTINS,
    ) -> None:
        """保存内置描述与 entry point 提供者。"""
        self._builtins = builtins
        self._entry_points = entry_points or _default_entry_points
        self._descriptors: dict[str, PluginDescriptor] = {}
        self._switch_types: dict[str, tuple[str, ...]] = {}
        self._discovered = False

    def discover(self) -> None:
        """合并内置与 entry point 描述符。

        Raises:
            PluginConflictError: 同一插件名被两个来源声明。
        """
        if self._discovered:
            return
        found: dict[str, PluginDescriptor] = {}
        for descriptor in self._builtins:
            self._add(found, descriptor)
        for entry_point in self._entry_points():
            self._add(found, _entry_point_descriptor(entry_point))
        self._descriptors = found
        self._discovered = True

    @staticmethod
    def _add(
        found: dict[str, PluginDescriptor], descriptor: PluginDescriptor
    ) -> None:
        """登记描述符；同名冲突时报错并列出双方来源。"""
        existing = found.get(descriptor.name)
        if existing is not None:
            raise PluginConflictError(
                f"plugin {descriptor.name!r} is declared by both "
                f"{existing.source!r} and {descriptor.source!r}"
            )
        found[descriptor.name] = descriptor

    def names(self) -> tuple[str, ...]:
        """返回按字母序排列的插件名。"""
        self.discover()
        return tuple(sorted(self._descriptors))

    def describe(self, name: str) -> PluginDescriptor:
        """返回插件描述符，不导入模块。

        Raises:
            PluginNotFoundError: 名称未知。
        """
        self.discover()
        try:
            return self._descriptors[name]
        except KeyError as exc:
            available = ", ".join(sorted(self._descriptors)) or "<none>"
            raise PluginNotFoundError(
                f"unknown plugin {name!r}; available: {available}"
            ) from exc

    def resolve(self, name: str) -> EnvironmentPlugin:
        """导入插件模块并返回一个新的插件实例。

        Args:
            name: 注册表中登记的名称。

        Returns:
            通过 manifest、契约版本与结构协议校验的插件。

        Raises:
            PluginNotFoundError: 名称未知，或目标模块/属性不存在。
            PluginLoadError: 工厂抛错，或 manifest/结构不合约。
            PluginContractError: 契约主版本不兼容。
        """
        descriptor = self.describe(name)
        module_name, separator, attribute = descriptor.target.partition(":")
        if not separator:
            raise PluginNotFoundError(
                f"plugin {name!r} target {descriptor.target!r} must look like "
                "'module:attribute'"
            )
        try:
            module = import_module(module_name)
        except Exception as exc:
            raise PluginNotFoundError(
                f"could not import plugin {name!r} from {descriptor.target!r}: {exc}"
            ) from exc
        factory = getattr(module, attribute, None)
        if not callable(factory):
            raise PluginNotFoundError(
                f"plugin {name!r} target {descriptor.target!r} is not callable"
            )
        try:
            plugin = factory()
        except Exception as exc:
            raise PluginLoadError(
                f"plugin {name!r} factory failed: {exc}",
                code="plugin-load-failed",
            ) from exc

        manifest = getattr(plugin, "manifest", None)
        if not isinstance(manifest, PluginManifest):
            raise PluginLoadError(
                f"plugin {name!r} did not expose a valid PluginManifest",
                code="invalid-manifest",
            )
        ensure_contract_compatible(manifest.contract_version)
        if not isinstance(plugin, EnvironmentPlugin):
            raise PluginLoadError(
                f"plugin {name!r} does not implement EnvironmentPlugin",
                code="invalid-manifest",
            )
        self._switch_types[name] = tuple(manifest.switch_types)
        return plugin

    def owner_of_switch_type(self, switch_type: str) -> str | None:
        """返回声明了 ``switch_type`` 的唯一插件名。

        只统计已经 ``resolve()`` 过的插件；未解析的插件不会被提前导入。

        Raises:
            PluginConflictError: 多个插件声明同一 ``switch_type``。
        """
        owners = sorted(
            name
            for name, switch_types in self._switch_types.items()
            if switch_type in switch_types
        )
        if len(owners) > 1:
            raise PluginConflictError(
                f"switch_type {switch_type!r} is declared by multiple plugins: "
                + ", ".join(owners)
            )
        return owners[0] if owners else None
