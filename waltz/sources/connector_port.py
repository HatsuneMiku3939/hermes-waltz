"""Read-only connector port protocol, tool normalization, and allowlist enforcement."""

from __future__ import annotations

from typing import Any, Protocol

READONLY_CONNECTOR_ALLOWLIST: frozenset[str] = frozenset(
    {
        "connectors__googlecalendar__EVENTS_LIST",
        "connectors__gmail__FETCH_EMAILS",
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
