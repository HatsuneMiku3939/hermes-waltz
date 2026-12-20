"""Offline unit tests for waltz.sources."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tests.waltz.sources._fakes import FakeClock, StubConnector
from waltz.sources import (
    GenericConnectorSource,
    SourceRegistry,
)
from waltz.sources.item_mapping import FieldMapping


class TestGenericConnectorSource(unittest.TestCase):
    def test_blocks_write_tools_before_calling_connector(self) -> None:
        conn = StubConnector({"response": {"data": {"items": []}}})
        for write_tool in (
            "connectors__gmail__SEND_EMAIL",
            "connectors__github__DELETE_ISSUE",
            "connectors__linear__CREATE_ISSUE",
            "connectors__notion__UPDATE_PAGE",
        ):
            src = GenericConnectorSource(conn, tool=write_tool, name="bad-src")
            items, err = src.poll()
            self.assertEqual(items, [])
            self.assertIsNotNone(err)
            assert err is not None
            self.assertIn("WRITE_TOOL_BLOCKED", err)
        self.assertEqual(conn.calls, [])

    def test_dotted_items_path_and_stable_hashing(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        issue_v1 = {
            "id": "ISS-42",
            "title": "Fix login timeout",
            "updated_at": "2026-12-14T08:00:00Z",
            "state": "open",
            "body": "B" * 300,
            "volatile_etag": "etag-1",
        }
        issue_v1_volatile = {**issue_v1, "volatile_etag": "etag-2", "views": 99}
        issue_v2 = {**issue_v1, "state": "closed"}

        conn1 = StubConnector({"response": {"data": {"issues": [issue_v1]}}})
        conn2 = StubConnector({"response": {"data": {"issues": [issue_v1_volatile]}}})
        conn3 = StubConnector({"response": {"data": {"issues": [issue_v2]}}})

        mapping = FieldMapping(
            items_path="data.issues",
            id_field="id",
            title_field="title",
            timestamp_field="updated_at",
            snippet_field="body",
        )
        items1, err1 = GenericConnectorSource(
            conn1,
            tool="connectors__github__LIST_ISSUES",
            name="github-issues",
            params={"owner": "acme", "repo": "app"},
            field_mapping=mapping,
            clock=clock,
        ).poll()
        items2, err2 = GenericConnectorSource(
            conn2,
            tool="connectors__github__LIST_ISSUES",
            name="github-issues",
            params={"owner": "acme", "repo": "app"},
            field_mapping=mapping,
            clock=clock,
        ).poll()
        items3, err3 = GenericConnectorSource(
            conn3,
            tool="connectors__github__LIST_ISSUES",
            name="github-issues",
            params={"owner": "acme", "repo": "app"},
            field_mapping=mapping,
            clock=clock,
        ).poll()

        self.assertIsNone(err1)
        self.assertIsNone(err2)
        self.assertIsNone(err3)
        self.assertEqual(len(items1), 1)
        self.assertEqual(items1[0].source, "github-issues")
        self.assertEqual(items1[0].item_id, "ISS-42")
        self.assertEqual(items1[0].metadata["title"], "Fix login timeout")
        self.assertEqual(items1[0].metadata["timestamp"], "2026-12-14T08:00:00Z")
        self.assertEqual(items1[0].metadata["status"], "open")
        self.assertEqual(len(items1[0].metadata["snippet"]), 200)
        self.assertEqual(items1[0].snapshot_hash, items2[0].snapshot_hash)
        self.assertNotEqual(items1[0].snapshot_hash, items3[0].snapshot_hash)
        self.assertEqual(conn1.calls[0][0], "connectors__github__LIST_ISSUES")
        self.assertEqual(conn1.calls[0][1], {"owner": "acme", "repo": "app"})

    def test_auto_discovers_common_items_key_and_title_fallbacks(self) -> None:
        conn = StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "results": [
                            {
                                "id": "rec-1",
                                "name": "Roadmap Q1",
                                "updatedAt": "2026-12-14T07:00:00Z",
                            }
                        ]
                    },
                }
            }
        )
        src = GenericConnectorSource(
            conn,
            tool="connectors__notion__SEARCH_PAGES",
            name="notion-pages",
        )
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].item_id, "rec-1")
        self.assertEqual(items[0].metadata["title"], "Roadmap Q1")
        self.assertEqual(items[0].metadata["timestamp"], "2026-12-14T07:00:00Z")

    def test_isolates_connector_exceptions(self) -> None:
        conn = StubConnector(error=RuntimeError("boom"))
        src = GenericConnectorSource(conn, tool="connectors__github__GET_NOTIFICATIONS", name="gh")
        items, err = src.poll()
        self.assertEqual(items, [])
        self.assertIsNotNone(err)
        assert err is not None
        self.assertIn("RuntimeError", err)

    def test_extracts_optional_thread_participants_and_due_fields(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            {
                "response": {
                    "data": {
                        "issues": [
                            {
                                "id": "LIN-10",
                                "title": "Ship milestone 2",
                                "updatedAt": "2026-12-16T08:30:00Z",
                                "meta": {
                                    "thread": "proj-alpha",
                                    "due": "2026-12-16T15:00:00Z",
                                },
                                "people": [
                                    {"email": "alice@example.com"},
                                    {"login": "bob-dev"},
                                    {"name": "Carol"},
                                    {"displayName": "Dave"},
                                    "ALICE@example.com",
                                ]
                                + [f"user{i}@example.com" for i in range(1, 18)],
                            },
                            {
                                "id": "LIN-11",
                                "title": "Single assignee string",
                                "updatedAt": "2026-12-16T08:35:00Z",
                                "meta": {"thread": "proj-beta"},
                                "people": "erin@example.com",
                            },
                        ]
                    }
                }
            }
        )
        registry = SourceRegistry()
        src = registry.build(
            {
                "type": "connector",
                "name": "linear-tasks",
                "tool": "connectors__linear__LIST_ISSUES",
                "items_path": "data.issues",
                "thread_field": "meta.thread",
                "participants_field": "people",
                "due_field": "meta.due",
            },
            connector=conn,
            clock=clock,
        )
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].metadata["thread_id"], "proj-alpha")
        self.assertEqual(items[0].metadata["due_at"], "2026-12-16T15:00:00Z")
        self.assertEqual(len(items[0].metadata["participants"]), 15)
        self.assertEqual(
            items[0].metadata["participants"][:4],
            ["alice@example.com", "bob-dev", "Carol", "Dave"],
        )
        self.assertEqual(items[1].metadata["thread_id"], "proj-beta")
        self.assertNotIn("due_at", items[1].metadata)
        self.assertEqual(items[1].metadata["participants"], ["erin@example.com"])

    def test_surfaces_hosted_connector_unsuccessful_error_dict(self) -> None:
        conn = StubConnector(
            {
                "response": {
                    "successful": False,
                    "error": "CONNECTION_REQUIRED: account disconnected",
                }
            }
        )
        src = GenericConnectorSource(
            conn,
            tool="connectors__github__GET_NOTIFICATIONS",
            name="gh",
        )
        items, err = src.poll()
        self.assertEqual(items, [])
        self.assertIsNotNone(err)
        assert err is not None
        self.assertIn("CONNECTION_REQUIRED", err)


if __name__ == "__main__":
    unittest.main()
