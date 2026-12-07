"""编译端口：把 P4 源码变成后端产物。

Responsibilities:
    - 定义 P4 编译的请求/结果词汇。
    - 描述内核记录并稍后安装的产物体。

Boundaries:
    - 这里不放编译器命令、临时文件策略或后端布局；
      这些属于实现 :class:`Compiler` 的插件。
    - 不决定何时编译，也不决定工作区位置。

Thread safety:
    - DTO 不可变；协议不承诺并发安全。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from .diagnostics import Diagnostic


@dataclass(frozen=True)
class CompileRequest:
    """一个待编译的程序。

    Attributes:
        program: 逻辑程序名，用于报告和产物命名。
        source: P4 源文件。
        output_dir: 插件可写的目录，由调用方创建。
        switch_type: 目标后端，例如 ``"bmv2"`` 或 ``"tofino"``。
        options: 已校验的插件选项，内核不解释。
        extra_args: 用户追加的编译器参数。
    """

    program: str
    source: Path
    output_dir: Path
    switch_type: str
    options: Mapping[str, Any]
    extra_args: tuple[str, ...] = ()


@dataclass(frozen=True)
class PipelineArtifacts:
    """编译器产出的后端产物。

    Attributes:
        kind: 后端标识，例如 ``"bmv2"`` 或 ``"tofino"``。
        primary: 主产物（BMv2 JSON、Tofino binary 等）。
        p4info: 后端使用 P4Info 时为其路径，否则为 None。
        auxiliary: 附加产物，例如 ``context.json``。
        fingerprint: 源码 + 选项 + 编译器版本的哈希。

    Invariants:
        - 编译成功后 ``primary`` 非空。
        - 布局由后端决定；内核不猜文件名。
    """

    kind: str
    primary: Path
    p4info: Path | None
    auxiliary: Mapping[str, Path]
    fingerprint: str


@dataclass(frozen=True)
class CompileResult:
    """一次成功编译的结果。

    Attributes:
        artifacts: 编译器的命名产物。
        compiler_version: 工具报告的版本；不可用时为 None。
        diagnostics: 编译期间收集的非致命发现。
        duration_s: 实际耗时，单位为秒；未测量时为 None。
    """

    artifacts: PipelineArtifacts
    compiler_version: str | None = None
    diagnostics: tuple[Diagnostic, ...] = ()
    duration_s: float | None = None


@runtime_checkable
class Compiler(Protocol):
    """把 P4 源码编译为后端产物。

    Responsibilities:
        - 把一个 P4 源文件变成 :class:`PipelineArtifacts`。
        - 以诊断形式报告环境问题和编译发现。

    Invariants:
        - 成功产物非空，并以原子替换方式落盘。
        - 编译失败不留下半成品。
        - 相同源码 + 选项 + 编译器版本产生相同 fingerprint。

    Boundaries:
        - 不得启动数据面或连接交换机。
        - 不得写 ``run.json``。

    Thread safety:
        使用不同输出目录时，可安全并发调用。
    """

    def check(self) -> Sequence[Diagnostic]:
        """返回环境诊断，不执行编译。"""

    def fingerprint(self, request: CompileRequest) -> str:
        """返回用于缓存的确定性 fingerprint。

        Args:
            request: 编译输入。

        Returns:
            源码内容、选项与编译器版本的稳定哈希。
        """

    def compile(self, request: CompileRequest) -> CompileResult:
        """编译请求并返回命名产物。

        Args:
            request: 编译输入。

        Returns:
            产物，以及可选的版本、诊断和耗时。

        Raises:
            CompileError: 编译器缺失、超时或编译失败。
            PluginOptionError: 编译器选项非法。
        """


__all__ = [
    "CompileRequest",
    "CompileResult",
    "Compiler",
    "PipelineArtifacts",
]
