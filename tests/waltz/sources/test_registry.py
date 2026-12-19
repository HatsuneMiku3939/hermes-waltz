"""Offline unit tests for waltz.sources."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tests.waltz.sources._fakes import FakeClock, StubConnector
from waltz.kernel.models import (
    InboxItem,
    compute_snapshot_hash,
)
from waltz.sources import (
    GmailSource,
    GoogleCalendarSource,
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
                "mcp",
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
            ],
            connector=conn,
            clock=clock,
        )
        self.assertEqual([s.name for s in sources], ["googlecalendar", "work-mail"])
        self.assertIsInstance(sources[0], GoogleCalendarSource)
        self.assertIsInstance(sources[1], GmailSource)

    def test_raises_clear_errors_for_missing_connector_or_unknown_type(self) -> None:
        registry = SourceRegistry()
        with self.assertRaises(ValueError) as ctx_cal:
            registry.build("googlecalendar")
        self.assertIn("ConnectorPort", str(ctx_cal.exception))

        with self.assertRaises(ValueError) as ctx_gmail:
            registry.build({"type": "gmail"})
        self.assertIn("ConnectorPort", str(ctx_gmail.exception))

        with self.assertRaises(ValueError) as ctx_unknown:
            registry.build("nonexistent")
        self.assertIn("Unknown source type", str(ctx_unknown.exception))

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


if __name__ == "__main__":
    unittest.main()
