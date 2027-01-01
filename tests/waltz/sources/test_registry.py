"""Offline unit tests for waltz.sources."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from typing import Any

from tests.waltz.sources._fakes import FakeClock, StubConnector
from waltz.kernel.models import (
    InboxItem,
    compute_snapshot_hash,
)
from waltz.sources import (
    GenericConnectorSource,
    GenericMcpSource,
    GenericPluginSource,
    GmailSource,
    GoogleCalendarSource,
    GoogleTasksSource,
    LinearSource,
    NotionSource,
    SourceRegistry,
)


class TestSourceRegistry(unittest.TestCase):
    def test_empty_source_list_is_valid(self) -> None:
        registry = SourceRegistry()
        self.assertEqual(
            registry.available_types(),
            (
                "connector",
                "gmail",
                "googlecalendar",
                "googletasks",
                "linear",
                "mcp",
                "notion",
                "phone_calendar",
                "phone_reminders",
                "plugin",
            ),
        )
        self.assertEqual(registry.build_many([]), [])

    def test_builds_builtin_sources_from_string_and_dict_specs(self) -> None:
        registry = SourceRegistry()
        conn = StubConnector()
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))

        sources = registry.build_many(
            [
                "googlecalendar",
                {"type": "gmail", "name": "work-mail", "query": "is:unread", "max_results": 5},
                {"type": "googletasks", "due_lookahead_days": 7, "tasklist_filter": ["Work"]},
                {"type": "linear", "assignee_id": "me", "project_id": "proj-1"},
                {
                    "type": "notion",
                    "database_ids": ["260beeb057b480dfacc9c3620f730dee"],
                    "status_property": "Status",
                },
            ],
            connector=conn,
            clock=clock,
        )
        self.assertEqual(
            [s.name for s in sources],
            ["googlecalendar", "work-mail", "googletasks", "linear", "notion"],
        )
        self.assertIsInstance(sources[0], GoogleCalendarSource)
        self.assertIsInstance(sources[1], GmailSource)
        self.assertIsInstance(sources[2], GoogleTasksSource)
        self.assertIsInstance(sources[3], LinearSource)
        self.assertIsInstance(sources[4], NotionSource)

    def test_raises_clear_errors_for_missing_connector_or_unknown_type(self) -> None:
        registry = SourceRegistry()
        for source_name, spec in (
            ("googlecalendar", "googlecalendar"),
            ("gmail", {"type": "gmail"}),
            ("googletasks", "googletasks"),
            ("linear", "linear"),
            ("notion", "notion"),
        ):
            with self.subTest(source=source_name):
                with self.assertRaises(ValueError) as ctx:
                    registry.build(spec)
                self.assertIn(f"Source '{source_name}'", str(ctx.exception))
                self.assertIn("ConnectorPort", str(ctx.exception))

        with self.assertRaises(ValueError) as ctx_unknown:
            registry.build("nonexistent")
        self.assertIn("Unknown source type", str(ctx_unknown.exception))

    def test_hosted_builders_normalize_extra_params_and_connector_alias(self) -> None:
        registry = SourceRegistry()
        conn = StubConnector()
        hosted_sources = (
            ("gmail", GmailSource),
            ("googlecalendar", GoogleCalendarSource),
            ("googletasks", GoogleTasksSource),
            ("linear", LinearSource),
            ("notion", NotionSource),
        )

        for source_name, expected_cls in hosted_sources:
            with self.subTest(source=source_name, case="dict_extra_params_and_string_alias"):
                caller_extra = {"region": "us", "limit": 5}
                adapter = registry.build(
                    {
                        "type": source_name,
                        "extra_params": caller_extra,
                        "connector_alias": "work",
                    },
                    connector=conn,
                )
                self.assertIsInstance(adapter, expected_cls)
                assert isinstance(adapter, expected_cls)
                caller_extra["mutated"] = True
                self.assertEqual(adapter._extra_params, {"region": "us", "limit": 5})
                self.assertEqual(adapter._connector_alias, "work")

            with self.subTest(source=source_name, case="non_dict_extra_params_and_non_str_alias"):
                adapter = registry.build(
                    {
                        "type": source_name,
                        "extra_params": "not-a-dict",
                        "connector_alias": 123,
                    },
                    connector=conn,
                )
                self.assertIsInstance(adapter, expected_cls)
                assert isinstance(adapter, expected_cls)
                self.assertEqual(adapter._extra_params, {})
                self.assertIsNone(adapter._connector_alias)

            with self.subTest(source=source_name, case="omitted_extra_params_and_alias"):
                adapter = registry.build({"type": source_name}, connector=conn)
                self.assertIsInstance(adapter, expected_cls)
                assert isinstance(adapter, expected_cls)
                self.assertEqual(adapter._extra_params, {})
                self.assertIsNone(adapter._connector_alias)

    def test_supports_registering_custom_source_adapter(self) -> None:
        class CustomWebhookSource:
            def __init__(self, name: str, tag: str) -> None:
                self.name = name
                self.tag = tag

            def poll(self) -> tuple[list[InboxItem], str | None]:
                return [
                    InboxItem(
                        source=self.name,
                        item_id="hook-1",
                        kind="webhook_event",
                        snapshot_hash=compute_snapshot_hash({"id": "hook-1", "tag": self.tag}),
                        metadata={"tag": self.tag},
                    )
                ], None

        registry = SourceRegistry()
        registry.register(
            "webhook",
            lambda cfg, _conn, _clock: CustomWebhookSource(
                name=str(cfg.get("name", "webhook")),
                tag=str(cfg.get("tag", "default")),
            ),
        )
        self.assertIn("webhook", registry.available_types())

        adapter = registry.build({"type": "webhook", "name": "ci-hooks", "tag": "deploy"})
        items, err = adapter.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source, "ci-hooks")
        self.assertEqual(items[0].metadata["tag"], "deploy")

    def test_builds_custom_connector_mcp_and_plugin_sources_and_validates_fields(self) -> None:
        class StubMcpPort:
            def call_readonly(
                self,
                server: str,
                tool: str,
                arguments: dict[str, Any],
                call_id: str,
            ) -> dict[str, Any]:
                del server, tool, arguments, call_id
                return {"ok": True, "result": []}

        class StubPluginPort:
            def call_readonly(
                self,
                tool: str,
                arguments: dict[str, Any],
                call_id: str,
            ) -> dict[str, Any]:
                del tool, arguments, call_id
                return {"ok": True, "result": []}

        registry = SourceRegistry()
        conn = StubConnector()
        mcp_port = StubMcpPort()
        plugin_port = StubPluginPort()

        conn_src = registry.build(
            {
                "type": "connector",
                "name": " linear ",
                "tool": " connectors__linear__LINEAR_LIST_ISSUES ",
                "params": {"limit": 5},
                "items_path": "data.nodes",
                "id_field": "key",
                "title_field": "summary",
            },
            connector=conn,
        )
        self.assertIsInstance(conn_src, GenericConnectorSource)
        self.assertEqual(conn_src.name, "linear")

        mcp_src = registry.build(
            {
                "type": "mcp",
                "name": " gh-prs ",
                "server": " github ",
                "tool": " list_pull_requests ",
                "items_path": "items",
            },
            mcp_port=mcp_port,
        )
        self.assertIsInstance(mcp_src, GenericMcpSource)
        self.assertEqual(mcp_src.name, "gh-prs")

        plugin_src = registry.build(
            {
                "type": "plugin",
                "name": " feed ",
                "tool": " feed_list_items ",
                "due_field": "due_at",
            },
            plugin_port=plugin_port,
        )
        self.assertIsInstance(plugin_src, GenericPluginSource)
        self.assertEqual(plugin_src.name, "feed")

        with self.assertRaisesRegex(ValueError, "ConnectorPort"):
            registry.build({"type": "connector", "name": "x", "tool": "t"})
        with self.assertRaisesRegex(ValueError, "non-empty 'tool'"):
            registry.build({"type": "connector", "name": "x", "tool": "  "}, connector=conn)
        with self.assertRaisesRegex(ValueError, "non-empty 'name'"):
            registry.build({"type": "connector", "name": "", "tool": "t"}, connector=conn)
        with self.assertRaisesRegex(ValueError, "McpToolPort"):
            registry.build({"type": "mcp", "server": "s", "name": "x", "tool": "t"})
        with self.assertRaisesRegex(ValueError, "non-empty 'server'"):
            registry.build(
                {"type": "mcp", "server": " ", "name": "x", "tool": "t"}, mcp_port=mcp_port
            )
        with self.assertRaisesRegex(ValueError, "PluginToolPort"):
            registry.build({"type": "plugin", "name": "x", "tool": "t"})

    def test_build_and_build_many_propagate_max_snippet_length_and_preserve_3arg_factories(
        self,
    ) -> None:
        long_text = "S" * 900

        class MultiStubConnector(StubConnector):
            def call_readonly(
                self, tool: str, arguments: dict[str, Any], call_id: str
            ) -> dict[str, Any]:
                del arguments, call_id
                if "gmail" in tool:
                    return {
                        "response": {
                            "successful": True,
                            "data": {"messages": [{"id": "m1", "preview": long_text}]},
                        }
                    }
                if "googletasks" in tool:
                    return {
                        "response": {
                            "successful": True,
                            "data": {
                                "tasks": [{"id": "t1", "tasklist_id": "tl1", "notes": long_text}]
                            },
                        }
                    }
                if "linear" in tool:
                    return {
                        "response": {
                            "successful": True,
                            "data": {"issues": [{"id": "l1", "description": long_text}]},
                        }
                    }
                if "notion" in tool:
                    return {
                        "response": {
                            "successful": True,
                            "data": {
                                "results": [
                                    {
                                        "id": "p1",
                                        "properties": {
                                            "Notes": {
                                                "type": "rich_text",
                                                "rich_text": [{"plain_text": long_text}],
                                            }
                                        },
                                    }
                                ]
                            },
                        }
                    }
                return {
                    "response": {
                        "successful": True,
                        "data": {"items": [{"id": "c1", "body": long_text}]},
                    }
                }

        class StubMcpPort:
            def call_readonly(
                self, server: str, tool: str, arguments: dict[str, Any], call_id: str
            ) -> dict[str, Any]:
                del server, tool, arguments, call_id
                return {"ok": True, "result": {"items": [{"id": "mcp1", "body": long_text}]}}

        class StubPluginPort:
            def call_readonly(
                self, tool: str, arguments: dict[str, Any], call_id: str
            ) -> dict[str, Any]:
                del arguments, call_id
                if tool == "mobile_reminders_list":
                    return {
                        "status": "succeeded",
                        "reminders": [{"id": "r1", "title": "Rem", "notes": long_text}],
                    }
                if tool == "mobile_calendar_events":
                    return {
                        "status": "succeeded",
                        "events": [{"id": "e1", "summary": "Cal", "notes": long_text}],
                    }
                return {"ok": True, "result": {"items": [{"id": "plg1", "body": long_text}]}}

        registry = SourceRegistry()
        conn = MultiStubConnector()
        mcp_port = StubMcpPort()
        plugin_port = StubPluginPort()

        specs: list[Any] = [
            "gmail",
            "googletasks",
            {"type": "linear", "assignee_id": ""},
            {"type": "notion", "database_ids": ["260beeb057b480dfacc9c3620f730dee"]},
            "phone_reminders",
            "phone_calendar",
            {
                "type": "connector",
                "name": "csrc",
                "tool": "connectors__github__LIST_ISSUES",
                "snippet_field": "body",
            },
            {
                "type": "mcp",
                "name": "msrc",
                "server": "github",
                "tool": "list_issues",
                "snippet_field": "body",
            },
            {
                "type": "plugin",
                "name": "psrc",
                "tool": "feed_list_items",
                "snippet_field": "body",
            },
        ]

        for cap in (200, 800):
            adapters = registry.build_many(
                specs,
                connector=conn,
                mcp_port=mcp_port,
                plugin_port=plugin_port,
                max_snippet_length=cap,
            )
            for adapter in adapters:
                items, err = adapter.poll()
                self.assertIsNone(err, msg=f"{adapter.name} failed: {err}")
                self.assertEqual(len(items), 1)
                self.assertEqual(
                    len(items[0].metadata["snippet"]),
                    cap,
                    msg=f"{adapter.name} did not honor max_snippet_length={cap}",
                )

        # 3-arg custom factory remains compatible and receives max_snippet_length via config dict.
        seen_cfg: dict[str, Any] = {}

        class DummySrc:
            name = "custom3"

            def poll(self) -> tuple[list[InboxItem], str | None]:
                return [], None

        def custom_factory(cfg: dict[str, Any], _conn: Any, _clock: Any) -> DummySrc:
            seen_cfg.update(cfg)
            return DummySrc()

        registry.register("custom3", custom_factory)
        registry.build("custom3", max_snippet_length=800)
        self.assertEqual(seen_cfg.get("max_snippet_length"), 800)

    def test_build_max_snippet_length_overrides_stale_none_or_oversized_spec_value(self) -> None:
        registry = SourceRegistry()
        long_text = "S" * 1200

        class LongGmailConnector(StubConnector):
            def call_readonly(
                self, tool: str, arguments: dict[str, Any], call_id: str
            ) -> dict[str, Any]:
                del tool, arguments, call_id
                return {
                    "response": {
                        "successful": True,
                        "data": {"messages": [{"id": "m1", "preview": long_text}]},
                    }
                }

        conn = LongGmailConnector()
        for stale_value in (None, 5_000_000):
            with self.subTest(stale_value=stale_value):
                spec: dict[str, Any] = {"type": "gmail", "max_snippet_length": stale_value}
                adapter = registry.build(spec, connector=conn, max_snippet_length=800)
                items, err = adapter.poll()
                self.assertIsNone(err)
                self.assertEqual(len(items), 1)
                self.assertEqual(len(items[0].metadata["snippet"]), 800)
                # Caller spec dict must not be mutated.
                self.assertEqual(spec["max_snippet_length"], stale_value)


if __name__ == "__main__":
    unittest.main()
