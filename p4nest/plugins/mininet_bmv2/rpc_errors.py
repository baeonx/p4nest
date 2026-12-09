from __future__ import annotations

from typing import Any


def rpc_error_text(exc: Any) -> str:
    code = "UNKNOWN"
    details = str(exc)
    if hasattr(exc, "code"):
        try:
            code = exc.code().name
        except Exception:  # noqa: BLE001, S110 - 第三方异常对象形状不固定
            pass
    if hasattr(exc, "details"):
        try:
            details = exc.details() or details
        except Exception:  # noqa: BLE001, S110 - 第三方异常对象形状不固定
            pass
    return f"{code}: {details}"


def status_error_text(status: Any) -> str:
    code = getattr(status, "code", 0)
    message = getattr(status, "message", "")
    return f"status={code}: {message}".rstrip()
