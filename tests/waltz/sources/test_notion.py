"""Offline unit tests for waltz.sources.notion."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tests.waltz.sources._fakes import FakeClock, StubConnector
from waltz.sources.connector_port import READONLY_CONNECTOR_ALLOWLIST
from waltz.sources.notion import (
    MAX_SNIPPET_LENGTH,
    NOTION_FETCH_ROW_TOOL,
    NOTION_QUERY_DATABASE_TOOL,
    NotionSource,
    normalize_notion_database_id,
)

DB_A_COMPACT = "260beeb057b480dfacc9c3620f730dee"
DB_A_UUID = "260beeb0-57b4-80df-acc9-c3620f730dee"
DB_B_UUID = "11111111-2222-3333-4444-555555555555"


class TestNotionSource(unittest.TestCase):
    def test_tools_are_in_readonly_allowlist(self) -> None:
        self.assertIn(NOTION_QUERY_DATABASE_TOOL, READONLY_CONNECTOR_ALLOWLIST)
        self.assertIn(NOTION_FETCH_ROW_TOOL, READONLY_CONNECTOR_ALLOWLIST)

    def test_normalize_notion_database_id_handles_urls_compact_and_invalid(self) -> None:
        self.assertEqual(normalize_notion_database_id(DB_A_COMPACT), DB_A_UUID)
        self.assertEqual(normalize_notion_database_id(DB_A_UUID.upper()), DB_A_UUID)
        self.assertEqual(
            normalize_notion_database_id(
                f"https://www.notion.so/workspace/Tasks-{DB_A_COMPACT}?v=1234567890abcdef#top"
            ),
            DB_A_UUID,
        )
        for bad in (
            "",
            "   ",
            "not-a-uuid",
            "https://notion.so/short-1234",
            f"{DB_A_COMPACT}0",
            f"{DB_A_UUID}a",
        ):
            with self.assertRaises(ValueError):
                normalize_notion_database_id(bad)

    def test_poll_requires_database_ids(self) -> None:
        conn = StubConnector()
        src = NotionSource(connector=conn, database_ids=[])
        items, err = src.poll()
        self.assertEqual(items, [])
        self.assertIn("CONFIGURATION_ERROR", err or "")
        self.assertEqual(conn.calls, [])

    def test_poll_normalizes_properties_auto_title_and_keeps_stable_hash(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        long_note = "X" * (MAX_SNIPPET_LENGTH + 40)
        page_payload = {
            "response": {
                "data": {
                    "results": [
                        {
                            "id": "page-1",
                            "last_edited_time": "2026-12-20T08:00:00.000Z",
                            "created_time": "2026-12-19T12:00:00.000Z",
                            "archived": False,
                            "url": "https://www.notion.so/page-1",
                            "properties": {
                                "Name": {
                                    "type": "title",
                                    "title": [{"plain_text": "Launch M4"}],
                                },
                                "Status": {
                                    "type": "status",
                                    "status": {"name": "In Progress"},
                                },
                                "Due Date": {
                                    "type": "date",
                                    "date": {"start": "2026-12-24"},
                                },
                                "Notes": {
                                    "type": "rich_text",
                                    "rich_text": [{"plain_text": long_note}],
                                },
                            },
                        }
                    ],
                    "has_more": False,
                    "next_cursor": None,
                }
            }
        }
        conn = StubConnector(page_payload)
        src = NotionSource(
            connector=conn,
            clock=clock,
            database_ids=[f"https://www.notion.so/team/Board-{DB_A_COMPACT}?v=abc"],
            status_property="Status",
            due_property="Due Date",
            filter_spec={"property": "Status", "status": {"does_not_equal": "Done"}},
        )
        items1, err1 = src.poll()
        items2, err2 = src.poll()

        self.assertIsNone(err1)
        self.assertIsNone(err2)
        self.assertFalse(src.last_poll_truncated)
        self.assertEqual(len(items1), 1)
        item = items1[0]
        self.assertEqual(item.item_id, "page-1")
        self.assertEqual(item.kind, "notion_db_item")
        self.assertEqual(item.metadata["database_id"], DB_A_UUID)
        self.assertEqual(item.metadata["title"], "Launch M4")
        self.assertEqual(item.metadata["status"], "In Progress")
        self.assertEqual(item.metadata["due_at"], "2026-12-24")
        self.assertEqual(item.metadata["timestamp"], "2026-12-20T08:00:00.000Z")
        self.assertEqual(len(item.metadata["snippet"]), MAX_SNIPPET_LENGTH)
        self.assertEqual(items1[0].snapshot_hash, items2[0].snapshot_hash)

        tool, args, _ = conn.calls[0]
        self.assertEqual(tool, NOTION_QUERY_DATABASE_TOOL)
        self.assertEqual(args["database_id"], DB_A_UUID)
        self.assertEqual(
            args["sorts"], [{"timestamp": "last_edited_time", "direction": "descending"}]
        )
        self.assertIn("filter", args)

    def test_poll_multi_db_partial_failure_sets_truncated_and_continues(self) -> None:
        conn = StubConnector(
            responses=[
                {"error": {"code": "FORBIDDEN", "message": "db A inaccessible"}},
                {
                    "response": {
                        "data": {
                            "results": [
                                {
                                    "id": "page-b1",
                                    "last_edited_time": "2026-12-20T08:10:00Z",
                                    "properties": {
                                        "Title": {
                                            "type": "title",
                                            "title": [{"plain_text": "From DB B"}],
                                        }
                                    },
                                }
                            ],
                            "has_more": False,
                            "next_cursor": None,
                        }
                    }
                },
            ]
        )
        src = NotionSource(connector=conn, database_ids=[DB_A_UUID, DB_B_UUID])
        items, err = src.poll()
        self.assertEqual([i.item_id for i in items], ["page-b1"])
        self.assertIsNotNone(err)
        self.assertIn(DB_A_UUID, err or "")
        self.assertTrue(src.last_poll_truncated)

    def test_poll_paginates_and_guards_repeated_cursor(self) -> None:
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "data": {
                            "results": [{"id": "p1", "properties": {}}],
                            "has_more": True,
                            "next_cursor": "cur-1",
                        }
                    }
                },
                {
                    "response": {
                        "data": {
                            "results": [{"id": "p2", "properties": {}}],
                            "has_more": True,
                            "next_cursor": "cur-1",
                        }
                    }
                },
            ]
        )
        src = NotionSource(connector=conn, database_ids=[DB_A_UUID], max_pages_per_db=3)
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["p1", "p2"])
        self.assertFalse(src.last_poll_truncated)
        self.assertEqual(conn.calls[1][1]["start_cursor"], "cur-1")

    def test_refetch_items_handles_active_archived_404_and_transient(self) -> None:
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "data": {
                            "page": {
                                "id": "p-live",
                                "parent": {"database_id": DB_A_UUID},
                                "last_edited_time": "2026-12-20T10:00:00Z",
                                "properties": {
                                    "Status": {"type": "select", "select": {"name": "Done"}}
                                },
                            }
                        }
                    }
                },
                {
                    "response": {
                        "data": {
                            "page": {
                                "id": "p-trash",
                                "in_trash": True,
                                "last_edited_time": "2026-12-20T10:05:00Z",
                                "properties": {},
                            }
                        }
                    }
                },
                {"error": {"code": 404, "message": "Not Found"}},
                RuntimeError("503 unavailable"),
            ]
        )
        src = NotionSource(connector=conn, database_ids=[DB_A_UUID], status_property="Status")
        res = src.refetch_items(["p-live", "p-trash", "p-404", "p-503"])

        self.assertEqual(conn.calls[0][0], NOTION_FETCH_ROW_TOOL)
        self.assertEqual([i.item_id for i in res.items], ["p-live", "p-trash"])
        self.assertEqual(res.items[0].metadata["status"], "Done")
        self.assertEqual(res.items[1].metadata["status"], "archived")
        self.assertEqual(res.deleted_ids, ["p-404"])
        self.assertEqual(res.failed_ids, ["p-503"])
        self.assertIn("503", res.error or "")

    def test_poll_truncates_at_max_pages_and_extracts_checkbox_and_select_variants(self) -> None:
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "data": {
                            "results": [
                                {
                                    "id": "p1",
                                    "archived": True,
                                    "properties": {
                                        "CustomTitle": {
                                            "type": "title",
                                            "title": [{"plain_text": "Explicit"}],
                                        },
                                        "Done": {"type": "checkbox", "checkbox": True},
                                        "Tags": {
                                            "type": "multi_select",
                                            "multi_select": [{"name": "Ops"}, {"name": "P1"}],
                                        },
                                    },
                                }
                            ],
                            "has_more": True,
                            "next_cursor": "cur-next",
                        }
                    }
                }
            ]
        )
        src = NotionSource(
            connector=conn,
            database_ids=[DB_A_UUID],
            title_property="CustomTitle",
            status_property="Done",
            max_pages_per_db=1,
        )
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertTrue(src.last_poll_truncated)
        self.assertEqual(items[0].metadata["title"], "Explicit")
        self.assertEqual(items[0].metadata["status"], "archived")
        self.assertIn("Tags: Ops, P1", items[0].metadata["snippet"])


if __name__ == "__main__":
    unittest.main()
