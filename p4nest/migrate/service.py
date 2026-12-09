"""``migrate_runtime`` 编排：读取拓扑与 runtime，写出 flows。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..flows.config import FlowConfig
from ..model.errors import FlowError
from ..model.paths import PathResolver
from .converter import convert_entry
from .files import load_json, resolve_output
from .report import MigrationReport


def migrate_runtime(
    topology_path: str | Path,
    *,
    workdir: str | Path | None = None,
    output: str | Path | None = None,
    force: bool = False,
) -> MigrationReport:
    """把拓扑引用的旧 ``runtime.json`` 转换成 ``flows.json``。

    只处理存在 ``runtime_json`` 的交换机；``target``、``p4info``、
    ``bmv2_json`` 仅记录到报告，多播组与 clone session 只产生警告。

    Args:
        topology_path: ``topology.json`` 路径。
        workdir: 相对路径的基准目录；``None`` 表示拓扑所在目录。
        output: 输出路径；``None`` 表示 ``<workdir>/flows.json``。
        force: 为 ``True`` 时允许覆盖已有输出。

    Returns:
        包含输出路径、表项计数、引用与警告的迁移报告。

    Raises:
        FlowError: 拓扑或 runtime 结构非法、表项字段缺失，或拒绝覆盖输出。

    Side effects:
        写入 ``flows.json``；目标目录不存在时会创建。
    """
    topology_path = Path(topology_path).expanduser().resolve()
    raw = load_json(topology_path, "topology")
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
    output_path = resolve_output(base, output, force=force)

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
        runtime = load_json(runtime_path, f"runtime file for {switch}")
        if not isinstance(runtime, dict):
            raise FlowError(f"runtime file for {switch} must contain an object")
        table_entries = runtime.get("table_entries", [])
        if not isinstance(table_entries, list):
            raise FlowError(f"switch {switch}: table_entries must be a list")
        converted = [
            convert_entry(entry, switch, index)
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
