"""In-process Hermes device adapter implementing DevicePort for phone Inbox sources."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from waltz.sources.device_port import enforce_device_allowlist

DispatchFn = Callable[..., Any]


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
        self._env_lock = threading.Lock()

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        denied = enforce_device_allowlist(tool_name)
        if denied is not None:
            return denied
        dispatch_fn = self._resolve_dispatch_fn()
        if dispatch_fn is None:
            return _failed("Device tool dispatch unavailable: ctx.dispatch_tool is not available")
        try:
            raw_result = self._dispatch_with_env(dispatch_fn, tool_name, arguments, call_id)
        except Exception as exc:
            return _failed(f"{type(exc).__name__}: {exc}")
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

    def _dispatch_with_env(
        self,
        dispatch_fn: DispatchFn,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> Any:
        if self._owner_home is None:
            return self._dispatch_in_scope(dispatch_fn, tool_name, arguments, call_id)

        target_home = str(self._owner_home)
        with self._env_lock:
            prior_home = os.environ.get("HERMES_HOME")
            os.environ["HERMES_HOME"] = target_home
            try:
                return self._dispatch_in_scope(dispatch_fn, tool_name, arguments, call_id)
            finally:
                if prior_home is None:
                    os.environ.pop("HERMES_HOME", None)
                else:
                    os.environ["HERMES_HOME"] = prior_home

    def _dispatch_in_scope(
        self,
        dispatch_fn: DispatchFn,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> Any:
        # Background ticks have no per-turn secret scope; mirror the gateway
        # dispatcher's profile scope so get_secret does not fail closed.
        try:
            from agent.secret_scope import is_multiplex_active, reset_secret_scope, set_secret_scope
            from hermes_constants import get_hermes_home
            from tui_gateway.launch_profile_policy import launch_body, owner_secret_scope
        except ImportError:
            return dispatch_fn(tool_name, arguments, call_id)

        home = Path(self._owner_home if self._owner_home is not None else get_hermes_home())
        if not is_multiplex_active():
            with launch_body():
                return dispatch_fn(tool_name, arguments, call_id)
        token = set_secret_scope(owner_secret_scope(home), profile_home=str(home))
        try:
            return dispatch_fn(tool_name, arguments, call_id)
        finally:
            reset_secret_scope(token)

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
