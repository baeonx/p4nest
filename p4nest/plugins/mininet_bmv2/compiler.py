"""BMv2 编译器：``mininet-bmv2`` 插件的 ``Compiler`` 实现。

Responsibilities:
    - 把 ``CompileRequest`` 翻译成 ``p4c-bm2-ss`` 命令行。
    - 先写临时文件，再成对原子替换 JSON 与 P4Info，失败不留半成品。

Boundaries:
    - 只依赖 ``contracts``；不 import ``p4nest.build`` 或其他核心服务。
    - 不启动数据面、不连接交换机。

Thread safety:
    - 使用不同输出目录时可并发；相同输出路径由调用方串行化。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ...contracts.compiler import CompileRequest, CompileResult, PipelineArtifacts
from ...contracts.diagnostics import Diagnostic
from ...contracts.errors import CompileError


@dataclass(frozen=True)
class _OutputPair:
    """成对的 BMv2 JSON 与 P4Info 路径。

    Attributes:
        json: JSON 产物路径。
        p4info: P4Info 产物路径。
    """

    json: Path
    p4info: Path


def _artifact_ok(path: Path) -> bool:
    """确认产物存在且非空。"""
    return path.is_file() and path.stat().st_size > 0


def _validate_inputs(source: Path, outputs: _OutputPair) -> None:
    """校验源文件与产物路径；报错顺序与历史行为一致。"""
    if outputs.json == outputs.p4info:
        raise CompileError("p4 and p4info outputs must use different paths")
    for target in (outputs.json, outputs.p4info):
        if target.exists() and target.is_dir():
            raise CompileError(f"output path is a directory: {target}")
    if not source.is_file():
        raise CompileError(f"P4 source does not exist: {source}")


def _temp_path(target: Path, suffix: str) -> Path:
    """在目标目录创建临时文件，保证与目标同文件系统。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=suffix, dir=str(target.parent)
    )
    os.close(fd)
    return Path(name)


def _create_temp_outputs(outputs: _OutputPair) -> _OutputPair:
    """创建两个临时产物；第二个失败时清理第一个。"""
    tmp_json: Path | None = None
    try:
        tmp_json = _temp_path(outputs.json, ".json")
        tmp_p4info = _temp_path(outputs.p4info, ".txtpb")
    except OSError as exc:
        if tmp_json is not None:
            tmp_json.unlink(missing_ok=True)
        raise CompileError(
            f"cannot create temporary build files for "
            f"{outputs.json} / {outputs.p4info}: {exc}"
        ) from exc
    return _OutputPair(tmp_json, tmp_p4info)


def _backup_path(target: Path) -> Path:
    """在目标目录预留一个备份路径。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=f".{target.name}.bak.", suffix=".tmp", dir=str(target.parent)
    )
    os.close(fd)
    path = Path(name)
    path.unlink()
    return path


def _run_compiler(
    command: Sequence[str],
    *,
    executable: str,
    timeout: float,
    source: Path,
) -> subprocess.CompletedProcess[str]:
    """执行编译器命令，并把进程级失败翻译成 ``CompileError``。"""
    try:
        return subprocess.run(
            command,
            capture_output=True,
            check=False,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise CompileError(f"P4 compiler not found: {executable}") from exc
    except subprocess.TimeoutExpired as exc:
        raise CompileError(f"p4c timed out after {timeout}s for {source}") from exc


class P4Compiler:
    """调用 ``p4c-bm2-ss`` 产出 BMv2 JSON 与 P4Info。

    Args:
        executable: 编译器可执行文件或绝对路径。
        extra_args: 追加到命令行、位于源文件之前的参数。
        timeout: 单次编译的超时秒数。

    Invariants:
        - 成功后两个产物都非空且已完成替换。
        - 失败时不留下临时文件，也不破坏已有产物。
    """

    def __init__(
        self,
        executable: str = "p4c-bm2-ss",
        *,
        extra_args: Sequence[str] = (),
        timeout: float = 120.0,
    ) -> None:
        """保存可执行文件、附加参数与超时。"""
        self.executable = executable
        self.extra_args = tuple(extra_args)
        self.timeout = timeout

    def check(self) -> Sequence[Diagnostic]:
        """返回环境诊断；当前不预检，交给编译失败报告。"""
        return ()

    def fingerprint(self, request: CompileRequest) -> str:
        """返回源码内容、选项与编译器配置的稳定哈希。

        Args:
            request: 编译输入。

        Returns:
            SHA-256 十六进制摘要。

        Raises:
            CompileError: 源文件不存在或不可读。
        """
        try:
            content = request.source.read_bytes()
        except OSError as exc:
            raise CompileError(
                f"P4 source does not exist: {request.source}"
            ) from exc
        digest = hashlib.sha256()
        digest.update(self.executable.encode("utf-8"))
        digest.update(b"\0")
        digest.update(request.switch_type.encode("utf-8"))
        digest.update(b"\0")
        for arg in self.extra_args:
            digest.update(arg.encode("utf-8"))
            digest.update(b"\0")
        digest.update(
            json.dumps(dict(request.options), sort_keys=True, default=str).encode("utf-8")
        )
        digest.update(b"\0")
        digest.update(content)
        return digest.hexdigest()

    def compile(self, request: CompileRequest) -> CompileResult:
        """编译请求并返回命名产物。

        Args:
            request: 编译输入；``options`` 中的 ``json_path`` 与
                ``p4info_path`` 可显式指定产物位置，缺省按源文件名推导。

        Returns:
            产物路径与耗时。

        Raises:
            CompileError: 编译器缺失、超时、非零退出或产物为空。
        """
        source = Path(request.source)
        outputs = _targets(request)
        _validate_inputs(source, outputs)

        started = time.monotonic()
        temporary = _create_temp_outputs(outputs)
        command = self._command(source, temporary)

        try:
            result = _run_compiler(
                command,
                executable=self.executable,
                timeout=self.timeout,
                source=source,
            )

            if result.returncode != 0:
                details = "\n".join(
                    part
                    for part in (
                        result.stdout.strip(),
                        result.stderr.strip(),
                    )
                    if part
                )
                raise CompileError(
                    f"p4c failed for {source} -> {outputs.json} / {outputs.p4info}\n"
                    f"exit code: {result.returncode}\n{details}"
                )

            if not _artifact_ok(temporary.json):
                raise CompileError(
                    f"p4c did not produce a non-empty JSON: {temporary.json}"
                )
            if not _artifact_ok(temporary.p4info):
                raise CompileError(
                    f"p4c did not produce a non-empty P4Info: {temporary.p4info}"
                )

            self._replace_pair(temporary, outputs)
        finally:
            temporary.json.unlink(missing_ok=True)
            temporary.p4info.unlink(missing_ok=True)

        return CompileResult(
            artifacts=PipelineArtifacts(
                kind=request.switch_type,
                primary=outputs.json,
                p4info=outputs.p4info,
                auxiliary={},
                fingerprint=self.fingerprint(request),
            ),
            compiler_version=None,
            diagnostics=(),
            duration_s=time.monotonic() - started,
        )

    def _command(self, source: Path, temporary: _OutputPair) -> list[str]:
        """拼出 ``p4c`` 命令行；参数顺序由 p4c 的 CLI 决定。"""
        return [
            self.executable,
            "--p4v",
            "16",
            "-o",
            str(temporary.json),
            "--p4runtime-files",
            str(temporary.p4info),
            *self.extra_args,
            str(source),
        ]

    def _replace_pair(
        self,
        temporary: _OutputPair,
        outputs: _OutputPair,
    ) -> None:
        """成对替换产物；失败时回滚到原文件。"""
        backups: dict[Path, Path] = {}
        written: list[Path] = []
        try:
            for target in (outputs.json, outputs.p4info):
                if target.exists():
                    backup = _backup_path(target)
                    os.replace(target, backup)
                    backups[target] = backup
            os.replace(temporary.json, outputs.json)
            written.append(outputs.json)
            os.replace(temporary.p4info, outputs.p4info)
            written.append(outputs.p4info)
        except OSError as exc:
            for target in written:
                target.unlink(missing_ok=True)
            for target, backup in backups.items():
                if backup.exists():
                    os.replace(backup, target)
            raise CompileError(
                f"failed to replace artifacts {outputs.json} / {outputs.p4info}: {exc}"
            ) from exc
        else:
            for target in (outputs.json, outputs.p4info):
                try:
                    os.chmod(target, 0o644)
                except OSError:
                    pass
            for backup in backups.values():
                backup.unlink(missing_ok=True)


def _targets(request: CompileRequest) -> _OutputPair:
    """解析请求的产物路径；显式选项优先，否则按源文件名推导。"""
    raw_json = request.options.get("json_path")
    raw_p4info = request.options.get("p4info_path")
    if raw_json is None and raw_p4info is None:
        stem = Path(request.source).stem
        return _OutputPair(
            request.output_dir / f"{stem}.json",
            request.output_dir / f"{stem}.p4.p4info.txtpb",
        )
    if raw_json is None or raw_p4info is None:
        raise CompileError("json_path and p4info_path must be provided together")
    return _OutputPair(Path(str(raw_json)), Path(str(raw_p4info)))


__all__ = ["P4Compiler"]
