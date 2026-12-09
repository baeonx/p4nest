"""``run.json`` 的领域模型与原子读写。

Responsibilities:
    - 用 :class:`RunRecord` 描述一次实验的可观察状态。
    - 原子写、容错读 ``run.json``，让 CLI、探针与外部脚本找到端点。

Boundaries:
    - 纯标准库；不导入插件、内核、Mininet、gRPC。
    - 不决定何时写；由内核在状态转换时调用。

Thread safety:
    - ``RunRecord`` 不可变；嵌套映射按浅冻结处理。
    - ``RunStore.save`` 用临时文件 + ``os.replace``，并发读只会看到旧或新版本。
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

from ..model.errors import P4NestError

SCHEMA_VERSION = 2

RUN_STATUSES = frozenset(
    {"planned", "built", "starting", "started", "stopped", "error"}
)


class RunRecordError(P4NestError):
    """``run.json`` 缺失、损坏或字段非法。"""


def _require_text(value: object, field_name: str) -> str:
    """确认 ``value`` 是非空文本。"""
    if not isinstance(value, str) or not value.strip():
        raise RunRecordError(f"{field_name} must be a non-empty string")
    return value


def _freeze_mapping(
    value: object, field_name: str
) -> Mapping[str, Mapping[str, Any]]:
    """把 ``name -> record`` 映射浅冻结为只读结构。"""
    if not isinstance(value, Mapping):
        raise RunRecordError(f"{field_name} must be a mapping")
    result: dict[str, Mapping[str, Any]] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, Mapping):
            raise RunRecordError(f"{field_name} must map strings to objects")
        result[key] = dict(item)
    return MappingProxyType(result)


@dataclass(frozen=True)
class RunRecord:
    """一次实验的 ``run.json`` 内容。

    Attributes:
        topology: 拓扑文件绝对路径。
        status: ``planned``、``built``、``starting``、``started``、``stopped``
            或 ``error``。
        run_id: 本次运行标识，通常取日志目录名。
        topology_name: 拓扑逻辑名。
        plugin: 提供环境的插件名。
        contract_version: 插件构建时面向的契约版本。
        started_at: 首次写入时间；ISO 8601 文本。
        finished_at: 进入 ``stopped``/``error`` 的时间。
        workdir: 工作区根目录。
        build_dir: 构建产物目录。
        log_dir: 本次运行日志目录。
        pcap_dir: 抓包目录。
        flows_path: 初始 ``flows.json`` 路径。
        control_socket: 运行时控制 socket 路径。
        error: 失败摘要；成功时为 None。
        switches: 交换机名到运行时字段的映射，字段由插件回填。
        hosts: 主机名到运行时字段的映射。

    Invariants:
        - ``status`` 必须是 :data:`RUN_STATUSES` 之一。
        - ``schema_version`` 为正整数；新记录使用 :data:`SCHEMA_VERSION`。
        - ``switches``/``hosts`` 顶层不可变，内部字典由调用方按约定只读。
    """

    topology: str
    status: str
    run_id: str
    topology_name: str = ""
    plugin: str = ""
    contract_version: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    workdir: str | None = None
    build_dir: str | None = None
    log_dir: str | None = None
    pcap_dir: str | None = None
    flows_path: str | None = None
    control_socket: str | None = None
    error: str | None = None
    switches: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    hosts: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        """校验状态与必填文本，并冻结映射。"""
        _require_text(self.topology, "topology")
        _require_text(self.run_id, "run_id")
        if self.status not in RUN_STATUSES:
            raise RunRecordError(f"invalid run status: {self.status!r}")
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version < 1
        ):
            raise RunRecordError("schema_version must be a positive integer")
        object.__setattr__(self, "switches", _freeze_mapping(self.switches, "switches"))
        object.__setattr__(self, "hosts", _freeze_mapping(self.hosts, "hosts"))

    def to_dict(self) -> dict[str, Any]:
        """返回可直接写入 JSON 的字典。"""
        return {
            "schema_version": self.schema_version,
            "plugin": self.plugin,
            "contract_version": self.contract_version,
            "topology": self.topology,
            "topology_name": self.topology_name,
            "run_id": self.run_id,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "workdir": self.workdir,
            "build_dir": self.build_dir,
            "log_dir": self.log_dir,
            "pcap_dir": self.pcap_dir,
            "flows_path": self.flows_path,
            "control_socket": self.control_socket,
            "error": self.error,
            "switches": {name: dict(value) for name, value in self.switches.items()},
            "hosts": {name: dict(value) for name, value in self.hosts.items()},
        }

    @classmethod
    def from_dict(cls, data: Any) -> RunRecord:
        """从已解析的 JSON 对象构造记录。

        Args:
            data: 必须是把字符串映射到值的对象。

        Returns:
            已校验的记录；未知字段被忽略，兼容旧 schema。

        Raises:
            RunRecordError: 文档不是对象，或必填字段缺失/非法。
        """
        if not isinstance(data, Mapping):
            raise RunRecordError("run.json must contain an object")
        topology = data.get("topology")
        status = data.get("status")
        run_id = data.get("run_id", "")
        return cls(
            topology=topology,
            status=status,
            run_id=run_id,
            topology_name=str(data.get("topology_name") or ""),
            plugin=str(data.get("plugin") or ""),
            contract_version=str(data.get("contract_version") or ""),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
            workdir=data.get("workdir"),
            build_dir=data.get("build_dir"),
            log_dir=data.get("log_dir"),
            pcap_dir=data.get("pcap_dir"),
            flows_path=data.get("flows_path"),
            control_socket=data.get("control_socket"),
            error=data.get("error"),
            switches=data.get("switches") or {},
            hosts=data.get("hosts") or {},
            schema_version=data.get("schema_version", SCHEMA_VERSION),
        )


class RunStore:
    """读写某个运行目录下的 ``run.json``。

    Args:
        log_dir: 运行日志目录；``run.json`` 直接放在其下。
    """

    def __init__(self, log_dir: str | Path) -> None:
        """绑定运行目录。"""
        self.log_dir = Path(log_dir).expanduser().resolve()

    @property
    def path(self) -> Path:
        """返回 ``run.json`` 的绝对路径。"""
        return self.log_dir / "run.json"

    def load(self) -> RunRecord:
        """读取并解析 ``run.json``。

        Raises:
            RunRecordError: 文件缺失、不可读、JSON 非法或字段非法。
        """
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise RunRecordError(f"cannot read run.json {self.path}: {exc}") from exc
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise RunRecordError(f"invalid run.json {self.path}: {exc}") from exc
        return RunRecord.from_dict(data)

    def try_load(self) -> RunRecord | None:
        """读取记录；文件不存在时返回 None。"""
        if not self.path.exists():
            return None
        return self.load()

    def save(self, record: RunRecord) -> None:
        """原子写入记录，先写临时文件再替换。

        Args:
            record: 要持久化的运行状态。

        Raises:
            RunRecordError: 目录不可写或写入失败。
        """
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RunRecordError(
                f"cannot create log directory {self.log_dir}: {exc}"
            ) from exc

        text = json.dumps(record.to_dict(), indent=2, ensure_ascii=False) + "\n"
        temporary: Path | None = None
        try:
            fd, name = tempfile.mkstemp(
                prefix=f".{self.path.name}.", suffix=".tmp", dir=str(self.log_dir)
            )
            temporary = Path(name)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(temporary, 0o644)
            except OSError:
                pass
            os.replace(temporary, self.path)
            temporary = None
        except OSError as exc:
            raise RunRecordError(f"cannot write run.json {self.path}: {exc}") from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
