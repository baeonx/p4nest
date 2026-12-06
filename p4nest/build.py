from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .errors import BuildError
from .plan import ProgramPlan, TopologyPlan


def _artifact_ok(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def _temp_path(target: Path, suffix: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=suffix, dir=str(target.parent)
    )
    os.close(fd)
    return Path(name)


def _backup_path(target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=f".{target.name}.bak.", suffix=".tmp", dir=str(target.parent)
    )
    os.close(fd)
    path = Path(name)
    path.unlink()
    return path


class P4Compiler:
    def __init__(
        self,
        executable: str = "p4c-bm2-ss",
        *,
        extra_args: Sequence[str] = (),
        timeout: float = 120.0,
    ) -> None:
        self.executable = executable
        self.extra_args = tuple(extra_args)
        self.timeout = timeout

    def compile(
        self,
        source: Path,
        json_out: Path,
        p4info_out: Path,
    ) -> None:
        source = Path(source)
        json_out = Path(json_out)
        p4info_out = Path(p4info_out)

        if json_out == p4info_out:
            raise BuildError("p4 and p4info outputs must use different paths")
        for target in (json_out, p4info_out):
            if target.exists() and target.is_dir():
                raise BuildError(f"output path is a directory: {target}")
        if not source.is_file():
            raise BuildError(f"P4 source does not exist: {source}")

        tmp_json: Path | None = None
        tmp_p4info: Path | None = None
        try:
            tmp_json = _temp_path(json_out, ".json")
            tmp_p4info = _temp_path(p4info_out, ".txtpb")
        except OSError as exc:
            if tmp_json is not None:
                tmp_json.unlink(missing_ok=True)
            raise BuildError(
                f"cannot create temporary build files for {json_out} / {p4info_out}: {exc}"
            ) from exc
        command = [
            self.executable,
            "--p4v",
            "16",
            "-o",
            str(tmp_json),
            "--p4runtime-files",
            str(tmp_p4info),
            *self.extra_args,
            str(source),
        ]

        try:
            try:
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout,
                )
            except FileNotFoundError as exc:
                raise BuildError(
                    f"P4 compiler not found: {self.executable}"
                ) from exc
            except subprocess.TimeoutExpired as exc:
                raise BuildError(
                    f"p4c timed out after {self.timeout}s for {source}"
                ) from exc

            if result.returncode != 0:
                details = "\n".join(
                    part
                    for part in (
                        result.stdout.strip(),
                        result.stderr.strip(),
                    )
                    if part
                )
                raise BuildError(
                    f"p4c failed for {source} -> {json_out} / {p4info_out}\n"
                    f"exit code: {result.returncode}\n{details}"
                )

            if not _artifact_ok(tmp_json):
                raise BuildError(f"p4c did not produce a non-empty JSON: {tmp_json}")
            if not _artifact_ok(tmp_p4info):
                raise BuildError(
                    f"p4c did not produce a non-empty P4Info: {tmp_p4info}"
                )

            self._replace_pair(tmp_json, tmp_p4info, json_out, p4info_out)
        finally:
            tmp_json.unlink(missing_ok=True)
            tmp_p4info.unlink(missing_ok=True)

    def _replace_pair(
        self,
        tmp_json: Path,
        tmp_p4info: Path,
        json_out: Path,
        p4info_out: Path,
    ) -> None:
        backups: dict[Path, Path] = {}
        written: list[Path] = []
        try:
            for target in (json_out, p4info_out):
                if target.exists():
                    backup = _backup_path(target)
                    os.replace(target, backup)
                    backups[target] = backup
            os.replace(tmp_json, json_out)
            written.append(json_out)
            os.replace(tmp_p4info, p4info_out)
            written.append(p4info_out)
        except OSError as exc:
            for target in written:
                target.unlink(missing_ok=True)
            for target, backup in backups.items():
                if backup.exists():
                    os.replace(backup, target)
            raise BuildError(
                f"failed to replace artifacts {json_out} / {p4info_out}: {exc}"
            ) from exc
        else:
            for target in (json_out, p4info_out):
                try:
                    os.chmod(target, 0o644)
                except OSError:
                    pass
            for backup in backups.values():
                backup.unlink(missing_ok=True)


@dataclass(frozen=True)
class BuildResult:
    program: ProgramPlan
    switches: tuple[str, ...]
    groups: tuple[str, ...]
    compiled: bool
    reason: str


@dataclass(frozen=True)
class BuildReport:
    results: tuple[BuildResult, ...]

    @property
    def compiled_count(self) -> int:
        return sum(1 for result in self.results if result.compiled)

    def summary(self) -> str:
        lines = []
        for result in self.results:
            groups = ", ".join(result.groups) or "-"
            switches = ", ".join(result.switches)
            lines.append(
                f"{result.program.name}: {result.reason} "
                f"compiled={result.compiled} groups=[{groups}] switches=[{switches}]"
            )
        lines.append(
            f"compiled {self.compiled_count} / {len(self.results)} programs"
        )
        return "\n".join(lines)


class BuildManager:
    def __init__(
        self,
        compiler: P4Compiler | None = None,
        *,
        mode: str = "auto",
        force: bool = False,
    ) -> None:
        if mode not in ("auto", "always", "never"):
            raise BuildError(
                f"invalid build mode {mode!r}; expected auto, always, or never"
            )
        self.compiler = compiler or P4Compiler()
        self.mode = mode
        self.force = force

    def build(self, plan: TopologyPlan) -> BuildReport:
        results: list[BuildResult] = []
        for program in plan.programs:
            switches = tuple(
                name
                for name, switch in plan.switches.items()
                if switch.program_plan == program
            )
            if not switches:
                continue
            groups: list[str] = []
            for name in switches:
                group = plan.switches[name].group
                if group is not None and group not in groups:
                    groups.append(group)

            compiled: bool
            reason: str
            missing = self._outputs_missing(program)

            if self.mode == "never":
                if missing:
                    raise BuildError(
                        f"program {program.name}: output missing and build mode is never"
                    )
                compiled, reason = False, "disabled"
            elif program.source is None:
                if missing:
                    raise BuildError(
                        f"program {program.name}: prebuilt output is missing"
                    )
                if self.mode == "always" or self.force:
                    raise BuildError(
                        f"program {program.name}: cannot compile without a source"
                    )
                compiled, reason = False, "prebuilt"
            elif not program.source.is_file():
                raise BuildError(
                    f"program {program.name}: source does not exist: {program.source}"
                )
            elif self.mode == "always" or self.force:
                self.compiler.compile(
                    program.source, program.json_path, program.p4info_path
                )
                compiled, reason = True, "forced"
            elif missing:
                self.compiler.compile(
                    program.source, program.json_path, program.p4info_path
                )
                compiled, reason = True, "missing"
            elif self._is_stale(program):
                self.compiler.compile(
                    program.source, program.json_path, program.p4info_path
                )
                compiled, reason = True, "outdated"
            else:
                compiled, reason = False, "up-to-date"

            results.append(
                BuildResult(
                    program=program,
                    switches=switches,
                    groups=tuple(groups),
                    compiled=compiled,
                    reason=reason,
                )
            )
        return BuildReport(tuple(results))

    @staticmethod
    def _outputs_missing(program: ProgramPlan) -> bool:
        return not (
            _artifact_ok(program.json_path) and _artifact_ok(program.p4info_path)
        )

    @staticmethod
    def _is_stale(program: ProgramPlan) -> bool:
        if program.source is None:
            return False
        source_files = list(program.source.parent.glob("*.p4"))
        if not source_files:
            source_files = [program.source]
        newest_source = max(path.stat().st_mtime for path in source_files)
        oldest_output = min(
            program.json_path.stat().st_mtime,
            program.p4info_path.stat().st_mtime,
        )
        return newest_source > oldest_output
