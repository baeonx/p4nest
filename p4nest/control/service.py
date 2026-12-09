"""运行时控制服务：在单线程中串行执行交换机控制请求。

Responsibilities:
    - 校验并执行客户端提交的表项、action profile 与 packet-out 请求。
    - 在设备写入与 flows 落盘之间维护事务日志，失败时触发恢复。
    - 按 request_id 缓存结果，使客户端重试不会重复写设备。

Boundaries:
    - 不解析或构造报文，也不管理 Mininet 进程；这些属于流量核心与数据面插件。
    - 不决定实验生命周期；由内核调用 ``start``/``stop``。

Thread safety:
    - 所有设备写操作在单个 worker 线程中串行执行。
    - ``submit`` 可被多个调用线程并发使用，结果按 request_id 去重。
"""

from __future__ import annotations

import base64
import json
import queue
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..contracts.controlplane import ControlChannel
from ..model.errors import ControlPlaneError, FlowError
from ..flows.records import (
    entry_from_dict,
    entry_to_dict,
    group_from_dict,
    group_to_dict,
    member_from_dict,
    member_to_dict,
    update_from_dict,
    view_to_dict,
)
from ..flows.store import FlowStore
from ..model.table import (
    ActionProfileGroupSpec,
    ActionProfileGroupView,
    ActionProfileMemberSpec,
    ActionProfileMemberView,
    ActionProfileUpdate,
    TableEntrySpec,
    TableUpdate,
)
from .journal import JournalStore, TransactionJournal
from .protocol import ControlRequest, ControlResponse
from .recovery import RecoveryManager
from .switch import SwitchSession

_ENTRY_OPS = {"insert", "modify", "delete", "set_default", "apply"}
_MEMBER_OPS = {"member_insert", "member_modify", "member_delete"}
_GROUP_OPS = {"group_insert", "group_modify", "group_delete"}


def _key(entry: TableEntrySpec) -> tuple[str, str, int | None, bool]:
    """返回表项的规范化比较键，用于匹配读写视图中的同一条表项。"""
    return (
        entry.table,
        json.dumps(dict(entry.match), sort_keys=True, default=str),
        entry.priority,
        entry.default_action,
    )


def _member_view_dict(view: ActionProfileMemberView) -> dict[str, Any]:
    """把 member 视图转成可 JSON 序列化的字典。"""
    return {
        "type": "member",
        "action_profile": view.action_profile,
        "member_id": view.member_id,
        "action": view.action,
        "params": dict(view.params),
    }


def _group_view_dict(view: ActionProfileGroupView) -> dict[str, Any]:
    """把 group 视图转成可 JSON 序列化的字典。"""
    record: dict[str, Any] = {
        "type": "group",
        "action_profile": view.action_profile,
        "group_id": view.group_id,
        "members": [member.member_id for member in view.members],
    }
    weights = [member.weight for member in view.members]
    if any(weight != 1 for weight in weights):
        record["weights"] = weights
    if view.max_size is not None:
        record["max_size"] = view.max_size
    return record


class _WorkItem:
    """一次排队中的控制请求及其完成信号。"""

    def __init__(self, request: ControlRequest) -> None:
        """保存请求，并创建等待响应的同步事件。

        Args:
            request: 待执行的请求。
        """
        self.request = request
        self.event = threading.Event()
        self.response: ControlResponse | None = None


class ControlService:
    """串行执行控制请求，并维护设备与 flows 的事务一致性。

    Responsibilities:
        - 把 ``ControlRequest`` 分发到读、写、journal 与 recovery 操作。
        - 写路径按“设备写入 -> flows 落盘 -> 日志提交”推进；任一步失败进入恢复。
        - 缓存请求结果，使超时重试不会重复写设备。

    Invariants:
        - 同一时刻只有一个 worker 线程执行设备写操作。
        - 设备写入成功但 flows 落盘失败时，抛 ``ControlPlaneError``，并保留
          in-doubt 事务日志。
        - ``recovery_required`` 为 True 时拒绝新的写请求。
        - ``start`` 在线程已存活时不重复启动；``stop`` 幂等。

    Lifecycle:
        ``start()`` -> ``submit()``/``execute()`` -> ``stop()``。

    Thread safety:
        worker 线程串行执行；``submit`` 可从多个线程并发调用。
        直接调用 ``execute`` 的代码必须自行保证不与 worker 并发。
    """

    def __init__(
        self,
        controllers: Mapping[str, ControlChannel],
        *,
        flows_path: str | Path | None,
        log_dir: str | Path | None,
    ) -> None:
        """创建服务，但不启动 worker 线程。

        Args:
            controllers: 交换机名到控制通道的映射；参数名为兼容旧 API 保留。
            flows_path: ``flows.json`` 路径；None 时写操作会被拒绝。
            log_dir: flows 与事务日志目录；None 时使用实现默认值。

        Side effects:
            读取现有 flows 与日志以判断是否需要恢复；不连接交换机。
        """
        self._channels = dict(controllers)
        self._sessions: dict[str, SwitchSession] = {}
        self._store = FlowStore(flows_path, log_dir=log_dir)
        self._journal_store = JournalStore(log_dir)
        self._recovery = RecoveryManager(
            self._channels, self._store, self._journal_store
        )
        self._recovery_required = (
            self._store.recovery_required or self._journal_store.has_in_doubt()
        )
        self._queue: queue.Queue[_WorkItem | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._execution_lock = threading.RLock()
        self._results: OrderedDict[str, ControlResponse] = OrderedDict()
        self._results_limit = 1024
        self._closed = False

    @property
    def recovery_required(self) -> bool:
        """返回是否存在需要先恢复的未完成事务。"""
        return self._recovery_required

    def start(self) -> None:
        """启动 worker 线程，并在启动前尝试恢复未完成事务。

        线程已存活时直接返回。可能触发恢复流程并刷新
        ``recovery_required``。
        """
        if self._thread is not None and self._thread.is_alive():
            return
        self._recovery.recover_all()
        self._recovery_required = (
            self._store.recovery_required or self._journal_store.has_in_doubt()
        )
        self._closed = False
        self._thread = threading.Thread(
            target=self._worker, name="p4nest-control", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """停止 worker 线程并等待退出。

        幂等；最多等待 5 秒；未启动时直接返回。
        """
        if self._thread is None:
            return
        self._closed = True
        self._queue.put(None)
        self._thread.join(timeout=5.0)
        self._thread = None

    def _session(self, switch: str | None) -> SwitchSession:
        """返回交换机会话，首次使用时创建。

        Raises:
            ControlPlaneError: 交换机名为空、未知，或通道不可用。
        """
        if not isinstance(switch, str) or not switch:
            raise ControlPlaneError("switch is required")
        if switch not in self._channels:
            raise ControlPlaneError(f"unknown switch: {switch}")
        session = self._sessions.get(switch)
        if session is None:
            session = SwitchSession(switch, self._channels[switch])
            self._sessions[switch] = session
        return session

    def call(self, callback: Any, *, timeout: float = 30.0) -> Any:
        """在独占执行锁内运行 ``callback``。

        Args:
            callback: 无参可调用对象。
            timeout: 获取执行锁的最长秒数。

        Returns:
            ``callback`` 的返回值。

        Raises:
            ControlPlaneError: 超时仍未拿到执行锁。
        """
        if not self._execution_lock.acquire(timeout=timeout):
            raise ControlPlaneError("control service is busy")
        try:
            return callback()
        finally:
            self._execution_lock.release()

    def submit(self, request: ControlRequest, *, timeout: float = 30.0) -> ControlResponse:
        """提交请求并等待执行结果。

        同一 ``request_id`` 的已完成请求直接返回缓存，保证客户端重试不会
        重复写设备。

        Args:
            request: 待执行的请求。
            timeout: 等待结果的最长秒数。

        Returns:
            服务响应；业务失败通过 ``ok=False`` 表达。

        Raises:
            ControlPlaneError: 等待结果超时。
        """
        cached = self._results.get(request.request_id)
        if cached is not None:
            return cached
        item = _WorkItem(request)
        self._queue.put(item)
        if not item.event.wait(timeout):
            raise ControlPlaneError(
                f"control request timed out: {request.request_id}"
            )
        assert item.response is not None
        return item.response

    def _worker(self) -> None:
        """不断取出排队请求执行，直到收到 None 停止信号。"""
        while True:
            item = self._queue.get()
            if item is None:
                return
            try:
                cached = self._results.get(item.request.request_id)
                if cached is None:
                    with self._execution_lock:
                        cached = self._results.get(item.request.request_id)
                        if cached is None:
                            cached = self.execute(item.request)
                            self._cache(cached)
                item.response = cached
            except Exception as exc:
                item.response = ControlResponse(
                    request_id=item.request.request_id,
                    ok=False,
                    error=str(exc),
                )
            finally:
                item.event.set()

    def _cache(self, response: ControlResponse) -> None:
        """缓存响应，并按上限淘汰最旧条目。"""
        self._results[response.request_id] = response
        while len(self._results) > self._results_limit:
            self._results.popitem(last=False)

    def execute(self, request: ControlRequest) -> ControlResponse:
        """同步执行请求，并把异常转换为失败响应。

        Returns:
            始终返回 ``ControlResponse``；业务异常不会向外抛出。

        Note:
            调用方需保证不与 worker 线程并发执行。
        """
        try:
            result = self._execute(request)
            return ControlResponse(request_id=request.request_id, ok=True, result=result)
        except Exception as exc:
            return ControlResponse(
                request_id=request.request_id, ok=False, error=str(exc)
            )

    def _execute(self, request: ControlRequest) -> Any:
        """按 ``request.op`` 分发到读、写、journal 或 recovery 处理。

        Raises:
            ControlPlaneError: 操作名未知，或负载非法。
        """
        op = request.op
        if op == "ping":
            return {
                "status": "ok",
                "recovery_required": self._recovery_required,
            }
        if op == "journal_list":
            return [journal.to_dict() for journal in self._journal_store.list()]
        if op == "journal_show":
            request_id = request.payload.get("request_id")
            if not isinstance(request_id, str) or not request_id:
                raise ControlPlaneError("journal request_id is required")
            return self._journal_store.load(request_id).to_dict()
        if op == "recover":
            recovered = self._recovery.recover_all()
            self._recovery_required = (
                self._store.recovery_required
                or self._journal_store.has_in_doubt()
                or self._journal_store.scan_incomplete() != []
            )
            return [journal.to_dict() for journal in recovered]
        if op == "read":
            session = self._session(request.switch)
            table = request.payload.get("table")
            if table is not None and (not isinstance(table, str) or not table):
                raise ControlPlaneError("table must be a non-empty string")
            return [view_to_dict(view) for view in session.read(table)]
        if op == "member_read":
            session = self._session(request.switch)
            profile = request.payload.get("action_profile")
            if profile is not None and (not isinstance(profile, str) or not profile):
                raise ControlPlaneError("action_profile must be a non-empty string")
            return [
                _member_view_dict(view)
                for view in session.read_members(profile)
            ]
        if op == "group_read":
            session = self._session(request.switch)
            profile = request.payload.get("action_profile")
            if profile is not None and (not isinstance(profile, str) or not profile):
                raise ControlPlaneError("action_profile must be a non-empty string")
            return [
                _group_view_dict(view)
                for view in session.read_groups(profile)
            ]
        if op == "packet_out":
            return self._packet_out(request)
        if op in _ENTRY_OPS:
            return self._write(request)
        if op in _MEMBER_OPS:
            return self._write_member(request)
        if op in _GROUP_OPS:
            return self._write_group(request)
        raise ControlPlaneError(f"unknown control op: {op!r}")

    def _write(self, request: ControlRequest) -> Any:
        """执行表项写入，并维护设备与 flows 的事务日志。

        顺序为：读取旧值 -> 记录设备写入开始 -> 写设备 -> 保存 flows
        -> 提交日志。flows 保存失败时抛 ``ControlPlaneError``，设备已改的
        事实保留在事务日志中。
        """
        if self._recovery_required:
            raise ControlPlaneError(
                "control service is in recovery_required state"
            )
        if self._store.path is None:
            raise ControlPlaneError("flows path is not configured")
        session = self._session(request.switch)
        switch = request.switch
        assert switch is not None
        updates = self._updates(request)
        preview = self._store.preview_table(switch, updates)
        operations = self._table_operations(session, updates)
        journal = self._begin_journal(request, switch, operations)
        try:
            session.apply(updates)
        except Exception as exc:
            self._journal_failed(journal, exc)
            raise
        self._journal_device_done(journal)
        try:
            self._store.save(preview)
        except FlowError as exc:
            self._journal_failed(journal, exc)
            raise ControlPlaneError(
                f"switch {switch} updated, but flows save failed: {exc}"
            ) from exc
        self._journal_committed(journal)
        return {"switch": switch, "count": len(updates)}

    def _write_member(self, request: ControlRequest) -> Any:
        """执行 action profile member 写入，并维护事务日志。"""
        if self._recovery_required:
            raise ControlPlaneError("control service is in recovery_required state")
        if self._store.path is None:
            raise ControlPlaneError("flows path is not configured")
        session = self._session(request.switch)
        switch = request.switch
        assert switch is not None
        member = member_from_dict(request.payload.get("member"))
        kind = {
            "member_insert": ActionProfileUpdate.member_insert,
            "member_modify": ActionProfileUpdate.member_modify,
            "member_delete": ActionProfileUpdate.member_delete,
        }[request.op](member)
        preview = self._store.preview_member(switch, kind)
        old = self._read_member(session, member)
        operation = {
            "entity_type": "member",
            "operation": request.op.removeprefix("member_"),
            "old": member_to_dict(old) if old is not None else None,
            "new": None if request.op == "member_delete" else member_to_dict(member),
        }
        journal = self._begin_journal(request, switch, [operation])
        try:
            if request.op == "member_delete":
                session.delete_member(member)
            elif request.op == "member_modify":
                session.modify_member(member)
            else:
                session.insert_member(member)
        except Exception as exc:
            self._journal_failed(journal, exc)
            raise
        self._journal_device_done(journal)
        try:
            self._store.save(preview)
        except FlowError as exc:
            self._journal_failed(journal, exc)
            raise ControlPlaneError(
                f"switch {switch} updated, but flows save failed: {exc}"
            ) from exc
        self._journal_committed(journal)
        return {"switch": switch, "member": member_to_dict(member)}

    def _write_group(self, request: ControlRequest) -> Any:
        """执行 action profile group 写入，并维护事务日志。"""
        if self._recovery_required:
            raise ControlPlaneError("control service is in recovery_required state")
        if self._store.path is None:
            raise ControlPlaneError("flows path is not configured")
        session = self._session(request.switch)
        switch = request.switch
        assert switch is not None
        group = group_from_dict(request.payload.get("group"))
        kind = {
            "group_insert": ActionProfileUpdate.group_insert,
            "group_modify": ActionProfileUpdate.group_modify,
            "group_delete": ActionProfileUpdate.group_delete,
        }[request.op](group)
        preview = self._store.preview_group(switch, kind)
        old = self._read_group(session, group)
        operation = {
            "entity_type": "group",
            "operation": request.op.removeprefix("group_"),
            "old": group_to_dict(old) if old is not None else None,
            "new": None if request.op == "group_delete" else group_to_dict(group),
        }
        journal = self._begin_journal(request, switch, [operation])
        try:
            if request.op == "group_delete":
                session.delete_group(group)
            elif request.op == "group_modify":
                session.modify_group(group)
            else:
                session.insert_group(group)
        except Exception as exc:
            self._journal_failed(journal, exc)
            raise
        self._journal_device_done(journal)
        try:
            self._store.save(preview)
        except FlowError as exc:
            self._journal_failed(journal, exc)
            raise ControlPlaneError(
                f"switch {switch} updated, but flows save failed: {exc}"
            ) from exc
        self._journal_committed(journal)
        return {"switch": switch, "group": group_to_dict(group)}

    def _begin_journal(
        self,
        request: ControlRequest,
        switch: str,
        operations: list[dict[str, Any]],
    ) -> TransactionJournal:
        """创建设备写入事务日志，并标记写入已开始。"""
        journal = TransactionJournal(
            request_id=request.request_id,
            switch=switch,
            operations=operations,
        )
        self._journal_store.create(journal)
        journal.set_step("device_write_started", True)
        self._journal_store.save(journal)
        return journal

    def _journal_device_done(self, journal: TransactionJournal) -> None:
        """标记设备写入完成，使事务进入部分提交状态。"""
        journal.set_step("device_write_done", True)
        journal.tx_state = "PARTIALLY_COMMITTED"
        self._journal_store.save(journal)

    def _journal_committed(self, journal: TransactionJournal) -> None:
        """标记 flows 已保存并提交事务，然后删除日志。"""
        journal.set_step("flows_saved", True)
        journal.tx_state = "COMMITTED"
        self._journal_store.save(journal)
        self._journal_store.delete(journal.request_id)

    def _journal_failed(self, journal: TransactionJournal, exc: Exception) -> None:
        """记录失败、尝试恢复，并刷新 ``recovery_required``。"""
        journal.tx_state = "FAILED"
        journal.error = str(exc)
        self._journal_store.save(journal)
        try:
            self._recovery.recover(journal)
        except Exception:
            self._recovery_required = True
        self._recovery_required = (
            self._recovery_required
            or self._journal_store.has_in_doubt()
            or self._journal_store.scan_incomplete() != []
        )

    def _table_operations(
        self, session: SwitchSession, updates: Sequence[TableUpdate]
    ) -> list[dict[str, Any]]:
        """把更新转换为事务日志中的 old/new 记录。

        Args:
            session: 目标交换机会话，用于读取旧值。
            updates: 待应用的更新。

        Returns:
            每条更新对应的日志操作字典。
        """
        views_by_table: dict[str, list[Any]] = {}
        result: list[dict[str, Any]] = []
        for update in updates:
            table = update.entry.table
            if table not in views_by_table:
                views_by_table[table] = session.read(table)
            current = None
            key = _key(update.entry)
            for view in views_by_table[table]:
                candidate = TableEntrySpec(
                    table=view.table,
                    match=dict(view.match),
                    action=view.action or None,
                    params=dict(view.params),
                    priority=view.priority,
                    default_action=view.default,
                    action_profile_member_id=view.action_profile_member_id,
                    action_profile_group_id=view.action_profile_group_id,
                )
                if _key(candidate) == key:
                    current = candidate
                    break
            result.append(
                {
                    "entity_type": "table",
                    "operation": update.kind,
                    "old": entry_to_dict(current) if current is not None else None,
                    "new": None if update.kind == "delete" else entry_to_dict(update.entry),
                }
            )
        return result

    @staticmethod
    def _read_member(
        session: SwitchSession, member: ActionProfileMemberSpec
    ) -> ActionProfileMemberSpec | None:
        """读取指定 member 的当前值；不存在时返回 None。"""
        for view in session.read_members(member.action_profile):
            if view.member_id == member.member_id:
                return ActionProfileMemberSpec(
                    action_profile=view.action_profile,
                    member_id=view.member_id,
                    action=view.action,
                    params=view.params,
                )
        return None

    @staticmethod
    def _read_group(
        session: SwitchSession, group: ActionProfileGroupSpec
    ) -> ActionProfileGroupSpec | None:
        """读取指定 group 的当前值；不存在时返回 None。"""
        for view in session.read_groups(group.action_profile):
            if view.group_id == group.group_id:
                return ActionProfileGroupSpec(
                    action_profile=view.action_profile,
                    group_id=view.group_id,
                    members=view.members,
                    max_size=view.max_size,
                )
        return None

    def _packet_out(self, request: ControlRequest) -> Any:
        """解析 base64 报文与元数据，并通过会话注入交换机。

        Raises:
            ControlPlaneError: payload 或 metadata 非法。
        """
        session = self._session(request.switch)
        payload = request.payload.get("payload_b64")
        if not isinstance(payload, str) or not payload:
            raise ControlPlaneError("packet_out payload_b64 must be a non-empty string")
        try:
            raw = base64.b64decode(payload, validate=True)
        except Exception as exc:
            raise ControlPlaneError(f"invalid packet_out payload: {exc}") from exc
        metadata_raw = request.payload.get("metadata", {})
        if not isinstance(metadata_raw, dict):
            raise ControlPlaneError("packet_out metadata must be an object")
        metadata: dict[int, bytes] = {}
        for key, value in metadata_raw.items():
            try:
                metadata_id = int(key)
            except (TypeError, ValueError) as exc:
                raise ControlPlaneError(f"invalid packet_out metadata id: {key!r}") from exc
            if not isinstance(value, str):
                raise ControlPlaneError("packet_out metadata values must be base64 strings")
            try:
                metadata[metadata_id] = base64.b64decode(value, validate=True)
            except Exception as exc:
                raise ControlPlaneError(f"invalid packet_out metadata: {exc}") from exc
        session.packet_out(raw, metadata)
        return {"switch": request.switch, "bytes": len(raw)}

    def _updates(self, request: ControlRequest) -> list[TableUpdate]:
        """把请求负载解析成待应用的 ``TableUpdate`` 列表。"""
        op = request.op
        payload = request.payload
        if op == "apply":
            raw = payload.get("updates")
            if not isinstance(raw, list) or not raw:
                raise ControlPlaneError("apply requires a non-empty updates list")
            return [update_from_dict(item) for item in raw]
        if op == "set_default":
            table = payload.get("table")
            action = payload.get("action")
            params = payload.get("params", {})
            if not isinstance(table, str) or not table:
                raise ControlPlaneError("table must be a non-empty string")
            if not isinstance(action, str) or not action:
                raise ControlPlaneError("action must be a non-empty string")
            if not isinstance(params, dict):
                raise ControlPlaneError("params must be an object")
            entry = TableEntrySpec(
                table=table,
                action=action,
                params=params,
                default_action=True,
            )
            return [TableUpdate.modify(entry)]
        entry = entry_from_dict(payload.get("entry"))
        if op == "insert":
            return [TableUpdate.insert(entry)]
        if op == "modify":
            return [TableUpdate.modify(entry)]
        return [TableUpdate.delete(entry)]

    @staticmethod
    def _old_entries(
        session: SwitchSession, updates: Sequence[TableUpdate]
    ) -> list[TableEntrySpec]:
        """读取与更新相关的旧表项；读取失败的表会被跳过。"""
        old: list[TableEntrySpec] = []
        tables = {update.entry.table for update in updates}
        keys = {_key(update.entry) for update in updates}
        for table in sorted(tables):
            try:
                views = session.read(table)
            except Exception:
                continue
            for view in views:
                entry = TableEntrySpec(
                    table=view.table,
                    match=dict(view.match),
                    action=view.action,
                    params=dict(view.params),
                    priority=view.priority,
                    default_action=view.default,
                    action_profile_member_id=view.action_profile_member_id,
                    action_profile_group_id=view.action_profile_group_id,
                )
                if _key(entry) in keys:
                    old.append(entry)
        return old
