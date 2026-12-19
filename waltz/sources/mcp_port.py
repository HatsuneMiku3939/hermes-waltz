"""Read-only plain MCP tool port protocol and policy enforcement."""

from __future__ import annotations

from typing import Any, Protocol

from waltz.sources.tool_policy import validate_readonly_tool_name

_MCP_BLOCKED_PREFIXES: tuple[str, ...] = ("waltz_", "connectors__")


class McpToolPort(Protocol):
    """Read-only port for invoking Hermes-configured plain MCP server tools."""

    def call_readonly(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]: ...


def validate_mcp_tool_policy(
    server: str,
    tool: str,
    *,
    builtin_allowlist: frozenset[str] = frozenset(),
) -> dict[str, Any] | None:
    """Return a structured error dict if *(server, tool)* violates MCP read-only policy."""
    if (
        not isinstance(server, str)
        or not server
        or any(ch.isspace() for ch in server)
        or "/" in server
    ):
        return {
            "ok": False,
            "error": {
                "code": "POLICY_DENIED",
                "message": "MCP server name must be a non-empty string without whitespace or '/'.",
            },
        }

    qualified = f"{server}/{tool}" if isinstance(tool, str) else ""
    bypass_read_verb = bool(qualified and qualified in builtin_allowlist)
    return validate_readonly_tool_name(
        tool,
        kind_label="MCP tool",
        blocked_prefixes=_MCP_BLOCKED_PREFIXES,
        bypass_read_verb=bypass_read_verb,
    )
