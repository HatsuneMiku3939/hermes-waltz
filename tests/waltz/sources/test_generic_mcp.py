"""Unit tests for GenericMcpSource, SourceRegistry MCP factory, and MCP validation."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from typing import Any

from waltz.kernel.models import RouteConfig
from waltz.sources.generic_mcp import GenericMcpSource
from waltz.sources.item_mapping import (
    MAX_ID_LENGTH,
    MAX_ITEMS_PER_POLL,
    MAX_SNIPPET_LENGTH,
    MAX_TITLE_LENGTH,
    FieldMapping,
)
from waltz.sources.registry import SourceRegistry
from waltz.sources.validation import (
    apply_route_update,
    validate_custom_sources,
    validate_source_configs,
    validate_sources,
)


class FakeClock:
    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or datetime(2026, 12, 19, 10, 0, 0, tzinfo=UTC)

    def now_utc(self) -> datetime:
        return self._now


class FakeMcpPort:
    def __init__(self, response: Any = None, *, exc: Exception | None = None) -> None:
        self.response = response if response is not None else {"ok": True, "result": []}
        self.exc = exc
        self.calls: list[tuple[str, str, dict[str, Any], str]] = []

    def call_readonly(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        self.calls.append((server, tool, arguments, call_id))
        if self.exc is not None:
            raise self.exc
        return self.response


class TestGenericMcpSource(unittest.TestCase):
    def test_polls_and_maps_github_notifications(self) -> None:
        port = FakeMcpPort(
            {
                "ok": True,
                "result": [
                    {
                        "id": "notif-1",
                        "subject": {"title": "Review PR #75"},
                        "updated_at": "2026-12-19T09:50:00Z",
                        "repository": {"full_name": "HatsuneMiku3939/hermes-waltz"},
                        "reason": "review_requested",
                    }
                ],
            }
        )
        source = GenericMcpSource(
            mcp_port=port,
            server="github",
            tool="list_notifications",
            name="github_notifications",
            params={"perPage": 20},
            field_mapping=FieldMapping(
                id_field="id",
                title_field="subject.title",
                timestamp_field="updated_at",
                snippet_field="repository.full_name",
            ),
            clock=FakeClock(),
        )
        items, err = source.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source, "github_notifications")
        self.assertEqual(items[0].item_id, "notif-1")
        self.assertEqual(items[0].kind, "mcp_item")
        self.assertEqual(items[0].metadata["title"], "Review PR #75")
        self.assertEqual(items[0].metadata["timestamp"], "2026-12-19T09:50:00Z")
        self.assertEqual(items[0].metadata["snippet"], "HatsuneMiku3939/hermes-waltz")
        self.assertEqual(len(port.calls), 1)
        self.assertEqual(port.calls[0][0], "github")
        self.assertEqual(port.calls[0][1], "list_notifications")
        self.assertEqual(port.calls[0][2], {"perPage": 20})

    def test_snapshot_hash_stable_and_changes_on_update(self) -> None:
        payload = {
            "ok": True,
            "result": [{"id": "n1", "title": "Initial", "updated_at": "2026-12-19T09:00:00Z"}],
        }
        port = FakeMcpPort(payload)
        source = GenericMcpSource(
            mcp_port=port,
            server="github",
            tool="list_notifications",
            name="gh",
            field_mapping=FieldMapping(timestamp_field="updated_at"),
            clock=FakeClock(),
        )
        items1, _ = source.poll()
        items2, _ = source.poll()
        self.assertEqual(items1[0].snapshot_hash, items2[0].snapshot_hash)

        port.response = {
            "ok": True,
            "result": [{"id": "n1", "title": "Updated", "updated_at": "2026-12-19T09:05:00Z"}],
        }
        items3, _ = source.poll()
        self.assertNotEqual(items1[0].snapshot_hash, items3[0].snapshot_hash)

    def test_enforces_untrusted_output_bounds(self) -> None:
        raw_items = [
            {
                "id": f"id-{i}-" + ("x" * 400),
                "title": "t" * 500,
                "snippet": "s" * 500,
                "updated_at": "2026-12-19T09:00:00Z",
            }
            for i in range(MAX_ITEMS_PER_POLL + 25)
        ]
        port = FakeMcpPort({"ok": True, "result": raw_items})
        source = GenericMcpSource(
            mcp_port=port,
            server="github",
            tool="list_notifications",
            name="gh",
            field_mapping=FieldMapping(snippet_field="snippet"),
            clock=FakeClock(),
        )
        items, err = source.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), MAX_ITEMS_PER_POLL)
        self.assertEqual(len(items[0].item_id), MAX_ID_LENGTH)
        self.assertEqual(len(items[0].metadata["title"]), MAX_TITLE_LENGTH)
        self.assertEqual(len(items[0].metadata["snippet"]), MAX_SNIPPET_LENGTH)

    def test_blocks_unsafe_tool_before_calling_port(self) -> None:
        port = FakeMcpPort()
        source = GenericMcpSource(
            mcp_port=port,
            server="github",
            tool="mark_all_notifications_read",
            name="gh",
            clock=FakeClock(),
        )
        items, err = source.poll()
        self.assertEqual(items, [])
        self.assertIn("WRITE_TOOL_BLOCKED", err or "")
        self.assertEqual(port.calls, [])

    def test_isolates_port_errors_and_exceptions(self) -> None:
        port_err = FakeMcpPort(
            {"ok": False, "error": {"code": "POLICY_DENIED", "message": "server not allowed"}}
        )
        source_err = GenericMcpSource(
            mcp_port=port_err,
            server="github",
            tool="list_notifications",
            name="gh",
            clock=FakeClock(),
        )
        items, err = source_err.poll()
        self.assertEqual(items, [])
        self.assertEqual(err, "POLICY_DENIED: server not allowed")

        port_boom = FakeMcpPort(exc=RuntimeError("connection reset"))
        source_boom = GenericMcpSource(
            mcp_port=port_boom,
            server="github",
            tool="list_notifications",
            name="gh",
            clock=FakeClock(),
        )
        items2, err2 = source_boom.poll()
        self.assertEqual(items2, [])
        self.assertIn("RuntimeError: connection reset", err2 or "")

    def test_registry_and_validation_for_mcp(self) -> None:
        registry = SourceRegistry()
        port = FakeMcpPort({"ok": True, "result": []})
        adapter = registry.build(
            {
                "type": "mcp",
                "name": "gh",
                "server": "github",
                "tool": "list_notifications",
            },
            mcp_port=port,
        )
        self.assertIsInstance(adapter, GenericMcpSource)

        with self.assertRaises(ValueError):
            registry.build({"type": "mcp", "name": "gh", "server": "github", "tool": "list_items"})

        with self.assertRaises(ValueError):
            validate_sources(["mcp"], registry.available_types())

        with self.assertRaises(ValueError):
            validate_source_configs({"mcp": {}}, registry.available_types())

        validated = validate_custom_sources(
            [
                {
                    "name": "github_notifications",
                    "kind": "mcp",
                    "server": "github",
                    "tool": "list_notifications",
                    "params": {"perPage": 10},
                }
            ]
        )
        self.assertEqual(validated[0]["kind"], "mcp")
        self.assertEqual(validated[0]["server"], "github")
        self.assertEqual(validated[0]["tool"], "list_notifications")

        with self.assertRaises(ValueError):
            validate_custom_sources([{"name": "gh", "kind": "mcp", "tool": "list_notifications"}])

        with self.assertRaises(ValueError):
            validate_custom_sources(
                [{"name": "gh", "kind": "mcp", "server": "github", "tool": "delete_issue"}]
            )

    def test_apply_route_update_preserves_mcp_and_plugin_custom_sources_across_partial_edits(
        self,
    ) -> None:
        registry = SourceRegistry()
        base = RouteConfig(
            route_id="personal",
            session_key="discord:1",
            sources=("gmail",),
            poll_interval_sec=600,
            daily_brief_time=None,
            timezone="UTC",
            settings={},
        )
        saved = apply_route_update(
            base,
            {
                "custom_sources": [
                    {
                        "name": "github_notifications",
                        "kind": "mcp",
                        "server": "github",
                        "tool": "list_notifications",
                        "params": {"perPage": 20},
                    },
                    {
                        "name": "tasks",
                        "kind": "plugin",
                        "tool": "custom_list_tasks",
                    },
                ]
            },
            registry.available_types(),
            merge_source_configs=True,
        )
        partial = apply_route_update(
            saved,
            {"poll_interval_sec": 300},
            registry.available_types(),
            merge_source_configs=True,
        )
        custom = partial.settings["custom_sources"]
        self.assertEqual(len(custom), 2)
        self.assertEqual(custom[0]["kind"], "mcp")
        self.assertEqual(custom[0]["server"], "github")
        self.assertEqual(custom[0]["tool"], "list_notifications")
        self.assertEqual(custom[1]["kind"], "plugin")
        self.assertEqual(custom[1]["tool"], "custom_list_tasks")


if __name__ == "__main__":
    unittest.main()
