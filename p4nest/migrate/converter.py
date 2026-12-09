"""旧 ``runtime.json`` 表项到 ``flows.json`` 记录的转换。"""

from __future__ import annotations

from typing import Any

from ..model.errors import FlowError


def convert_entry(raw: Any, switch: str, index: int) -> dict[str, Any]:
    """把一条旧 runtime 表项转换成 ``flows.json`` 记录。

    支持字段别名：``table``/``table_name``、``action``/``action_name``、
    ``params``/``action_params``、``default_action``/``is_default_action``。

    Args:
        raw: 旧 runtime 中的单条表项。
        switch: 表项所属交换机名，仅用于错误信息。
        index: 表项在 ``table_entries`` 中的下标，仅用于错误信息。

    Returns:
        可交给 :class:`FlowConfig` 的记录字典。

    Raises:
        FlowError: 表项不是对象，或缺少 table/action、match/params 类型非法。
    """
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
