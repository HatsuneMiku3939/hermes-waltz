"""Shared pure-Python read-only tool policy helpers for MCP and plugin sources."""

from __future__ import annotations

import re
from typing import Any

from waltz.sources.connector_port import (
    READONLY_ACTION_VERBS,
    WRITE_ACTION_VERBS,
)

# Extra mutation, execution, and control verbs beyond WRITE_ACTION_VERBS.
# Ambiguous nouns such as "comment", "pull", or "issue" are intentionally
# excluded so legitimate read tools (e.g. list_comments, list_pull_requests)
# remain permitted.
UNSAFE_ACTION_VERBS: frozenset[str] = WRITE_ACTION_VERBS | frozenset(
    {
        "EXECUTE",
        "EXEC",
        "RUN",
        "EVAL",
        "SHELL",
        "BASH",
        "INSTALL",
        "UNINSTALL",
        "AUTHORIZE",
        "CONNECT",
        "DISCONNECT",
        "BIND",
        "UNBIND",
        "CONFIGURE",
        "MARK",
        "MUTE",
        "UNMUTE",
        "SUBSCRIBE",
        "UNSUBSCRIBE",
        "TRIGGER",
        "INVOKE",
        "SPAWN",
        "KILL",
        "STOP",
        "START",
        "RESTART",
        "ENABLE",
        "DISABLE",
        "REVOKE",
        "GRANT",
        "SUBMIT",
        "ASSIGN",
        "UNASSIGN",
        "EDIT",
        "RENAME",
        "COPY",
        "UPLOAD",
        "IMPORT",
        "MUTATE",
        "PUSH",
        "COMMIT",
        "FORK",
        "LOCK",
        "UNLOCK",
        "REOPEN",
    }
)

BLOCKED_CORE_TOOLS: frozenset[str] = frozenset(
    {
        "terminal",
        "write_file",
        "patch",
        "execute_code",
        "delegate_task",
        "memory",
        "cronjob",
        "cronjob_manage",
        "manage_connections",
        "browser_exec",
        "computer_use",
        "skill_manage",
        "send_message",
        "clarify",
        "read_file",
        "search_files",
    }
)

_TOKEN_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")


def _policy_error(code: str, message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "code": code,
            "message": message,
        },
    }


def tokenize_tool_name(name: str) -> frozenset[str]:
    """Split a tool name across camelCase boundaries and delimiters into uppercase tokens."""
    if not isinstance(name, str) or not name:
        return frozenset()
    return frozenset(match.upper() for match in _TOKEN_RE.findall(name))


def validate_readonly_tool_name(
    tool: str,
    *,
    kind_label: str,
    blocked_prefixes: tuple[str, ...],
    bypass_read_verb: bool = False,
) -> dict[str, Any] | None:
    """Validate a tool name against prefix, core-tool, and tokenized read-only rules.

    Returns ``None`` when permitted, or a structured error dict otherwise.
    When *bypass_read_verb* is ``True`` (for vetted first-class builtin allowlist
    entries), reserved-prefix, core-tool, and unsafe-verb checks still apply while
    the required ``READONLY_ACTION_VERBS`` token check is waived.
    """
    if not isinstance(tool, str) or not tool or any(ch.isspace() for ch in tool):
        return _policy_error(
            "POLICY_DENIED",
            f"{kind_label} name must be a non-empty string without whitespace.",
        )

    lowered = tool.lower()
    for prefix in blocked_prefixes:
        if lowered.startswith(prefix):
            return _policy_error(
                "POLICY_DENIED",
                f"{kind_label} '{tool}' uses reserved prefix '{prefix}' and is not permitted.",
            )

    if lowered in BLOCKED_CORE_TOOLS:
        return _policy_error(
            "POLICY_DENIED",
            f"{kind_label} '{tool}' is a blocked core tool and is not permitted.",
        )

    tokens = tokenize_tool_name(tool)
    if not tokens:
        return _policy_error(
            "POLICY_DENIED",
            f"{kind_label} '{tool}' contains no valid identifier tokens.",
        )

    unsafe_found = tokens & UNSAFE_ACTION_VERBS
    if unsafe_found:
        return _policy_error(
            "WRITE_TOOL_BLOCKED",
            f"{kind_label} '{tool}' is blocked in read-only mode (unsafe action token).",
        )

    if not bypass_read_verb and not (tokens & READONLY_ACTION_VERBS):
        return _policy_error(
            "WRITE_TOOL_BLOCKED",
            (
                f"{kind_label} '{tool}' is blocked in read-only mode. "
                "Tool name must include a recognized read-only verb."
            ),
        )

    return None


def extract_tool_error(response: Any) -> str | None:
    """Extract a concise error string from a tool response dict, or None on success."""
    if not isinstance(response, dict):
        return f"INVALID_RESPONSE: expected dict, got {type(response).__name__}"

    if "error" in response and response["error"] is not None:
        err = response["error"]
        if isinstance(err, dict):
            code = str(err.get("code") or "").strip()
            message = str(err.get("message") or "").strip()
            if code and message:
                return f"{code}: {message}"
            return code or message or "TOOL_ERROR"
        return str(err)

    if response.get("ok") is False:
        return "TOOL_ERROR"

    return None
