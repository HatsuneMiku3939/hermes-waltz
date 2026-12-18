"""In-process Hermes device adapter implementing DevicePort for phone Inbox sources."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from waltz.hermes_adapter.profile_scope import bind_profile_scope
from waltz.sources.device_port import enforce_device_allowlist

DispatchFn = Callable[..., Any]
_DISPATCH_UNAVAILABLE = object()


def _failed(message: str) -> dict[str, Any]:
    return {"status": "failed", "error": message}


class HermesDeviceAdapter:
    """Read-only DevicePort backed by Hermes plugin tool dispatch."""

    def __init__(
        self,
        *,
        ctx: Any = None,
        owner_home: Path | str | None = None,
        dispatch_fn: DispatchFn | None = None,
    ) -> None:
        self._ctx = ctx
        self._owner_home = Path(owner_home) if owner_home is not None else None
        self._dispatch_fn = dispatch_fn

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        denied = enforce_device_allowlist(tool_name)
        if denied is not None:
            return denied
        try:
            raw_result = self._dispatch_in_scope(tool_name, arguments, call_id)
        except Exception as exc:
            return _failed(f"{type(exc).__name__}: {exc}")
        if raw_result is _DISPATCH_UNAVAILABLE:
            return _failed("Device tool dispatch unavailable: ctx.dispatch_tool is not available")
        return self._normalize(raw_result)

    def _normalize(self, raw_result: Any) -> dict[str, Any]:
        if isinstance(raw_result, str):
            try:
                raw_result = json.loads(raw_result)
            except json.JSONDecodeError as exc:
                return _failed(f"INVALID_RESPONSE: non-JSON payload: {exc}")
        if not isinstance(raw_result, dict):
            return _failed(f"INVALID_RESPONSE: unexpected result type {type(raw_result).__name__}")

        outer_status = str(raw_result.get("status") or "failed").strip() or "failed"
        inner = raw_result.get("result")
        if outer_status.lower() == "succeeded":
            if isinstance(inner, dict):
                data = inner.get("data")
                if isinstance(data, dict):
                    return {**data, "status": str(inner.get("status") or "succeeded")}
                normalized = dict(inner)
                normalized.setdefault("status", "succeeded")
                return normalized
            return {**raw_result, "status": outer_status}

        error = raw_result.get("error") or raw_result.get("message")
        if not error and isinstance(inner, dict):
            error = inner.get("error") or inner.get("message")
        normalized = {"status": outer_status}
        if error:
            normalized["error"] = error
        return normalized

    def _dispatch_in_scope(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> Any:
        with bind_profile_scope(self._owner_home):
            dispatch_fn = self._resolve_dispatch_fn()
            if dispatch_fn is None:
                return _DISPATCH_UNAVAILABLE
            return dispatch_fn(tool_name, arguments, call_id)

    def _resolve_dispatch_fn(self) -> DispatchFn | None:
        if self._dispatch_fn is not None:
            return self._dispatch_fn
        dispatch_tool = getattr(self._ctx, "dispatch_tool", None)
        if not callable(dispatch_tool):
            return None

        def _dispatch(tool_name: str, arguments: dict[str, Any], call_id: str) -> Any:
            del call_id
            return dispatch_tool(tool_name, arguments)

        return _dispatch
