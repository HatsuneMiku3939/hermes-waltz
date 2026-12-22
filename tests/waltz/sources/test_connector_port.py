"""Offline unit tests for waltz.sources."""

from __future__ import annotations

import unittest

from waltz.sources import (
    READONLY_CONNECTOR_ALLOWLIST,
    enforce_generic_readonly,
    enforce_readonly_allowlist,
    is_readonly_connector_tool,
    normalize_connector_tool_name,
)


class TestConnectorPortHelpers(unittest.TestCase):
    def test_normalize_connector_tool_name_strips_redundant_prefix(self) -> None:
        self.assertEqual(
            normalize_connector_tool_name("gmail", "GMAIL_FETCH_EMAILS"),
            "connectors__gmail__FETCH_EMAILS",
        )
        self.assertEqual(
            normalize_connector_tool_name("gmail", "FETCH_EMAILS"),
            "connectors__gmail__FETCH_EMAILS",
        )
        self.assertEqual(
            normalize_connector_tool_name("googlecalendar", "GOOGLECALENDAR_EVENTS_LIST"),
            "connectors__googlecalendar__EVENTS_LIST",
        )
        self.assertEqual(
            normalize_connector_tool_name("gmail", "connectors__gmail__GMAIL_FETCH_EMAILS"),
            "connectors__gmail__FETCH_EMAILS",
        )

    def test_normalize_connector_tool_name_rejects_empty_inputs(self) -> None:
        with self.assertRaises(ValueError):
            normalize_connector_tool_name("", "FETCH_EMAILS")
        with self.assertRaises(ValueError):
            normalize_connector_tool_name("gmail", "   ")
        with self.assertRaises(ValueError):
            normalize_connector_tool_name("gmail", "GMAIL_")

    def test_enforce_readonly_allowlist_allows_readonly_and_blocks_writes(self) -> None:
        """[SRC-AC-005] Built-in connectors enforce the read-only allowlist before dispatch."""
        for tool in READONLY_CONNECTOR_ALLOWLIST:
            self.assertIsNone(enforce_readonly_allowlist(tool))

        denied_send = enforce_readonly_allowlist("connectors__gmail__SEND_EMAIL")
        self.assertIsNotNone(denied_send)
        assert denied_send is not None
        self.assertEqual(denied_send["error"]["code"], "POLICY_DENIED")

        denied_create = enforce_readonly_allowlist("connectors__googlecalendar__CREATE_EVENT")
        self.assertIsNotNone(denied_create)
        assert denied_create is not None
        self.assertEqual(denied_create["error"]["code"], "POLICY_DENIED")

    def test_generic_readonly_enforcement_allows_reads_and_blocks_writes(self) -> None:
        allowed_tools = [
            "connectors__github__LIST_ISSUES",
            "connectors__linear__SEARCH_ISSUES",
            "connectors__notion__GET_PAGE",
            "connectors__gmail__FETCH_EMAILS",
            "connectors__googlecalendar__EVENTS_LIST",
            "connectors__slack__READ_MESSAGES",
            "connectors__jira__QUERY_ISSUES",
        ]
        for tool in allowed_tools:
            self.assertTrue(is_readonly_connector_tool(tool), f"Expected readonly: {tool}")
            self.assertIsNone(enforce_generic_readonly(tool))

        blocked_tools = [
            "connectors__gmail__SEND_EMAIL",
            "connectors__github__DELETE_ISSUE",
            "connectors__googlecalendar__CREATE_EVENT",
            "connectors__linear__UPDATE_ISSUE",
            "connectors__slack__POST_MESSAGE",
            "connectors__jira__GET_AND_UPDATE_ISSUE",
            "connectors__gmail__CREATE_DRAFT",
            "connectors__github__MERGE_PULL_REQUEST",
            "connectors__unknown__FOO_BAR",
            "not_a_connector_tool",
            "connectors__onlytwo",
            "",
        ]
        for tool in blocked_tools:
            self.assertFalse(is_readonly_connector_tool(tool), f"Expected blocked: {tool}")
            denied = enforce_generic_readonly(tool)
            self.assertIsNotNone(denied)
            assert denied is not None
            self.assertFalse(denied["ok"])
            self.assertEqual(denied["error"]["code"], "WRITE_TOOL_BLOCKED")


if __name__ == "__main__":
    unittest.main()
