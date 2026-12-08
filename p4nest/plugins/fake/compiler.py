"""无外部依赖的假编译器：为假环境生成占位产物。

Responsibilities:
    - 实现 ``Compiler`` 端口，不调用 p4c。
    - 按计划给定的路径写出 JSON 与 P4Info 占位文件。
    - 为相同输入生成稳定 fingerprint，便于构建缓存测试。

Boundaries:
    - 不解析 P4，也不校验产物内容。
    - 不启动数据面，不连接交换机。

Thread safety:
    - 实例无共享可变状态；不同输出目录可并发编译。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path

from ...contracts.compiler import CompileRequest, CompileResult, PipelineArtifacts
from ...contracts.diagnostics import Diagnostic
from ...contracts.errors import CompileError

_VERSION = "fake-0"


class FakeCompiler:
    """把编译请求写成占位文件的假编译器。

    Invariants:
        - 成功编译后 ``json_path`` 与 ``p4info_path`` 都存在且非空。
        - 不读取真实 P4 语义，只把源码内容纳入 fingerprint。
    """

    def check(self) -> tuple[Diagnostic, ...]:
        """返回环境诊断；假编译器不需要外部命令。"""
        return ()

    def fingerprint(self, request: CompileRequest) -> str:
        """返回源码、选项与目标后端的稳定哈希。"""
        try:
            source = request.source.read_bytes()
        except OSError:
            source = b""
        payload = {
            "version": _VERSION,
            "source": source.hex(),
            "switch_type": request.switch_type,
            "options": _stable(request.options),
            "extra_args": list(request.extra_args),
        }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def compile(self, request: CompileRequest) -> CompileResult:
        """写出占位 JSON 与 P4Info，并返回命名产物。

        Raises:
            CompileError: 缺少输出路径，或文件写入失败。
        """
        json_path = _path_option(request.options, "json_path")
        p4info_path = _path_option(request.options, "p4info_path")
        body = json.dumps(
            {"fake": True, "program": request.program, "switch_type": request.switch_type},
            indent=2,
            ensure_ascii=False,
        ) + "\n"
        _write_atomic(json_path, body)
        _write_atomic(p4info_path, body)
        return CompileResult(
            artifacts=PipelineArtifacts(
                kind="fake",
                primary=json_path,
                p4info=p4info_path,
                auxiliary={},
                fingerprint=self.fingerprint(request),
            ),
            compiler_version=_VERSION,
        )


def _path_option(options: Mapping[str, object], name: str) -> Path:
    """读取必填路径选项，并翻译成 ``CompileError``。"""
    raw = options.get(name)
    if not isinstance(raw, str) or not raw:
        raise CompileError(f"fake compiler requires {name} option")
    return Path(raw)


def _stable(value: Mapping[str, object]) -> dict[str, str]:
    """把选项映射转成稳定字符串字典，避免不可哈希值。"""
    return {key: str(item) for key, item in value.items()}


def _write_atomic(path: Path, text: str) -> None:
    """用临时文件加 ``os.replace`` 原子写入文本。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
    except OSError as exc:
        raise CompileError(f"cannot create fake artifact {path}: {exc}") from exc
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise CompileError(f"cannot write fake artifact {path}: {exc}") from exc


__all__ = ["FakeCompiler"]
