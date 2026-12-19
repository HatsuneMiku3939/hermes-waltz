"""Unit tests for pure-Python plugin tool policy enforcement."""

from __future__ import annotations

import unittest

from waltz.sources.plugin_port import validate_plugin_tool_policy


class TestValidatePluginToolPolicy(unittest.TestCase):
    def test_allows_valid_readonly_plugin_tools(self) -> None:
        for tool in (
            "mobile_reminders_list",
            "custom_fetch_tasks",
            "notesSearch",
            "calendar.get_items",
        ):
            with self.subTest(tool=tool):
                self.assertIsNone(validate_plugin_tool_policy(tool))

    def test_blocks_mcp_prefix_on_plugin_path(self) -> None:
        err = validate_plugin_tool_policy("mcp_github_list_notifications")
        self.assertIsNotNone(err)
        self.assertEqual(err["error"]["code"], "POLICY_DENIED")

    def test_blocks_waltz_connectors_and_core_tools(self) -> None:
        for tool in (
            "waltz_configure",
            "connectors__gmail__FETCH_EMAILS",
            "terminal",
            "write_file",
            "patch",
            "execute_code",
            "delegate_task",
            "memory",
            "cronjob_manage",
            "read_file",
            "search_files",
        ):
            with self.subTest(tool=tool):
                err = validate_plugin_tool_policy(tool)
                self.assertIsNotNone(err)
                self.assertEqual(err["error"]["code"], "POLICY_DENIED")

    def test_blocks_write_verbs_and_missing_read_verb(self) -> None:
        for tool in (
            "mobile_calendar_events",
            "custom_create_item",
            "pluginUpdateRecord",
            "plugin-run-list",
            "mark_read_items",
        ):
            with self.subTest(tool=tool):
                err = validate_plugin_tool_policy(tool)
                self.assertIsNotNone(err)
                self.assertEqual(err["error"]["code"], "WRITE_TOOL_BLOCKED")

    def test_builtin_allowlist_permits_first_class_noun_tools_only(self) -> None:
        allowlist = frozenset({"mobile_calendar_events", "mcp_github_list_notifications"})
        self.assertIsNone(
            validate_plugin_tool_policy("mobile_calendar_events", builtin_allowlist=allowlist)
        )
        # Reserved prefix remains blocked even if listed in builtin_allowlist.
        self.assertIsNotNone(
            validate_plugin_tool_policy(
                "mcp_github_list_notifications",
                builtin_allowlist=allowlist,
            )
        )


if __name__ == "__main__":
    unittest.main()
