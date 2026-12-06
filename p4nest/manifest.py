from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Mapping

from .errors import BuildError
from .plan import TopologyPlan

MANIFEST_SCHEMA_VERSION = 1


def _coerce_path(value: Any, program: str, field: str) -> Path:
    if not isinstance(value, (str, Path)) or not str(value):
        raise BuildError(
            f"program {program}: field {field!r} must be a non-empty path"
        )
    return value if isinstance(value, Path) else Path(value)


def _coerce_names(value: Any, program: str, field: str) -> tuple[str, ...]:
    if isinstance(value, str):
        raise BuildError(
            f"program {program}: field {field!r} must be a list of names"
        )
    try:
        names = tuple(value)
    except TypeError as exc:
        raise BuildError(
            f"program {program}: field {field!r} must be a list of names"
        ) from exc
    if not all(isinstance(name, str) and name for name in names):
        raise BuildError(
            f"program {program}: field {field!r} must be a list of non-empty names"
        )
    if len(set(names)) != len(names):
        raise BuildError(f"program {program}: duplicate {field} names")
    return names


@dataclass(frozen=True)
class ProgramRecord:
    name: str
    source: Path | None
    json_path: Path
    p4info_path: Path
    switches: tuple[str, ...]
    groups: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise BuildError("program record name must not be empty")
        if self.source is not None:
            object.__setattr__(
                self, "source", _coerce_path(self.source, self.name, "source")
            )
        object.__setattr__(
            self, "json_path", _coerce_path(self.json_path, self.name, "json_path")
        )
        object.__setattr__(
            self,
            "p4info_path",
            _coerce_path(self.p4info_path, self.name, "p4info_path"),
        )
        switches = _coerce_names(self.switches, self.name, "switches")
        groups = _coerce_names(self.groups, self.name, "groups")
        object.__setattr__(self, "switches", switches)
        object.__setattr__(self, "groups", groups)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": str(self.source) if self.source is not None else None,
            "json_path": str(self.json_path),
            "p4info_path": str(self.p4info_path),
            "switches": list(self.switches),
            "groups": list(self.groups),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ProgramRecord":
        if not isinstance(data, Mapping):
            raise BuildError("program record must be a JSON object")
        name = data.get("name")
        source = data.get("source")
        json_path = data.get("json_path")
        p4info_path = data.get("p4info_path")
        switches = data.get("switches")
        groups = data.get("groups", [])

        if not isinstance(name, str) or not name.strip():
            raise BuildError("program record field 'name' must be a non-empty string")
        if source is not None and (
            not isinstance(source, str) or not source
        ):
            raise BuildError(
                f"program {name}: field 'source' must be a non-empty string or null"
            )
        if not isinstance(json_path, str) or not json_path:
            raise BuildError(f"program {name}: field 'json_path' must be a string")
        if not isinstance(p4info_path, str) or not p4info_path:
            raise BuildError(f"program {name}: field 'p4info_path' must be a string")
        if not isinstance(switches, list) or not all(
            isinstance(item, str) and item for item in switches
        ):
            raise BuildError(
                f"program {name}: field 'switches' must be a list of names"
            )
        if not isinstance(groups, list) or not all(
            isinstance(item, str) and item for item in groups
        ):
            raise BuildError(
                f"program {name}: field 'groups' must be a list of names"
            )

        return cls(
            name=name,
            source=Path(source) if source is not None else None,
            json_path=Path(json_path),
            p4info_path=Path(p4info_path),
            switches=tuple(switches),
            groups=tuple(groups),
        )


@dataclass(frozen=True)
class ProgramManifest:
    topology: str | None
    programs: tuple[ProgramRecord, ...]
    schema_version: int = MANIFEST_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int:
            raise BuildError("manifest 'schema_version' must be an integer")
        if self.schema_version != MANIFEST_SCHEMA_VERSION:
            raise BuildError(
                f"unsupported manifest schema_version {self.schema_version}; "
                f"expected {MANIFEST_SCHEMA_VERSION}"
            )
        if self.topology is not None and not isinstance(self.topology, str):
            raise BuildError("manifest 'topology' must be a string or null")
        programs = tuple(self.programs)
        if not all(isinstance(item, ProgramRecord) for item in programs):
            raise BuildError("manifest 'programs' must contain ProgramRecord entries")
        names = [item.name for item in programs]
        if len(set(names)) != len(names):
            raise BuildError("manifest contains duplicate program names")
        owners: dict[str, str] = {}
        for item in programs:
            for switch in item.switches:
                previous = owners.get(switch)
                if previous is not None:
                    raise BuildError(
                        f"switch {switch} appears in both {previous} and {item.name}"
                    )
                owners[switch] = item.name
        object.__setattr__(self, "programs", programs)

    @classmethod
    def from_plan(cls, plan: TopologyPlan) -> "ProgramManifest":
        records: list[ProgramRecord] = []
        for program in plan.programs:
            switches = tuple(
                name
                for name, switch in plan.switches.items()
                if switch.program_plan == program
            )
            groups: list[str] = []
            for name in switches:
                group = plan.switches[name].group
                if group is not None and group not in groups:
                    groups.append(group)
            records.append(
                ProgramRecord(
                    name=program.name,
                    source=program.source,
                    json_path=program.json_path,
                    p4info_path=program.p4info_path,
                    switches=switches,
                    groups=tuple(groups),
                )
            )
        return cls(topology=plan.topology.name, programs=tuple(records))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ProgramManifest":
        if not isinstance(data, Mapping):
            raise BuildError("manifest must be a JSON object")
        if "schema_version" not in data:
            raise BuildError("manifest is missing 'schema_version'")
        schema_version = data.get("schema_version")
        if type(schema_version) is not int:
            raise BuildError("manifest 'schema_version' must be an integer")
        topology = data.get("topology")
        if topology is not None and not isinstance(topology, str):
            raise BuildError("manifest 'topology' must be a string or null")
        raw_programs = data.get("programs")
        if not isinstance(raw_programs, list):
            raise BuildError("manifest 'programs' must be a list")
        programs = tuple(
            ProgramRecord.from_dict(item) for item in raw_programs
        )
        return cls(
            topology=topology,
            programs=programs,
            schema_version=schema_version,
        )

    @classmethod
    def from_file(cls, path: Path) -> "ProgramManifest":
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise BuildError(f"cannot read manifest {path}: {exc}") from exc
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BuildError(f"invalid manifest JSON in {path}: {exc}") from exc
        return cls.from_dict(data)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "topology": self.topology,
            "programs": [program.to_dict() for program in self.programs],
        }

    def save(self, path: Path) -> None:
        path = Path(path)
        if path.exists() and path.is_dir():
            raise BuildError(f"manifest path is a directory: {path}")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise BuildError(
                f"cannot create manifest directory {path.parent}: {exc}"
            ) from exc

        text = json.dumps(
            self.to_dict(),
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
        if not text.endswith("\n"):
            text += "\n"

        try:
            fd, name = tempfile.mkstemp(
                prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
            )
        except OSError as exc:
            raise BuildError(f"cannot create temporary manifest for {path}: {exc}") from exc
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            try:
                os.chmod(temporary, 0o644)
            except OSError:
                pass
            os.replace(temporary, path)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise BuildError(f"cannot write manifest {path}: {exc}") from exc

    def switches_for(self, program_name: str) -> tuple[str, ...]:
        for program in self.programs:
            if program.name == program_name:
                return program.switches
        raise BuildError(f"unknown program in manifest: {program_name}")

    def program_for_switch(self, switch_name: str) -> ProgramRecord | None:
        for program in self.programs:
            if switch_name in program.switches:
                return program
        return None

    def __iter__(self) -> Iterator[ProgramRecord]:
        return iter(self.programs)

    def __len__(self) -> int:
        return len(self.programs)
