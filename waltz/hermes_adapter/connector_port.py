"""In-process Hermes connector adapter implementing ConnectorPort.

Note: This single file isolates the temporary in-process workaround using
``tools.connectors.dispatch.dispatch_connector_call`` (validated in Spike 001).
Once upstream Hermes exposes an official ``ctx.call_connector`` API, only this
module needs to be swapped.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from waltz.sources.connector_port import (
    READONLY_CONNECTOR_ALLOWLIST,
    enforce_readonly_allowlist,
    is_readonly_connector_tool,
)

DispatchFn = Callable[..., Any]


class HermesConnectorAdapter:
    """Read-only ConnectorPort backed by Hermes's in-process connector dispatcher."""

    def __init__(
        self,
        *,
        owner_home: Path | str | None = None,
        allowlist: frozenset[str] | None = None,
        dispatch_fn: DispatchFn | None = None,
    ) -> None:
        self._owner_home = Path(owner_home) if owner_home is not None else None
        self._allowlist = allowlist
        self._dispatch_fn = dispatch_fn
        self._env_lock = threading.Lock()

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        """Dispatch a read-only connector call and return a dict payload."""
        if self._allowlist is not None:
            denied = enforce_readonly_allowlist(tool_name, allowlist=self._allowlist)
            if denied is not None:
                return denied
        elif not (
            tool_name in READONLY_CONNECTOR_ALLOWLIST or is_readonly_connector_tool(tool_name)
        ):
            return {
                "error": {
                    "code": "POLICY_DENIED",
                    "message": f"Connector tool '{tool_name}' is not permitted in read-only mode.",
                }
            }

        try:
            raw_result = self._dispatch_with_env(tool_name, arguments, call_id)
        except Exception as exc:
            return {
                "error": {
                    "code": "PROVIDER_ERROR",
                    "message": f"{type(exc).__name__}: {exc}",
                }
            }

        if isinstance(raw_result, dict):
            return raw_result

        if isinstance(raw_result, str):
            try:
                parsed = json.loads(raw_result)
            except json.JSONDecodeError as exc:
                return {
                    "error": {
                        "code": "INVALID_RESPONSE",
                        "message": f"Connector returned non-JSON payload: {exc}",
                    }
                }
            if isinstance(parsed, dict):
                return parsed
            return {
                "error": {
                    "code": "INVALID_RESPONSE",
                    "message": (
                        f"Connector returned JSON {type(parsed).__name__}, expected object."
                    ),
                }
            }

        return {
            "error": {
                "code": "INVALID_RESPONSE",
                "message": f"Unexpected connector result type: {type(raw_result).__name__}",
            }
        }

    def _dispatch_with_env(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> Any:
        dispatch_fn = self._resolve_dispatch_fn()
        if self._owner_home is None:
            return dispatch_fn(tool_name, arguments, call_id)

        target_home = str(self._owner_home)
        with self._env_lock:
            prior_home = os.environ.get("HERMES_HOME")
            os.environ["HERMES_HOME"] = target_home
            try:
                return dispatch_fn(tool_name, arguments, call_id)
            finally:
                if prior_home is None:
                    os.environ.pop("HERMES_HOME", None)
                else:
                    os.environ["HERMES_HOME"] = prior_home

    def _resolve_dispatch_fn(self) -> DispatchFn:
        if self._dispatch_fn is not None:
            return self._dispatch_fn
        from tools.connectors.dispatch import dispatch_connector_call

        return dispatch_connector_call
