"""In-process Hermes plugin tool adapter implementing PluginToolPort."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from waltz.hermes_adapter.profile_scope import bind_profile_scope
from waltz.hermes_adapter.redaction import sanitize_error_detail
from waltz.sources.plugin_port import validate_plugin_tool_policy

DispatchToolFn = Callable[..., Any]
_DISPATCH_UNAVAILABLE = object()


def _error_payload(code: str, message: Any) -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "code": code,
            "message": sanitize_error_detail(message),
        },
    }


def _sanitize_dict_errors(payload: dict[str, Any]) -> dict[str, Any]:
    if "error" not in payload or payload["error"] is None:
        return payload
    sanitized = dict(payload)
    raw_err = sanitized["error"]
    if isinstance(raw_err, dict):
        err_copy = dict(raw_err)
        if "message" in err_copy and err_copy["message"] is not None:
            err_copy["message"] = sanitize_error_detail(err_copy["message"])
        sanitized["error"] = err_copy
    else:
        sanitized["error"] = sanitize_error_detail(raw_err)
    return sanitized


class HermesPluginToolAdapter:
    """Read-only PluginToolPort backed by Hermes's ``ctx.dispatch_tool`` API."""

    def __init__(
        self,
        *,
        ctx: Any = None,
        owner_home: Path | str | None = None,
        builtin_allowlist: frozenset[str] = frozenset(),
        dispatch_tool_fn: DispatchToolFn | None = None,
    ) -> None:
        self._ctx = ctx
        self._owner_home = Path(owner_home) if owner_home is not None else None
        self._builtin_allowlist = frozenset(builtin_allowlist)
        self._dispatch_tool_fn = dispatch_tool_fn

    def call_readonly(
        self,
        tool: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        """Validate policy, dispatch via ``ctx.dispatch_tool`` inside owner scope, and normalize."""
        denied = validate_plugin_tool_policy(
            tool,
            builtin_allowlist=self._builtin_allowlist,
        )
        if denied is not None:
            return denied

        try:
            raw_result = self._dispatch_in_scope(tool, dict(arguments), call_id)
        except Exception as exc:
            return _error_payload("PROVIDER_ERROR", f"{type(exc).__name__}: {exc}")

        if raw_result is _DISPATCH_UNAVAILABLE:
            return _error_payload(
                "PROVIDER_ERROR",
                "Plugin tool dispatch unavailable: ctx.dispatch_tool is not available",
            )

        return self._normalize_payload(raw_result)

    def _normalize_payload(self, raw_result: Any) -> dict[str, Any]:
        if isinstance(raw_result, str):
            try:
                raw_result = json.loads(raw_result)
            except json.JSONDecodeError as exc:
                return _error_payload(
                    "INVALID_RESPONSE",
                    f"Plugin tool returned non-JSON payload: {exc}",
                )

        if isinstance(raw_result, list):
            return {"ok": True, "result": raw_result}

        if isinstance(raw_result, dict):
            return _sanitize_dict_errors(raw_result)

        return _error_payload(
            "INVALID_RESPONSE",
            f"Unexpected plugin tool result type: {type(raw_result).__name__}",
        )

    def _dispatch_in_scope(
        self,
        tool: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> Any:
        with bind_profile_scope(self._owner_home):
            dispatch_fn = self._resolve_dispatch_fn()
            if dispatch_fn is None:
                return _DISPATCH_UNAVAILABLE
            return dispatch_fn(tool, arguments, call_id)

    def _resolve_dispatch_fn(self) -> DispatchToolFn | None:
        if self._dispatch_tool_fn is not None:
            return self._dispatch_tool_fn
        dispatch_tool = getattr(self._ctx, "dispatch_tool", None)
        if not callable(dispatch_tool):
            return None

        def _dispatch(tool: str, arguments: dict[str, Any], call_id: str) -> Any:
            del call_id
            return dispatch_tool(tool, arguments)

        return _dispatch
