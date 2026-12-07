"""插件检查返回的诊断信息。

Responsibilities:
    - 把 preflight 与能力检查中的非致命发现结构化地交回内核。
    - 在同一值对象里保存级别、稳定错误码、消息与建议。

Boundaries:
    - 诊断不替代程序员错误的异常。
    - 本模块不打印、不记录日志、不翻译消息。

Thread safety:
    - 不可变值，可跨线程共享。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

DiagnosticLevel = Literal["error", "warning", "info"]

_LEVELS = frozenset({"error", "warning", "info"})


@dataclass(frozen=True)
class Diagnostic:
    """关于插件或环境的一条可操作发现。

    Attributes:
        level: 严重级别，取 ``"error"``、``"warning"``、``"info"``。
        code: 稳定的机器可读标识，例如 ``"missing-command"``。
        message: 人类可读描述。
        hint: 建议的下一步；没有安全建议时为 None。
        source: 产生该发现的组件、命令或文件。

    Invariants:
        - 构造时校验 ``level``。
        - ``code`` 与 ``message`` 去空白后非空。
        - 实例不可变。
    """

    level: DiagnosticLevel
    code: str
    message: str
    hint: str | None = None
    source: str | None = None

    def __post_init__(self) -> None:
        """校验必填字段。

        Raises:
            ValueError: 级别未知，或 code/message 为空。
        """
        if self.level not in _LEVELS:
            raise ValueError(f"unknown diagnostic level: {self.level!r}")
        if not self.code.strip():
            raise ValueError("diagnostic code must be non-empty")
        if not self.message.strip():
            raise ValueError("diagnostic message must be non-empty")
