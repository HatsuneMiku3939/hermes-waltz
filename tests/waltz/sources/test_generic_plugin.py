"""Unit tests for GenericPluginSource, SourceRegistry plugin factory, and plugin validation."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from typing import Any

from waltz.sources.generic_plugin import GenericPluginSource
from waltz.sources.item_mapping import FieldMapping
from waltz.sources.registry import SourceRegistry
from waltz.sources.validation import (
    validate_custom_sources,
    validate_source_configs,
    validate_sources,
)


class FakeClock:
    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or datetime(2026, 12, 19, 10, 0, 0, tzinfo=UTC)

    def now_utc(self) -> datetime:
        return self._now


class FakePluginPort:
    def __init__(self, response: Any = None, *, exc: Exception | None = None) -> None:
        self.response = response if response is not None else {"ok": True, "result": []}
        self.exc = exc
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    def call_readonly(
        self,
        tool: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        self.calls.append((tool, arguments, call_id))
        if self.exc is not None:
            raise self.exc
        return self.response


class TestGenericPluginSource(unittest.TestCase):
    def test_polls_and_maps_plugin_items(self) -> None:
        port = FakePluginPort(
            {
                "items": [
                    {
                        "id": "task-1",
                        "title": "Pay utility bill",
                        "updated": "2026-12-19T08:00:00Z",
                        "notes": "Due Friday",
                    }
                ]
            }
        )
        source = GenericPluginSource(
            plugin_port=port,
            tool="custom_list_tasks",
            name="custom_tasks",
            params={"limit": 10},
            field_mapping=FieldMapping(items_path="items", snippet_field="notes"),
            clock=FakeClock(),
        )
        items, err = source.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source, "custom_tasks")
        self.assertEqual(items[0].item_id, "task-1")
        self.assertEqual(items[0].kind, "plugin_item")
        self.assertEqual(items[0].metadata["title"], "Pay utility bill")
        self.assertEqual(items[0].metadata["snippet"], "Due Friday")
        self.assertEqual(len(port.calls), 1)
        self.assertEqual(port.calls[0][0], "custom_list_tasks")

    def test_blocks_mcp_prefix_and_write_tools_before_calling_port(self) -> None:
        port = FakePluginPort()
        for bad_tool in ("mcp_github_list_notifications", "custom_delete_task", "terminal"):
            with self.subTest(bad_tool=bad_tool):
                source = GenericPluginSource(
                    plugin_port=port,
                    tool=bad_tool,
                    name="bad",
                    clock=FakeClock(),
                )
                items, err = source.poll()
                self.assertEqual(items, [])
                self.assertIsNotNone(err)
        self.assertEqual(port.calls, [])

    def test_registry_and_validation_for_plugin_and_default_connector_kind(self) -> None:
        registry = SourceRegistry()
        port = FakePluginPort({"items": []})
        adapter = registry.build(
            {"type": "plugin", "name": "tasks", "tool": "custom_list_tasks"},
            plugin_port=port,
        )
        self.assertIsInstance(adapter, GenericPluginSource)

        with self.assertRaises(ValueError):
            registry.build({"type": "plugin", "name": "tasks", "tool": "custom_list_tasks"})

        with self.assertRaises(ValueError):
            validate_sources(["plugin"], registry.available_types())

        with self.assertRaises(ValueError):
            validate_source_configs({"plugin": {}}, registry.available_types())

        validated = validate_custom_sources(
            [
                {"name": "legacy_conn", "tool": "connectors__linear__LIST_ISSUES"},
                {"name": "tasks", "kind": "plugin", "tool": "custom_list_tasks"},
            ]
        )
        self.assertEqual(validated[0]["kind"], "connector")
        self.assertEqual(validated[1]["kind"], "plugin")

        with self.assertRaises(ValueError):
            validate_custom_sources([{"name": "bad_kind", "kind": "shell", "tool": "list_items"}])

        with self.assertRaises(ValueError):
            validate_custom_sources(
                [{"name": "bypass", "kind": "plugin", "tool": "mcp_github_list_notifications"}]
            )

    def test_unwraps_result_envelope_and_isolates_errors_and_exceptions(self) -> None:
        list_port = FakePluginPort(
            {
                "ok": True,
                "result": [
                    {"id": "p-1", "title": "Wrapped list item", "updated": "2026-12-19T09:00:00Z"}
                ],
            }
        )
        source = GenericPluginSource(
            plugin_port=list_port,
            tool="custom_list_tasks",
            name="wrapped_tasks",
            clock=FakeClock(),
        )
        items, err = source.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["p-1"])

        err_port = FakePluginPort(
            {"ok": False, "error": {"code": "BACKEND_DOWN", "message": "503"}}
        )
        err_source = GenericPluginSource(
            plugin_port=err_port,
            tool="custom_list_tasks",
            name="err_tasks",
            clock=FakeClock(),
        )
        err_items, err_msg = err_source.poll()
        self.assertEqual(err_items, [])
        self.assertIsNotNone(err_msg)
        assert err_msg is not None
        self.assertIn("BACKEND_DOWN", err_msg)

        exc_port = FakePluginPort(exc=RuntimeError("plugin crashed"))
        exc_source = GenericPluginSource(
            plugin_port=exc_port,
            tool="custom_list_tasks",
            name="exc_tasks",
            clock=FakeClock(),
        )
        exc_items, exc_msg = exc_source.poll()
        self.assertEqual(exc_items, [])
        self.assertIsNotNone(exc_msg)
        assert exc_msg is not None
        self.assertIn("RuntimeError", exc_msg)


if __name__ == "__main__":
    unittest.main()
