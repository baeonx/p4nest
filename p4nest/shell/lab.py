"""外壳编排辅助：把计划与内核错误翻译成 legacy 词汇。

Responsibilities:
    - 为每台交换机生成内核可安装的 ``PipelineArtifacts``。
    - 把契约错误翻译成 ``Lab`` 既有的异常类型。

Boundaries:
    - 不启动网络、不连接交换机、不决定生命周期顺序。
    - 不依赖 Mininet、gRPC 或 P4Runtime。

Thread safety:
    - 纯函数，无共享状态。
"""

from __future__ import annotations

from ..contracts.compiler import Compiler, CompileRequest, PipelineArtifacts
from ..contracts.errors import (
    CompileError as ContractCompileError,
)
from ..contracts.errors import (
    ControlPlaneError as ContractControlPlaneError,
)
from ..contracts.errors import (
    DataPlaneError,
)
from ..model.errors import BuildError, ControlPlaneError, NetworkError
from ..kernel.errors import KernelError
from ..model.plan import ProgramPlan, TopologyPlan


def artifacts_by_switch(
    plan: TopologyPlan, compiler: Compiler
) -> dict[str, PipelineArtifacts]:
    """为每台有程序的交换机生成安装产物。

    Args:
        plan: 已构建的拓扑计划。
        compiler: 用于计算产物指纹的编译器端口。

    Returns:
        交换机名到产物的映射；无 P4 程序的交换机不出现。

    Raises:
        CompileError: 源文件在构建后消失，无法计算指纹。
    """
    result: dict[str, PipelineArtifacts] = {}
    for name, switch in plan.switches.items():
        program = switch.program_plan
        if program is None:
            continue
        result[name] = PipelineArtifacts(
            kind=switch.switch_type,
            primary=program.json_path,
            p4info=program.p4info_path,
            auxiliary={},
            fingerprint=_fingerprint(program, switch.switch_type, compiler),
        )
    return result


def translate_error(exc: BaseException) -> BaseException:
    """把内核/契约错误翻译成 ``Lab`` 既有异常。

    Args:
        exc: 原始异常。

    Returns:
        对应的 legacy 异常；无法识别时原样返回。
    """
    if isinstance(exc, ContractCompileError):
        return BuildError(str(exc))
    if isinstance(exc, ContractControlPlaneError):
        return ControlPlaneError(str(exc))
    if isinstance(exc, DataPlaneError):
        return NetworkError(str(exc))
    if isinstance(exc, KernelError):
        return NetworkError(str(exc))
    return exc


def _fingerprint(program: ProgramPlan, switch_type: str, compiler: Compiler) -> str:
    """返回产物指纹；预编译程序没有源码时为空串。"""
    if program.source is None:
        return ""
    request = CompileRequest(
        program=program.name,
        source=program.source,
        output_dir=program.json_path.parent,
        switch_type=switch_type,
        options={},
    )
    return compiler.fingerprint(request)


__all__ = ["artifacts_by_switch", "translate_error"]
