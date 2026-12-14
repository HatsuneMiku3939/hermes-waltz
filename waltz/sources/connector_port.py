"""Read-only connector port protocol, tool normalization, and allowlist enforcement."""

from __future__ import annotations

from typing import Any, Protocol

READONLY_CONNECTOR_ALLOWLIST: frozenset[str] = frozenset(
    {
        "connectors__googlecalendar__EVENTS_LIST",
        "connectors__gmail__FETCH_EMAILS",
    }
)

READONLY_ACTION_VERBS: frozenset[str] = frozenset(
    {
        "LIST",
        "GET",
        "FETCH",
        "SEARCH",
        "QUERY",
        "READ",
        "FIND",
        "RETRIEVE",
        "SHOW",
        "CHECK",
        "LOOKUP",
    }
)

WRITE_ACTION_VERBS: frozenset[str] = frozenset(
    {
        "SEND",
        "CREATE",
        "UPDATE",
        "DELETE",
        "REMOVE",
        "PATCH",
        "POST",
        "PUT",
        "INSERT",
        "MODIFY",
        "ARCHIVE",
        "TRASH",
        "MOVE",
        "DRAFT",
        "REPLY",
        "FORWARD",
        "PUBLISH",
        "DISMISS",
        "APPROVE",
        "CANCEL",
        "CLOSE",
        "MERGE",
        "WRITE",
        "SET",
        "ADD",
        "DROP",
    }
)


class ConnectorPort(Protocol):
    """Read-only port for invoking hosted connector tools outside Hermes internals."""

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]: ...


def normalize_connector_tool_name(connector: str, slug: str) -> str:
    """Return a canonical connector tool name with any redundant vendor prefix stripped.

    Example:
        normalize_connector_tool_name("gmail", "GMAIL_FETCH_EMAILS")
        -> "connectors__gmail__FETCH_EMAILS"
    """
    connector_name = connector.strip().lower()
    if not connector_name:
        raise ValueError("connector must be a non-empty string")

    tool_slug = slug.strip()
    if not tool_slug:
        raise ValueError("slug must be a non-empty string")

    qualified_prefix = f"connectors__{connector_name}__"
    if tool_slug.lower().startswith(qualified_prefix):
        tool_slug = tool_slug[len(qualified_prefix) :]

    redundant_prefix = f"{connector_name.upper()}_"
    if tool_slug.upper().startswith(redundant_prefix):
        tool_slug = tool_slug[len(redundant_prefix) :]

    if not tool_slug:
        raise ValueError("slug must remain non-empty after stripping redundant prefix")

    return f"connectors__{connector_name}__{tool_slug}"


def enforce_readonly_allowlist(
    tool_name: str,
    allowlist: frozenset[str] = READONLY_CONNECTOR_ALLOWLIST,
) -> dict[str, Any] | None:
    """Return a POLICY_DENIED error payload if tool_name is not in the allowlist."""
    if tool_name in allowlist:
        return None
    return {
        "error": {
            "code": "POLICY_DENIED",
            "message": f"Connector tool '{tool_name}' is not permitted in read-only mode.",
        }
    }


def is_readonly_connector_tool(tool_name: str) -> bool:
    """Return True iff tool_name is a 3-part connectors__<app>__<ACTION> read-only tool."""
    if not isinstance(tool_name, str) or not tool_name or tool_name != tool_name.strip():
        return False
    parts = tool_name.split("__")
    if len(parts) != 3 or parts[0] != "connectors":
        return False
    app_name, action = parts[1], parts[2]
    if not app_name or app_name != app_name.strip() or not action or action != action.strip():
        return False
    tokens = {tok.upper() for tok in action.split("_") if tok}
    if not tokens:
        return False
    if tokens & WRITE_ACTION_VERBS:
        return False
    return bool(tokens & READONLY_ACTION_VERBS)


def enforce_generic_readonly(tool_name: str) -> dict[str, Any] | None:
    """Return a WRITE_TOOL_BLOCKED error payload if tool_name is not a read-only connector tool."""
    if is_readonly_connector_tool(tool_name):
        return None
    return {
        "ok": False,
        "error": {
            "code": "WRITE_TOOL_BLOCKED",
            "message": (
                f"Connector tool '{tool_name}' is blocked in read-only mode. "
                "Only read-only connector tools (connectors__<app>__<READONLY_ACTION>) "
                "are permitted."
            ),
        },
    }


def extract_connector_error(response: Any) -> str | None:
    """Extract a concise error string from a connector response dict, or None on success."""
    if not isinstance(response, dict):
        return f"INVALID_RESPONSE: expected dict, got {type(response).__name__}"

    if "error" in response and response["error"] is not None:
        err = response["error"]
        if isinstance(err, dict):
            code = str(err.get("code") or "").strip()
            message = str(err.get("message") or "").strip()
            if code and message:
                return f"{code}: {message}"
            return code or message or "CONNECTOR_ERROR"
        return str(err)

    inner = response.get("response")
    if isinstance(inner, dict) and inner.get("successful") is False:
        err_msg = str(inner.get("error") or inner.get("message") or "").strip()
        return err_msg or "CONNECTOR_UNSUCCESSFUL"

    return None
