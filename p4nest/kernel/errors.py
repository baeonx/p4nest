"""内核层错误。

Responsibilities:
    - 把内核的配置、注册表、能力协商与状态机失败表达为稳定异常。
    - 让外壳只需捕获 ``P4NestError`` 一个基类。

Boundaries:
    - 不包含插件实现细节，也不翻译后端的原生异常。
    - 不依赖 contracts、model、插件或外壳。

Thread safety:
    - 异常类型无状态，可跨线程抛出。
"""

from __future__ import annotations

from collections.abc import Sequence

from ..model.errors import P4NestError


class KernelError(P4NestError):
    """内核错误的公共基类。"""


class ConfigurationError(KernelError):
    """实验配置缺少必填项或包含非法值。"""


class PluginNotFoundError(KernelError):
    """按名称找不到插件，或插件模块无法导入。"""


class PluginConflictError(KernelError):
    """同一插件名或 switch_type 被多个来源声明。"""


class InvalidStateTransition(KernelError):
    """实验状态机拒绝了非法转换。

    Attributes:
        current: 当前状态。
        requested: 被拒绝的目标状态。
    """

    def __init__(self, current: object, requested: object) -> None:
        """记录被拒绝的转换。"""
        self.current = current
        self.requested = requested
        super().__init__(
            f"cannot transition from {current} to {requested}"
        )


class CapabilityError(KernelError):
    """插件缺少这次实验所需的能力。

    Attributes:
        missing: 缺失能力名，按字母序排列。
    """

    def __init__(self, message: str, *, missing: tuple[str, ...] = ()) -> None:
        """保存缺失能力，供调用方生成诊断。"""
        self.missing = missing
        super().__init__(message)


class UnsupportedSwitchTypeError(KernelError):
    """所选插件没有声明计划中的 ``switch_type``。

    Attributes:
        unsupported: 插件不支持的类型，按字母序排列。
        supported: 插件声明的类型，按字母序排列。
    """

    def __init__(
        self,
        unsupported: Sequence[str],
        supported: Sequence[str],
        *,
        plugin: str,
    ) -> None:
        """记录不支持的类型与插件的可用类型。"""
        self.unsupported = tuple(sorted(unsupported))
        self.supported = tuple(sorted(supported))
        available = ", ".join(self.supported) or "<none>"
        super().__init__(
            f"plugin {plugin!r} does not support switch_type(s): "
            f"{', '.join(self.unsupported)}; supported: {available}"
        )


class ExperimentBusyError(KernelError):
    """同一进程已有活动实验，拒绝启动第二个。"""
