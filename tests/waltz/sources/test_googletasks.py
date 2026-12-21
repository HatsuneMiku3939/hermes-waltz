"""Offline unit tests for waltz.sources.googletasks."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tests.waltz.sources._fakes import FakeClock, StubConnector
from waltz.sources.connector_port import READONLY_CONNECTOR_ALLOWLIST
from waltz.sources.googletasks import (
    GOOGLETASKS_GET_TASK_TOOL,
    GOOGLETASKS_LIST_ALL_TASKS_TOOL,
    MAX_SNIPPET_LENGTH,
    GoogleTasksSource,
)


class TestGoogleTasksSource(unittest.TestCase):
    def test_tools_are_in_readonly_allowlist(self) -> None:
        self.assertIn(GOOGLETASKS_LIST_ALL_TASKS_TOOL, READONLY_CONNECTOR_ALLOWLIST)
        self.assertIn(GOOGLETASKS_GET_TASK_TOOL, READONLY_CONNECTOR_ALLOWLIST)

    def test_poll_normalizes_tasks_and_keeps_stable_hash_invariant(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        long_notes = "N" * (MAX_SNIPPET_LENGTH + 40)
        payload = {
            "response": {
                "successful": True,
                "data": {
                    "tasks": [
                        {
                            "id": "task-1",
                            "tasklist_id": "list-a",
                            "tasklist_title": "Personal",
                            "title": "Pay rent",
                            "status": "needsAction",
                            "updated": "2026-12-20T08:00:00Z",
                            "due": "2026-12-25T00:00:00Z",
                            "parent": "",
                            "notes": long_notes,
                            "etag": "volatile-1",
                        },
                        {"id": "missing-list"},
                    ]
                },
            }
        }
        conn1 = StubConnector(payload)
        src1 = GoogleTasksSource(connector=conn1, clock=clock)
        items1, err1 = src1.poll()

        self.assertIsNone(err1)
        self.assertFalse(src1.last_poll_truncated)
        self.assertEqual(len(items1), 1)
        item = items1[0]
        self.assertEqual(item.source, "googletasks")
        self.assertEqual(item.item_id, "list-a/task-1")
        self.assertEqual(item.kind, "google_task")
        self.assertEqual(item.metadata["title"], "Pay rent")
        self.assertEqual(item.metadata["due_at"], "2026-12-25")
        self.assertIs(item.metadata["all_day"], True)
        self.assertEqual(item.metadata["timestamp"], "2026-12-20T08:00:00Z")
        self.assertEqual(item.metadata["tasklist_title"], "Personal")
        self.assertEqual(len(item.metadata["snippet"]), MAX_SNIPPET_LENGTH)

        tool, args, _ = conn1.calls[0]
        self.assertEqual(tool, GOOGLETASKS_LIST_ALL_TASKS_TOOL)
        self.assertEqual(args["showCompleted"], False)
        self.assertEqual(args["showAssigned"], False)
        self.assertEqual(args["showDeleted"], False)
        self.assertEqual(args["showHidden"], False)
        self.assertEqual(args["max_tasks_total"], 50)
        self.assertNotIn("dueMax", args)

        payload_changed_volatile = {
            "response": {
                "successful": True,
                "data": {
                    "tasks": [
                        {
                            **payload["response"]["data"]["tasks"][0],
                            "etag": "volatile-2",
                        }
                    ]
                },
            }
        }
        src2 = GoogleTasksSource(connector=StubConnector(payload_changed_volatile), clock=clock)
        items2, err2 = src2.poll()
        self.assertIsNone(err2)
        self.assertEqual(items1[0].snapshot_hash, items2[0].snapshot_hash)

    def test_poll_applies_due_lookahead_tasklist_filter_and_truncation(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "tasks": [
                            {
                                "id": "t1",
                                "tasklist_id": "list-work",
                                "tasklist_title": "Work",
                                "title": "Ship M2",
                                "status": "needsAction",
                                "updated": "2026-12-20T08:00:00Z",
                            },
                            {
                                "id": "t2",
                                "tasklist_id": "list-home",
                                "tasklist_title": "Home",
                                "title": "Buy milk",
                                "status": "needsAction",
                                "updated": "2026-12-20T08:05:00Z",
                            },
                        ],
                    },
                }
            }
        )
        src = GoogleTasksSource(
            connector=conn,
            clock=clock,
            due_lookahead_days=7,
            tasklist_filter=["work"],
            max_results=2,
            extra_params={"customFlag": True},
        )
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertTrue(src.last_poll_truncated)
        self.assertEqual([i.item_id for i in items], ["list-work/t1"])
        _, args, _ = conn.calls[0]
        self.assertEqual(args["dueMax"], "2026-12-27T09:00:00Z")
        self.assertTrue(args["customFlag"])

    def test_poll_respects_explicit_truncated_false_and_skips_deleted_and_matches_list_id(
        self,
    ) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "truncated": False,
                        "items": [
                            {
                                "id": "t1",
                                "tasklist_id": "LIST-ID-1",
                                "title": "Keep me",
                                "status": "needsAction",
                            },
                            {
                                "id": "t2",
                                "tasklist_id": "LIST-ID-1",
                                "title": "Deleted tombstone",
                                "deleted": True,
                            },
                        ],
                    },
                }
            }
        )
        src = GoogleTasksSource(
            connector=conn,
            clock=clock,
            tasklist_filter=["list-id-1"],
            max_results=2,
        )
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertFalse(src.last_poll_truncated)
        self.assertEqual([i.item_id for i in items], ["LIST-ID-1/t1"])

    def test_poll_handles_upstream_truncated_flag_and_errors(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        trunc_src = GoogleTasksSource(
            connector=StubConnector({"response": {"data": {"tasks": [], "is_truncated": True}}}),
            clock=clock,
        )
        items, err = trunc_src.poll()
        self.assertIsNone(err)
        self.assertEqual(items, [])
        self.assertTrue(trunc_src.last_poll_truncated)

        err_src = GoogleTasksSource(
            connector=StubConnector(error=RuntimeError("boom")),
            clock=clock,
        )
        items, err = err_src.poll()
        self.assertEqual(items, [])
        self.assertIsNotNone(err)
        self.assertIn("RuntimeError: boom", err or "")

    def test_refetch_items_classifies_completed_deleted_404_transient_and_malformed(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            responses=[
                # Completed task omitting tasklist_id in GET_TASK response
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "id": "t-done",
                            "title": "Pay rent",
                            "status": "completed",
                            "updated": "2026-12-20T10:00:00Z",
                        },
                    }
                },
                # Tombstone deleted=True
                {
                    "response": {
                        "successful": True,
                        "data": {"id": "t-tombstone", "deleted": True},
                    }
                },
                # 404 error
                {"error": {"code": 404, "message": "Not Found"}},
                # Transient 503
                RuntimeError("503 service unavailable"),
            ]
        )
        src = GoogleTasksSource(connector=conn, clock=clock)
        res = src.refetch_items(
            [
                "malformed-no-slash",
                "list-a/t-done",
                "list-a/t-tombstone",
                "list-a/t-404",
                "list-a/t-503",
            ]
        )

        self.assertEqual(len(conn.calls), 4)
        self.assertEqual(conn.calls[0][0], GOOGLETASKS_GET_TASK_TOOL)
        self.assertEqual(conn.calls[0][1], {"tasklist_id": "list-a", "task_id": "t-done"})

        self.assertEqual([i.item_id for i in res.items], ["list-a/t-done"])
        self.assertEqual(res.items[0].metadata["status"], "completed")
        self.assertEqual(res.deleted_ids, ["list-a/t-tombstone", "list-a/t-404"])
        self.assertEqual(res.failed_ids, ["malformed-no-slash", "list-a/t-503"])
        self.assertIsNotNone(res.error)

    def test_refetch_items_handles_empty_and_all_malformed_ids_without_calls(self) -> None:
        conn = StubConnector()
        src = GoogleTasksSource(connector=conn)
        empty = src.refetch_items([])
        self.assertEqual(empty.items, [])
        self.assertEqual(empty.failed_ids, [])
        self.assertIsNone(empty.error)

        bad = src.refetch_items(["/t1", "list-a/", "/"])
        self.assertEqual(bad.failed_ids, ["/t1", "list-a/", "/"])
        self.assertIn("INVALID_ITEM_ID", bad.error or "")
        self.assertEqual(conn.calls, [])


if __name__ == "__main__":
    unittest.main()
