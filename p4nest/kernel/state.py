"""实验生命周期状态机。

Responsibilities:
    - 定义 ``ExperimentState`` 与合法转换表。
    - 把内核状态映射为 ``run.json`` 的 ``status``。

Boundaries:
    - 纯内存，不做 I/O，不触碰插件。
    - 不规定步骤做什么，只规定能往哪走。

Thread safety:
    - ``StateMachine`` 不是线程安全的；内核在持锁时调用。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .errors import InvalidStateTransition


class ExperimentState(str, Enum):
    """一次实验从创建到清理的状态。"""

    NEW = "new"
    PLANNED = "planned"
    BUILT = "built"
    STARTED = "starting"
    READY = "ready"
    CONNECTED = "connected"
    INSTALLED = "installed"
    FLOWS_APPLIED = "flows-applied"
    SERVING = "serving"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


_ALLOWED: dict[ExperimentState, frozenset[ExperimentState]] = {
    ExperimentState.NEW: frozenset(
        {ExperimentState.PLANNED, ExperimentState.FAILED, ExperimentState.STOPPING}
    ),
    ExperimentState.PLANNED: frozenset(
        {ExperimentState.BUILT, ExperimentState.FAILED, ExperimentState.STOPPING}
    ),
    ExperimentState.BUILT: frozenset(
        {ExperimentState.STARTED, ExperimentState.FAILED, ExperimentState.STOPPING}
    ),
    ExperimentState.STARTED: frozenset(
        {ExperimentState.READY, ExperimentState.FAILED, ExperimentState.STOPPING}
    ),
    ExperimentState.READY: frozenset(
        {ExperimentState.CONNECTED, ExperimentState.FAILED, ExperimentState.STOPPING}
    ),
    ExperimentState.CONNECTED: frozenset(
        {ExperimentState.INSTALLED, ExperimentState.FAILED, ExperimentState.STOPPING}
    ),
    ExperimentState.INSTALLED: frozenset(
        {
            ExperimentState.FLOWS_APPLIED,
            ExperimentState.FAILED,
            ExperimentState.STOPPING,
        }
    ),
    ExperimentState.FLOWS_APPLIED: frozenset(
        {ExperimentState.SERVING, ExperimentState.FAILED, ExperimentState.STOPPING}
    ),
    ExperimentState.SERVING: frozenset(
        {ExperimentState.FAILED, ExperimentState.STOPPING}
    ),
    ExperimentState.FAILED: frozenset({ExperimentState.STOPPING}),
    ExperimentState.STOPPING: frozenset({ExperimentState.STOPPED, ExperimentState.FAILED}),
    ExperimentState.STOPPED: frozenset(),
}

_RUN_STATUS: dict[ExperimentState, str] = {
    ExperimentState.NEW: "planned",
    ExperimentState.PLANNED: "planned",
    ExperimentState.BUILT: "built",
    ExperimentState.STARTED: "starting",
    ExperimentState.READY: "started",
    ExperimentState.CONNECTED: "started",
    ExperimentState.INSTALLED: "started",
    ExperimentState.FLOWS_APPLIED: "started",
    ExperimentState.SERVING: "started",
    ExperimentState.STOPPING: "stopped",
    ExperimentState.STOPPED: "stopped",
    ExperimentState.FAILED: "error",
}


@dataclass
class StateMachine:
    """按转换表推进的状态容器。

    Args:
        state: 初始状态；默认 ``NEW``。

    Invariants:
        - ``state`` 只会通过 :meth:`advance` 改变。
        - 非法转换抛 :class:`InvalidStateTransition`，状态保持不变。
    """

    state: ExperimentState = ExperimentState.NEW

    def can(self, target: ExperimentState) -> bool:
        """返回当前状态是否允许转到 ``target``。"""
        return target in _ALLOWED[self.state]

    def advance(self, target: ExperimentState) -> ExperimentState:
        """转到 ``target`` 并返回新状态。

        Raises:
            InvalidStateTransition: 转换不在允许表中。
        """
        if not self.can(target):
            raise InvalidStateTransition(self.state, target)
        self.state = target
        return self.state


def run_status(state: ExperimentState) -> str:
    """返回状态对应的 ``run.json`` 状态字符串。"""
    return _RUN_STATUS[state]
