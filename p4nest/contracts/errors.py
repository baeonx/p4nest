"""插件契约的稳定错误词汇表。

Responsibilities:
    - 给插件一套统一的错误层次，用于翻译后端失败。
    - 保持 ``code`` 稳定，调用方无需解析文案即可分支。

Boundaries:
    - 不导入任何后端库；翻译 ``grpc.RpcError`` 或 Mininet 异常是插件的职责。
    - 不决定重试策略，只携带 ``retryable`` 提示。

Thread safety:
    - 异常在每次失败时创建，不跨线程共享。
"""

from __future__ import annotations

from typing import Any, Mapping


class ContractError(Exception):
    """所有契约违规的基类。

    Attributes:
        code: 稳定的机器可读标识；默认取具体类的 ``default_code``。
        retryable: 仅当重试同一调用可能成功时为 True。
        hint: 给用户的可操作下一步，或 None。
        details: 构造时复制的结构化上下文。

    Invariants:
        - ``code`` 不含人类文案；文案可以自由修改。
        - ``details`` 是私有副本，之后修改源映射不会影响错误对象。
    """

    default_code = "contract-error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        retryable: bool = False,
        hint: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        """初始化错误对象。

        Args:
            message: 人类可读描述，调用方不应解析。
            code: 稳定的机器可读错误码；默认取 ``default_code``。
            retryable: 仅对可恢复的环境故障为 True。
            hint: 给用户的下一步建议。
            details: 结构化上下文，会复制到 ``self.details``。
        """
        super().__init__(message)
        self.code = code or self.default_code
        self.retryable = retryable
        self.hint = hint
        self.details = dict(details or {})


class PluginError(ContractError):
    """插件发现与生命周期失败的基类。"""

    default_code = "plugin"


class PluginLoadError(PluginError):
    """插件模块无法导入时抛出。"""

    default_code = "plugin-load"


class PluginContractError(PluginError):
    """插件 manifest 或契约版本非法时抛出。"""

    default_code = "plugin-contract"


class PluginOptionError(PluginError):
    """插件选项未知或格式错误时抛出。"""

    default_code = "plugin-option"


class CompileError(ContractError):
    """编译端口无法产出产物时抛出。"""

    default_code = "compile"


class DataPlaneError(ContractError):
    """数据面无法启动、运行或停止时抛出。"""

    default_code = "dataplane"


class ControlPlaneError(ContractError):
    """控制通道无法连接或下发更新时抛出。"""

    default_code = "controlplane"


class ProbeError(ContractError):
    """抓包或注入报文失败时抛出。"""

    default_code = "probe"


class UnsupportedOperation(ContractError):
    """插件未实现某个可选操作时抛出。

    Invariants:
        - 永远不可重试：能力缺失不是瞬时故障。
    """

    default_code = "unsupported-operation"
