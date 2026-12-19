"""In-process Hermes plain MCP adapter implementing McpToolPort."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from waltz.hermes_adapter.profile_scope import bind_profile_scope
from waltz.hermes_adapter.redaction import sanitize_error_detail
from waltz.sources.mcp_port import validate_mcp_tool_policy

CallMcpFn = Callable[..., Any]
_CALL_MCP_UNAVAILABLE = object()


def _error_payload(code: str, message: Any) -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "code": code,
            "message": sanitize_error_detail(message),
        },
    }


class HermesMcpToolAdapter:
    """Read-only McpToolPort backed by Hermes's ``ctx.call_mcp`` API."""

    def __init__(
        self,
        *,
        ctx: Any = None,
        owner_home: Path | str | None = None,
        builtin_allowlist: frozenset[str] = frozenset(),
        timeout_sec: float = 30.0,
        call_mcp_fn: CallMcpFn | None = None,
    ) -> None:
        self._ctx = ctx
        self._owner_home = Path(owner_home) if owner_home is not None else None
        self._builtin_allowlist = frozenset(builtin_allowlist)
        self._timeout_sec = max(1.0, min(float(timeout_sec), 600.0))
        self._call_mcp_fn = call_mcp_fn

    def call_readonly(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        """Validate policy, dispatch via ``ctx.call_mcp`` inside owner scope, and normalize."""
        denied = validate_mcp_tool_policy(
            server,
            tool,
            builtin_allowlist=self._builtin_allowlist,
        )
        if denied is not None:
            return denied

        try:
            raw_result = self._dispatch_in_scope(server, tool, dict(arguments), call_id)
        except PermissionError as exc:
            return _error_payload("POLICY_DENIED", exc)
        except Exception as exc:
            return _error_payload("PROVIDER_ERROR", f"{type(exc).__name__}: {exc}")

        if raw_result is _CALL_MCP_UNAVAILABLE:
            return _error_payload(
                "PROVIDER_ERROR",
                "MCP tool dispatch unavailable: ctx.call_mcp is not available",
            )

        return self._normalize_envelope(raw_result)

    def _normalize_envelope(self, raw_result: Any) -> dict[str, Any]:
        if not isinstance(raw_result, dict):
            return _error_payload(
                "INVALID_RESPONSE",
                f"Unexpected MCP envelope type: {type(raw_result).__name__}",
            )

        if raw_result.get("truncated") is True:
            return _error_payload(
                "TRUNCATED_RESPONSE",
                "MCP tool response was truncated and rejected fail-closed.",
            )

        if raw_result.get("ok") is False or (
            "error" in raw_result and raw_result["error"] is not None
        ):
            raw_err = raw_result.get("error")
            if isinstance(raw_err, dict):
                code = str(raw_err.get("code") or "PROVIDER_ERROR").strip() or "PROVIDER_ERROR"
                msg = raw_err.get("message") or raw_err
                return _error_payload(code, msg)
            return _error_payload("PROVIDER_ERROR", raw_err or "MCP tool returned an error")

        structured = raw_result.get("structuredContent")
        if isinstance(structured, (dict, list)):
            return {"ok": True, "result": structured}

        value = raw_result.get("result", raw_result)

        if isinstance(value, (dict, list)):
            return {"ok": True, "result": value}

        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError as exc:
                return _error_payload(
                    "INVALID_RESPONSE",
                    f"MCP tool returned non-JSON payload: {exc}",
                )
            if isinstance(parsed, (dict, list)):
                return {"ok": True, "result": parsed}
            return _error_payload(
                "INVALID_RESPONSE",
                f"MCP tool returned JSON {type(parsed).__name__}, expected object or list.",
            )

        return _error_payload(
            "INVALID_RESPONSE",
            f"Unexpected MCP result type: {type(value).__name__}",
        )

    def _dispatch_in_scope(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> Any:
        with bind_profile_scope(self._owner_home):
            call_mcp_fn = self._resolve_call_mcp_fn()
            if call_mcp_fn is None:
                return _CALL_MCP_UNAVAILABLE
            return call_mcp_fn(server, tool, arguments, call_id)

    def _resolve_call_mcp_fn(self) -> CallMcpFn | None:
        if self._call_mcp_fn is not None:
            return self._call_mcp_fn
        call_mcp = getattr(self._ctx, "call_mcp", None)
        if not callable(call_mcp):
            return None

        def _call(
            server: str,
            tool: str,
            arguments: dict[str, Any],
            call_id: str,
        ) -> Any:
            del call_id
            return call_mcp(server, tool, arguments=arguments, timeout=self._timeout_sec)

        return _call
