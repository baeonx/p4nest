"""``mininet-bmv2`` 插件选项的默认值与校验。

Responsibilities:
    - 定义 BMv2 可执行文件、端口基准与 device ID 基准的唯一默认值。
    - 把用户给出的旧后端参数归一化成插件选项。
    - 在插件边界拒绝非法类型与范围。

Boundaries:
    - 只处理插件选项，不启动进程、不分配实际端口。
    - 不依赖 Mininet、gRPC 或 P4Runtime。

Thread safety:
    - 纯函数，无共享可变状态。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...contracts.errors import PluginOptionError

DEFAULT_BMV2_EXE = "simple_switch_grpc"
DEFAULT_GRPC_BASE = 50051
DEFAULT_THRIFT_BASE = 9090
DEFAULT_DEVICE_ID_BASE = 0
DEFAULT_P4C = "p4c-bm2-ss"

_ALLOWED_OPTIONS = frozenset(
    {
        "log_dir",
        "control_socket",
        "p4c",
        "p4c_args",
        "bmv2_exe",
        "grpc_base",
        "thrift_base",
        "device_id_base",
        "cpu_port",
        "priority_queues",
    }
)


def _text(value: object, name: str, default: str) -> str:
    """返回非空字符串选项。"""
    if value is None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise PluginOptionError(
            f"mininet-bmv2 option {name!r} must be a non-empty string"
        )
    return value


def _p4c_args(value: object) -> tuple[str, ...]:
    """把 ``p4c_args`` 归一化为字符串元组。"""
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    try:
        items = tuple(value)  # type: ignore[arg-type]
    except TypeError as exc:
        raise PluginOptionError(
            "mininet-bmv2 option 'p4c_args' must be a sequence of strings"
        ) from exc
    if not all(isinstance(item, str) for item in items):
        raise PluginOptionError(
            "mininet-bmv2 option 'p4c_args' must contain strings"
        )
    return items


def _port(value: object, name: str, default: int) -> int:
    """返回 1..65535 的整数端口基准。"""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise PluginOptionError(
            f"mininet-bmv2 option {name!r} must be an integer"
        )
    if not 1 <= value <= 65535:
        raise PluginOptionError(
            f"mininet-bmv2 option {name!r} must be within 1..65535"
        )
    return value


def _optional_port(value: object, name: str) -> int | None:
    """返回可选的 1..65535 端口。"""
    if value is None:
        return None
    return _port(value, name, 1)


def _optional_text(value: object, name: str) -> str | None:
    """把可选的字符串或整数选项归一化为非空文本。"""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise PluginOptionError(
            f"mininet-bmv2 option {name!r} must be a string or integer"
        )
    text = str(value)
    if not text.strip():
        raise PluginOptionError(
            f"mininet-bmv2 option {name!r} must not be empty"
        )
    return text


def _device_id_base(value: object) -> int:
    """返回非负的 device ID 基准。"""
    if value is None:
        return DEFAULT_DEVICE_ID_BASE
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PluginOptionError(
            "mininet-bmv2 option 'device_id_base' must be an integer >= 0"
        )
    return value


def normalize_options(options: Mapping[str, Any]) -> dict[str, Any]:
    """校验并补全 ``mininet-bmv2`` 插件选项。

    Args:
        options: 原始插件选项；缺失的后端键使用默认值。

    Returns:
        含默认值的新字典；路径类键原样保留。

    Raises:
        PluginOptionError: 出现未知键，或类型/范围非法。
    """
    unknown = sorted(set(options) - _ALLOWED_OPTIONS)
    if unknown:
        raise PluginOptionError(
            "unknown mininet-bmv2 plugin options: " + ", ".join(unknown)
        )
    result = dict(options)
    result["p4c"] = _text(options.get("p4c"), "p4c", DEFAULT_P4C)
    result["p4c_args"] = _p4c_args(options.get("p4c_args"))
    result["bmv2_exe"] = _text(
        options.get("bmv2_exe"), "bmv2_exe", DEFAULT_BMV2_EXE
    )
    result["grpc_base"] = _port(
        options.get("grpc_base"), "grpc_base", DEFAULT_GRPC_BASE
    )
    result["thrift_base"] = _port(
        options.get("thrift_base"), "thrift_base", DEFAULT_THRIFT_BASE
    )
    result["device_id_base"] = _device_id_base(options.get("device_id_base"))
    result["cpu_port"] = _optional_port(
        options.get("cpu_port"), "cpu_port"
    )
    result["priority_queues"] = _optional_text(
        options.get("priority_queues"), "priority_queues"
    )
    return result


__all__ = [
    "DEFAULT_BMV2_EXE",
    "DEFAULT_DEVICE_ID_BASE",
    "DEFAULT_GRPC_BASE",
    "DEFAULT_P4C",
    "DEFAULT_THRIFT_BASE",
    "normalize_options",
]
