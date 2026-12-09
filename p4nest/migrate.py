from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .flows.config import FlowConfig
from .model.errors import FlowError
from .model.paths import PathResolver


@dataclass(frozen=True)
class MigrationReport:
    output: Path
    entries: int
    switches: tuple[str, ...]
    references: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def summary(self) -> str:
        lines = [
            f"flows: {self.output}",
            f"switches: {len(self.switches)} entries: {self.entries}",
        ]
        lines.extend(f"reference: {line}" for line in self.references)
        lines.extend(f"warning: {line}" for line in self.warnings)
        return "\n".join(lines)


def _load_json(path: Path, label: str) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise FlowError(f"cannot read {label} {path}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise FlowError(f"invalid {label} JSON in {path}: {exc}") from exc


def _convert_entry(raw: Any, switch: str, index: int) -> dict[str, Any]:
    context = f"switch {switch} runtime entry {index}"
    if not isinstance(raw, dict):
        raise FlowError(f"{context} must be an object")

    table = raw.get("table", raw.get("table_name"))
    if not isinstance(table, str) or not table:
        raise FlowError(f"{context}: missing table name")
    action = raw.get("action", raw.get("action_name"))
    if not isinstance(action, str) or not action:
        raise FlowError(f"{context}: missing action name")
    match = raw.get("match", {})
    if match is None:
        match = {}
    if not isinstance(match, dict):
        raise FlowError(f"{context}: match must be an object")
    params = raw.get("params", raw.get("action_params", {}))
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise FlowError(f"{context}: params must be an object")

    entry: dict[str, Any] = {"table": table}
    if match:
        entry["match"] = match
    entry["action"] = action
    entry["params"] = params

    default_action = raw.get("default_action", raw.get("is_default_action", False))
    if default_action:
        entry["default_action"] = True
    priority = raw.get("priority")
    if priority is not None:
        entry["priority"] = priority
    return entry


def migrate_runtime(
    topology_path: str | Path,
    *,
    workdir: str | Path | None = None,
    output: str | Path | None = None,
    force: bool = False,
) -> MigrationReport:
    topology_path = Path(topology_path).expanduser().resolve()
    raw = _load_json(topology_path, "topology")
    if not isinstance(raw, dict):
        raise FlowError("topology must contain a JSON object")
    switches = raw.get("switches")
    if not isinstance(switches, dict):
        raise FlowError("topology 'switches' must be an object")

    base = (
        Path(workdir).expanduser().resolve()
        if workdir is not None
        else topology_path.parent
    )
    resolver = PathResolver(base, topology_path.parent)
    if output is None:
        output_path = base / "flows.json"
    else:
        candidate = Path(output).expanduser()
        output_path = candidate if candidate.is_absolute() else base / candidate
    output_path = output_path.resolve()
    if output_path.exists() and not force:
        raise FlowError(f"output already exists: {output_path}")
    if output_path.exists() and output_path.is_dir():
        raise FlowError(f"output path is a directory: {output_path}")

    groups: dict[str, list[dict[str, Any]]] = {}
    references: list[str] = []
    warnings: list[str] = []
    selected: list[str] = []

    for switch, raw_switch in switches.items():
        if not isinstance(switch, str) or not switch:
            raise FlowError("switch names must be non-empty strings")
        if not isinstance(raw_switch, dict):
            raise FlowError(f"switch {switch}: definition must be an object")
        runtime_value = raw_switch.get("runtime_json")
        if runtime_value is None:
            continue
        runtime_path = resolver.resolve(runtime_value, must_exist=True)
        runtime = _load_json(runtime_path, f"runtime file for {switch}")
        if not isinstance(runtime, dict):
            raise FlowError(f"runtime file for {switch} must contain an object")
        table_entries = runtime.get("table_entries", [])
        if not isinstance(table_entries, list):
            raise FlowError(f"switch {switch}: table_entries must be a list")
        converted = [
            _convert_entry(entry, switch, index)
            for index, entry in enumerate(table_entries)
        ]
        if converted:
            groups[switch] = converted
            selected.append(switch)

        parts: list[str] = []
        for key in ("target", "p4info", "bmv2_json"):
            value = runtime.get(key)
            if value is not None:
                parts.append(f"{key}={value}")
        if parts:
            references.append(f"{switch}: " + " ".join(parts))

        for key in ("multicast_group_entries", "clone_session_entries"):
            value = runtime.get(key)
            if value:
                warnings.append(f"{switch}: {key} is not migrated")

    config = FlowConfig.from_dict(groups)
    config.save(output_path)
    return MigrationReport(
        output=output_path,
        entries=sum(len(entries) for entries in config.entries.values()),
        switches=tuple(selected),
        references=tuple(references),
        warnings=tuple(warnings),
    )
