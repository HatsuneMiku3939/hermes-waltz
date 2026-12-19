"""Read-only Hermes plugin tool port protocol and policy enforcement."""

from __future__ import annotations

from typing import Any, Protocol

from waltz.sources.tool_policy import validate_readonly_tool_name

_PLUGIN_BLOCKED_PREFIXES: tuple[str, ...] = ("waltz_", "connectors__", "mcp_")


class PluginToolPort(Protocol):
    """Read-only port for invoking Hermes plugin-registered tools."""

    def call_readonly(
        self,
        tool: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]: ...


def validate_plugin_tool_policy(
    tool: str,
    *,
    builtin_allowlist: frozenset[str] = frozenset(),
) -> dict[str, Any] | None:
    """Return a structured error dict if *tool* violates plugin read-only policy."""
    bypass_read_verb = isinstance(tool, str) and tool in builtin_allowlist
    return validate_readonly_tool_name(
        tool,
        kind_label="Plugin tool",
        blocked_prefixes=_PLUGIN_BLOCKED_PREFIXES,
        bypass_read_verb=bypass_read_verb,
    )
