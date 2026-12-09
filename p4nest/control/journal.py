"""运行时控制事务日志的模型与原子存储。

Responsibilities:
    - 记录一次设备写入的旧值、新值与推进步骤。
    - 原子读写 ``journal`` 目录下的 JSON 文件。

Boundaries:
    - 不决定恢复策略，也不访问设备。

Thread safety:
    - 单个日志对象由控制服务串行修改；文件写入用临时文件加 ``os.replace``。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..model.errors import ControlPlaneError

STATES = {
    "ACTIVE",
    "PARTIALLY_COMMITTED",
    "COMMITTED",
    "FAILED",
    "ABORTING",
    "ABORTED",
    "IN_DOUBT",
}

STEP_NAMES = (
    "journal_created",
    "device_write_started",
    "device_write_done",
    "flows_saved",
    "rollback_started",
    "rollback_done",
)


def _now() -> str:
    """返回带时区的 ISO 8601 时间。"""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TransactionJournal:
    """一次设备写入的事务日志。

    Attributes:
        request_id: 请求标识，也是文件名。
        switch: 目标交换机。
        operations: 日志中的 old/new 操作记录。
        tx_state: 事务状态，取值见 ``STATES``。
        steps: 已完成的生命周期步骤。
        error: 失败原因；成功时为 None。
        created_at: 创建时间。
        updated_at: 最后更新时间。
    """
    request_id: str
    switch: str
    operations: list[dict[str, Any]] = field(default_factory=list)
    tx_state: str = "ACTIVE"
    steps: dict[str, bool] = field(default_factory=dict)
    error: str | None = None
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def __post_init__(self) -> None:
        """校验必填字段并归一化步骤标记。

        Raises:
            ControlPlaneError: 请求标识、交换机、操作列表或状态非法。
        """
        if not self.request_id:
            raise ControlPlaneError("journal request_id must not be empty")
        if not self.switch:
            raise ControlPlaneError("journal switch must not be empty")
        if not isinstance(self.operations, list):
            raise ControlPlaneError("journal operations must be a list")
        self.tx_state = str(self.tx_state)
        if self.tx_state not in STATES:
            raise ControlPlaneError(f"invalid journal tx_state: {self.tx_state!r}")
        normalized = {name: bool(self.steps.get(name, False)) for name in STEP_NAMES}
        self.steps = normalized

    def step(self, name: str) -> bool:
        """返回指定步骤是否已完成。

        Raises:
            ControlPlaneError: 步骤名未知。
        """
        if name not in STEP_NAMES:
            raise ControlPlaneError(f"invalid journal step: {name!r}")
        return bool(self.steps.get(name))

    def set_step(self, name: str, value: bool = True) -> None:
        """设置步骤标记并刷新更新时间。

        Raises:
            ControlPlaneError: 步骤名未知。
        """
        if name not in STEP_NAMES:
            raise ControlPlaneError(f"invalid journal step: {name!r}")
        self.steps[name] = bool(value)
        self.updated_at = _now()

    def to_dict(self) -> dict[str, Any]:
        """把事务日志转成可 JSON 序列化的字典。"""
        return {
            "request_id": self.request_id,
            "switch": self.switch,
            "tx_state": self.tx_state,
            "steps": dict(self.steps),
            "operations": list(self.operations),
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> TransactionJournal:
        """从字典解析事务日志。

        Raises:
            ControlPlaneError: 记录不是对象或缺少必填字段。
        """
        if not isinstance(data, dict):
            raise ControlPlaneError("journal must be an object")
        try:
            journal = cls(
                request_id=data["request_id"],
                switch=data["switch"],
                operations=data.get("operations", []),
                tx_state=data.get("tx_state", "ACTIVE"),
                steps=data.get("steps", {}),
                error=data.get("error"),
                created_at=data.get("created_at") or _now(),
                updated_at=data.get("updated_at") or _now(),
            )
        except (KeyError, TypeError) as exc:
            raise ControlPlaneError(f"invalid journal: {exc}") from exc
        return journal


class JournalStore:
    """``journal`` 目录的原子读写。"""
    def __init__(self, log_dir: str | Path | None) -> None:
        """保存日志根目录并计算 journal 子目录。"""
        self.log_dir = Path(log_dir).expanduser().resolve() if log_dir is not None else None
        self.directory = (
            self.log_dir / "control" / "journal"
            if self.log_dir is not None
            else None
        )

    @property
    def enabled(self) -> bool:
        """返回是否配置了日志目录。"""
        return self.directory is not None

    def path_for(self, request_id: str) -> Path:
        """返回请求对应的日志文件路径。

        Raises:
            ControlPlaneError: 未配置目录或请求标识非法。
        """
        if self.directory is None:
            raise ControlPlaneError("journal directory is not configured")
        if not request_id or "/" in request_id or ".." in request_id:
            raise ControlPlaneError(f"invalid journal request_id: {request_id!r}")
        return self.directory / f"{request_id}.json"

    def create(self, journal: TransactionJournal) -> None:
        """创建日志并标记 ``journal_created``。"""
        if not self.enabled:
            return
        journal.set_step("journal_created", True)
        self.save(journal)

    def save(self, journal: TransactionJournal) -> None:
        """原子写入日志；未配置目录时忽略。"""
        if not self.enabled:
            return
        path = self.path_for(journal.request_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        journal.updated_at = _now()
        self._write_atomic(path, journal.to_dict())

    def load(self, request_id: str) -> TransactionJournal:
        """读取指定请求的日志。

        Raises:
            ControlPlaneError: 文件缺失、损坏或字段非法。
        """
        path = self.path_for(request_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ControlPlaneError(f"cannot read journal {path}: {exc}") from exc
        return TransactionJournal.from_dict(data)

    def list(self) -> list[TransactionJournal]:
        """列出目录中的全部日志；损坏文件标记为 IN_DOUBT。"""
        if not self.enabled or self.directory is None:
            return []
        result: list[TransactionJournal] = []
        for path in sorted(self.directory.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                result.append(TransactionJournal.from_dict(data))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ControlPlaneError):
                result.append(
                    TransactionJournal(
                        request_id=path.stem,
                        switch="<unknown>",
                        tx_state="IN_DOUBT",
                        error=f"cannot parse journal {path}",
                    )
                )
        return result

    def delete(self, request_id: str) -> None:
        """删除指定日志；文件不存在时忽略。"""
        if not self.enabled:
            return
        self.path_for(request_id).unlink(missing_ok=True)

    def scan_incomplete(self) -> list[TransactionJournal]:
        """返回未进入 COMMITTED/ABORTED 的日志。"""
        return [
            journal
            for journal in self.list()
            if journal.tx_state not in ("COMMITTED", "ABORTED")
        ]

    def has_in_doubt(self) -> bool:
        """返回是否存在 IN_DOUBT 日志。"""
        return any(journal.tx_state == "IN_DOUBT" for journal in self.list())

    @staticmethod
    def _write_atomic(path: Path, data: dict[str, Any]) -> None:
        """用临时文件加 ``os.replace`` 原子写入 JSON。

        Raises:
            ControlPlaneError: 临时文件或目标文件写入失败。
        """
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        try:
            fd, name = tempfile.mkstemp(
                prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
            )
        except OSError as exc:
            raise ControlPlaneError(f"cannot create journal temp file: {exc}") from exc
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            try:
                directory_fd = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise ControlPlaneError(f"cannot write journal {path}: {exc}") from exc
