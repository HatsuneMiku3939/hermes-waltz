"""Unit tests for pure-Python MCP tool policy and tokenization."""

from __future__ import annotations

import unittest

from waltz.sources.mcp_port import validate_mcp_tool_policy
from waltz.sources.tool_policy import extract_tool_error, tokenize_tool_name


class TestTokenizeToolName(unittest.TestCase):
    def test_splits_camel_case_and_delimiters(self) -> None:
        self.assertEqual(
            tokenize_tool_name("listNotifications"), frozenset({"LIST", "NOTIFICATIONS"})
        )
        self.assertEqual(tokenize_tool_name("getHTTPStatus"), frozenset({"GET", "HTTP", "STATUS"}))
        self.assertEqual(tokenize_tool_name("delete-comment"), frozenset({"DELETE", "COMMENT"}))
        self.assertEqual(tokenize_tool_name("repo.update"), frozenset({"REPO", "UPDATE"}))
        self.assertEqual(
            tokenize_tool_name("mark_all_notifications_read"),
            frozenset({"MARK", "ALL", "NOTIFICATIONS", "READ"}),
        )
        self.assertEqual(tokenize_tool_name(""), frozenset())


class TestValidateMcpToolPolicy(unittest.TestCase):
    def test_allows_valid_readonly_mcp_tools(self) -> None:
        for tool in (
            "list_notifications",
            "listNotifications",
            "list_comments",
            "list_pull_requests",
            "get_issue",
            "search_repositories",
            "fetch-records",
            "repo.query",
        ):
            with self.subTest(tool=tool):
                self.assertIsNone(validate_mcp_tool_policy("github", tool))

    def test_rejects_invalid_server_or_tool_identifiers(self) -> None:
        for server, tool in (
            ("", "list_notifications"),
            ("git hub", "list_notifications"),
            ("github/extra", "list_notifications"),
            ("github", ""),
            ("github", "list notifications"),
            ("github", "___"),
        ):
            with self.subTest(server=server, tool=tool):
                err = validate_mcp_tool_policy(server, tool)
                self.assertIsNotNone(err)
                self.assertEqual(err["error"]["code"], "POLICY_DENIED")

    def test_rejects_write_and_execution_verbs(self) -> None:
        for tool in (
            "mark_all_notifications_read",
            "createIssue",
            "delete-comment",
            "repo.update",
            "execute_query",
            "run_search",
            "send_message",
            "dismiss_notification",
            "configure_webhook",
            "subscribe_thread",
        ):
            with self.subTest(tool=tool):
                err = validate_mcp_tool_policy("github", tool)
                self.assertIsNotNone(err)
                self.assertIn(err["error"]["code"], {"WRITE_TOOL_BLOCKED", "POLICY_DENIED"})

    def test_rejects_noun_only_tool_without_read_verb(self) -> None:
        err = validate_mcp_tool_policy("github", "notifications")
        self.assertIsNotNone(err)
        self.assertEqual(err["error"]["code"], "WRITE_TOOL_BLOCKED")

    def test_rejects_reserved_prefixes_and_core_tools(self) -> None:
        for tool in ("waltz_status", "connectors__gmail__FETCH_EMAILS", "terminal", "read_file"):
            with self.subTest(tool=tool):
                err = validate_mcp_tool_policy("github", tool)
                self.assertIsNotNone(err)
                self.assertEqual(err["error"]["code"], "POLICY_DENIED")

    def test_builtin_allowlist_waives_read_verb_but_still_blocks_unsafe_tools(self) -> None:
        allowlist = frozenset(
            {
                "github/notifications",
                "github/delete_issue",
                "github/terminal",
                "github/waltz_status",
            }
        )
        self.assertIsNone(
            validate_mcp_tool_policy("github", "notifications", builtin_allowlist=allowlist)
        )
        # Other server does not match exact server/tool entry.
        self.assertIsNotNone(
            validate_mcp_tool_policy("other", "notifications", builtin_allowlist=allowlist)
        )
        # Unsafe verb, core tool, and reserved prefix remain blocked even if allowlisted.
        self.assertIsNotNone(
            validate_mcp_tool_policy("github", "delete_issue", builtin_allowlist=allowlist)
        )
        self.assertIsNotNone(
            validate_mcp_tool_policy("github", "terminal", builtin_allowlist=allowlist)
        )
        self.assertIsNotNone(
            validate_mcp_tool_policy("github", "waltz_status", builtin_allowlist=allowlist)
        )

    def test_extract_tool_error(self) -> None:
        self.assertIsNone(extract_tool_error({"ok": True, "result": []}))
        self.assertIn("INVALID_RESPONSE", extract_tool_error("not-a-dict") or "")
        self.assertEqual(
            extract_tool_error({"ok": False, "error": {"code": "POLICY_DENIED", "message": "no"}}),
            "POLICY_DENIED: no",
        )
        self.assertEqual(extract_tool_error({"ok": False}), "TOOL_ERROR")


if __name__ == "__main__":
    unittest.main()
