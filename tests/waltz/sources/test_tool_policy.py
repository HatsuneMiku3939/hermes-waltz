"""Unit tests for waltz.sources.tool_policy."""

from __future__ import annotations

import pytest

from waltz.sources.tool_policy import (
    extract_tool_error,
    tokenize_tool_name,
    validate_readonly_tool_name,
)


def test_tokenize_tool_name_splits_camel_case_and_delimiters() -> None:
    assert tokenize_tool_name("listPullRequests_v2") == frozenset(
        {"LIST", "PULL", "REQUESTS", "V", "2"}
    )
    assert tokenize_tool_name("XMLHttpGet") == frozenset({"XML", "HTTP", "GET"})
    assert tokenize_tool_name("") == frozenset()


@pytest.mark.parametrize(
    "tool",
    [
        "list_issues",
        "getPullRequest",
        "search_comments",
        "fetch-events",
        "read_messages",
    ],
)
def test_validate_readonly_tool_name_permits_readonly_tools(tool: str) -> None:
    assert (
        validate_readonly_tool_name(
            tool,
            kind_label="MCP tool",
            blocked_prefixes=("waltz_", "internal_"),
        )
        is None
    )


@pytest.mark.parametrize(
    ("tool", "expected_code"),
    [
        ("", "POLICY_DENIED"),
        ("list issues", "POLICY_DENIED"),
        ("list_issues\n", "POLICY_DENIED"),
        ("waltz_list_routes", "POLICY_DENIED"),
        ("WALTZ_get_status", "POLICY_DENIED"),
        ("terminal", "POLICY_DENIED"),
        ("read_file", "POLICY_DENIED"),
        ("___", "POLICY_DENIED"),
        ("delete_issue", "WRITE_TOOL_BLOCKED"),
        ("get_and_delete_issue", "WRITE_TOOL_BLOCKED"),
        ("listAndExecute", "WRITE_TOOL_BLOCKED"),
        ("postComment", "WRITE_TOOL_BLOCKED"),
        ("ambiguous_action", "WRITE_TOOL_BLOCKED"),
    ],
)
def test_validate_readonly_tool_name_fails_closed(tool: str, expected_code: str) -> None:
    """[SEC-AC-002] Read-only tool validator rejects write verbs, high-risk tools, and reserved prefixes."""
    err = validate_readonly_tool_name(
        tool,
        kind_label="Plugin tool",
        blocked_prefixes=("waltz_",),
    )
    assert err is not None
    assert err["ok"] is False
    assert err["error"]["code"] == expected_code


def test_validate_readonly_tool_name_bypass_read_verb_still_blocks_unsafe_and_reserved() -> None:
    assert (
        validate_readonly_tool_name(
            "custom_allowlisted_probe",
            kind_label="Plugin tool",
            blocked_prefixes=("waltz_",),
            bypass_read_verb=True,
        )
        is None
    )
    unsafe = validate_readonly_tool_name(
        "custom_delete_probe",
        kind_label="Plugin tool",
        blocked_prefixes=("waltz_",),
        bypass_read_verb=True,
    )
    assert unsafe is not None and unsafe["error"]["code"] == "WRITE_TOOL_BLOCKED"

    reserved = validate_readonly_tool_name(
        "waltz_probe",
        kind_label="Plugin tool",
        blocked_prefixes=("waltz_",),
        bypass_read_verb=True,
    )
    assert reserved is not None and reserved["error"]["code"] == "POLICY_DENIED"

    core = validate_readonly_tool_name(
        "terminal",
        kind_label="Plugin tool",
        blocked_prefixes=("waltz_",),
        bypass_read_verb=True,
    )
    assert core is not None and core["error"]["code"] == "POLICY_DENIED"


def test_extract_tool_error_variants() -> None:
    assert extract_tool_error({"ok": True, "result": []}) is None
    assert extract_tool_error("not-a-dict") == "INVALID_RESPONSE: expected dict, got str"
    assert (
        extract_tool_error({"error": {"code": "RATE_LIMITED", "message": "slow down"}})
        == "RATE_LIMITED: slow down"
    )
    assert extract_tool_error({"error": {"code": "DENIED"}}) == "DENIED"
    assert extract_tool_error({"error": {"message": "bad request"}}) == "bad request"
    assert extract_tool_error({"error": {}}) == "TOOL_ERROR"
    assert extract_tool_error({"error": "raw failure"}) == "raw failure"
    assert extract_tool_error({"ok": False}) == "TOOL_ERROR"
