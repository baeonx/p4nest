"""契约版本与兼容规则。

Responsibilities:
    - 维护 ``CONTRACT_VERSION``，作为内核与插件契约代际的唯一来源。
    - 解析 ``MAJOR.MINOR`` 并判定插件是否可加载。

Boundaries:
    - 只依赖标准库与 ``contracts.errors``。
    - 不读取环境变量、文件或包元数据。

Thread safety:
    - ``CONTRACT_VERSION`` 不可变；解析过程无共享状态。
"""

from __future__ import annotations

import re

from .errors import PluginContractError

CONTRACT_VERSION = "1.0"

_VERSION_RE = re.compile(r"^(\d+)\.(\d+)$")


def parse_contract_version(value: str) -> tuple[int, int]:
    """解析 ``MAJOR.MINOR`` 形式的契约版本。

    Args:
        value: 形如 ``"1.0"`` 的版本字符串；不接受空白或前缀。

    Returns:
        ``(major, minor)`` 整数对。

    Raises:
        PluginContractError: ``value`` 不是字符串，或不符合 ``MAJOR.MINOR``。
    """
    if not isinstance(value, str):
        raise PluginContractError(
            f"contract version must be a string, got {type(value).__name__}",
            code="invalid-contract-version",
        )
    match = _VERSION_RE.match(value)
    if match is None:
        raise PluginContractError(
            f"contract version {value!r} must look like 'MAJOR.MINOR'",
            code="invalid-contract-version",
            hint="use the version exported by p4nest.contracts",
        )
    return int(match.group(1)), int(match.group(2))


def ensure_contract_compatible(
    plugin_version: str,
    kernel_version: str = CONTRACT_VERSION,
) -> None:
    """确保插件契约版本可被当前内核加载。

    插件 major 必须与内核相同，minor 不得高于内核。更高的 minor 可能依赖
    内核不认识的字段，因此拒绝而不是降级。

    Args:
        plugin_version: 插件 manifest 声明的契约版本。
        kernel_version: 内核支持的契约版本。

    Raises:
        PluginContractError: 任一版本格式非法，或 major 不同 / minor 更高。
            合法但不兼容时，错误码为 ``contract-version-mismatch``。
    """
    plugin_major, plugin_minor = parse_contract_version(plugin_version)
    kernel_major, kernel_minor = parse_contract_version(kernel_version)

    if plugin_major != kernel_major or plugin_minor > kernel_minor:
        raise PluginContractError(
            "plugin contract "
            f"{plugin_version} is not compatible with kernel contract {kernel_version}",
            code="contract-version-mismatch",
            hint=f"install a plugin built for contract {CONTRACT_VERSION}",
            details={
                "plugin": plugin_version,
                "kernel": kernel_version,
            },
        )
