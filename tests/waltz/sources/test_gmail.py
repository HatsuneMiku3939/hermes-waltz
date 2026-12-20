"""Offline unit tests for waltz.sources."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from typing import Any

from tests.waltz.sources._fakes import FakeClock, StubConnector
from waltz.kernel.models import (
    compute_snapshot_hash,
)
from waltz.sources import (
    DEFAULT_GMAIL_QUERY,
    GMAIL_FETCH_EMAILS_TOOL,
    GmailSource,
    SourceRegistry,
)


class TestGmailSource(unittest.TestCase):
    def test_stable_hashing_snippet_truncation_and_unread_detection(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        long_preview = "A" * 350
        msg_unread = {
            "messageId": "msg-100",
            "threadId": "thr-10",
            "labelIds": ["UNREAD", "INBOX"],
            "messageTimestamp": "2026-12-14T08:45:00Z",
            "subject": "Flight Confirmation",
            "sender": "airlines@example.com",
            "preview": long_preview,
            "historyId": "11111",
        }
        msg_same_reordered_labels = {
            "id": "msg-100",
            "threadId": "thr-10",
            "labelIds": ["INBOX", "UNREAD"],
            "messageTimestamp": "2026-12-14T08:45:00Z",
            "subject": "Flight Confirmation",
            "sender": "airlines@example.com",
            "snippet": "Different volatile snippet",
            "historyId": "99999",
        }
        msg_read = {
            **msg_unread,
            "labelIds": ["INBOX"],
        }

        conn1 = StubConnector(
            {"response": {"successful": True, "data": {"messages": [msg_unread]}}}
        )
        conn2 = StubConnector(
            {"response": {"successful": True, "data": {"messages": [msg_same_reordered_labels]}}}
        )
        conn3 = StubConnector({"response": {"successful": True, "data": {"messages": [msg_read]}}})

        items1, err1 = GmailSource(conn1, clock=clock, query="in:inbox", max_results=5).poll()
        items2, err2 = GmailSource(conn2, clock=clock).poll()
        items3, err3 = GmailSource(conn3, clock=clock).poll()

        self.assertIsNone(err1)
        self.assertIsNone(err2)
        self.assertIsNone(err3)

        self.assertEqual(items1[0].snapshot_hash, items2[0].snapshot_hash)
        self.assertNotEqual(items1[0].snapshot_hash, items3[0].snapshot_hash)
        self.assertEqual(items1[0].kind, "email_message")
        self.assertTrue(items1[0].metadata["unread"])
        self.assertFalse(items3[0].metadata["unread"])
        self.assertEqual(len(items1[0].metadata["snippet"]), 200)

        tool_name, args, _ = conn1.calls[0]
        self.assertEqual(tool_name, GMAIL_FETCH_EMAILS_TOOL)
        self.assertEqual(args, {"user_id": "me", "max_results": 5, "query": "in:inbox"})

    def test_default_query_and_explicit_opt_out(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        ok_resp = {"response": {"successful": True, "data": {"messages": []}}}

        conn_default = StubConnector(ok_resp)
        _, err_default = GmailSource(conn_default, clock=clock).poll()
        self.assertIsNone(err_default)
        self.assertEqual(
            conn_default.calls[0][1],
            {"user_id": "me", "max_results": 10, "query": DEFAULT_GMAIL_QUERY},
        )
        self.assertEqual(DEFAULT_GMAIL_QUERY, "in:inbox is:unread")

        conn_none = StubConnector(ok_resp)
        _, err_none = GmailSource(conn_none, clock=clock, query=None).poll()
        self.assertIsNone(err_none)
        self.assertEqual(conn_none.calls[0][1], {"user_id": "me", "max_results": 10})
        self.assertNotIn("query", conn_none.calls[0][1])

        conn_empty = StubConnector(ok_resp)
        _, err_empty = GmailSource(conn_empty, clock=clock, query="").poll()
        self.assertIsNone(err_empty)
        self.assertEqual(conn_empty.calls[0][1], {"user_id": "me", "max_results": 10})
        self.assertNotIn("query", conn_empty.calls[0][1])

        # Verify SourceRegistry respects default query and explicit opt-out.
        registry = SourceRegistry()
        conn_reg_default = StubConnector(ok_resp)
        registry.build("gmail", connector=conn_reg_default, clock=clock).poll()
        self.assertEqual(conn_reg_default.calls[0][1]["query"], DEFAULT_GMAIL_QUERY)

        conn_reg_empty = StubConnector(ok_resp)
        registry.build({"type": "gmail", "query": ""}, connector=conn_reg_empty, clock=clock).poll()
        self.assertNotIn("query", conn_reg_empty.calls[0][1])

        conn_reg_none = StubConnector(ok_resp)
        registry.build(
            {"type": "gmail", "query": None}, connector=conn_reg_none, clock=clock
        ).poll()
        self.assertNotIn("query", conn_reg_none.calls[0][1])

    def test_extra_params_merge_and_override(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        ok_resp = {"response": {"successful": True, "data": {"messages": []}}}
        conn = StubConnector(ok_resp)
        _, err = GmailSource(
            conn,
            clock=clock,
            query="is:unread",
            extra_params={"include_spam_trash": True, "max_results": 25},
        ).poll()
        self.assertIsNone(err)
        args = conn.calls[0][1]
        self.assertEqual(args["query"], "is:unread")
        self.assertTrue(args["include_spam_trash"])
        self.assertEqual(args["max_results"], 25)

    def test_error_isolation(self) -> None:
        conn_err = StubConnector(
            {"error": {"code": "PROVIDER_ERROR", "message": "profile not set up"}}
        )
        items, err = GmailSource(conn_err).poll()
        self.assertEqual(items, [])
        self.assertIsNotNone(err)
        assert err is not None
        self.assertIn("PROVIDER_ERROR", err)

        conn_exc = StubConnector(error=TimeoutError("connector timed out"))
        items2, err2 = GmailSource(conn_exc).poll()
        self.assertEqual(items2, [])
        self.assertIsNotNone(err2)
        assert err2 is not None
        self.assertIn("TimeoutError", err2)

    def test_paginates_next_page_token_and_tracks_truncation_and_partial_errors(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))

        def _msg(mid: str) -> dict[str, Any]:
            return {
                "messageId": mid,
                "threadId": f"thr-{mid}",
                "labelIds": ["INBOX", "UNREAD"],
                "messageTimestamp": "2026-12-14T08:45:00Z",
                "subject": f"Subject {mid}",
                "sender": "sender@example.com",
                "snippet": f"Snippet {mid}",
            }

        # Complete multi-page collection with deduplication and repeated-token protection.
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {"messages": [_msg("m1"), _msg("m2")], "nextPageToken": "p2"},
                    }
                },
                {
                    "response": {
                        "successful": True,
                        "data": {"messages": [_msg("m2"), _msg("m3")], "nextPageToken": "p2"},
                    }
                },
            ]
        )
        src = GmailSource(conn, clock=clock, max_results=2, max_pages=5, max_total_items=10)
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertFalse(src.last_poll_truncated)
        self.assertEqual([item.item_id for item in items], ["m1", "m2", "m3"])
        self.assertEqual(len(conn.calls), 2)
        self.assertNotIn("page_token", conn.calls[0][1])
        self.assertEqual(conn.calls[1][1]["page_token"], "p2")

        # Truncated when max_pages hit with token remaining.
        conn_trunc = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {"messages": [_msg("m1")], "nextPageToken": "p2"},
                    }
                },
                {
                    "response": {
                        "successful": True,
                        "data": {"messages": [_msg("m2")], "nextPageToken": "p3"},
                    }
                },
            ]
        )
        src_trunc = GmailSource(
            conn_trunc, clock=clock, max_results=1, max_pages=2, max_total_items=10
        )
        items_t, err_t = src_trunc.poll()
        self.assertIsNone(err_t)
        self.assertTrue(src_trunc.last_poll_truncated)
        self.assertEqual([item.item_id for item in items_t], ["m1", "m2"])

        # Subsequent page error marks last_poll_truncated=True and returns partial items + error.
        conn_err = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {"messages": [_msg("m1")], "nextPageToken": "p2"},
                    }
                },
                {"error": {"code": "RATE_LIMIT", "message": "too many requests"}},
            ]
        )
        src_err = GmailSource(conn_err, clock=clock, max_results=1, max_pages=3, max_total_items=10)
        items_e, err_e = src_err.poll()
        self.assertIsNotNone(err_e)
        assert err_e is not None
        self.assertIn("RATE_LIMIT", err_e)
        self.assertTrue(src_err.last_poll_truncated)
        self.assertEqual([item.item_id for item in items_e], ["m1"])

    def test_extracts_thread_id_and_participants_without_changing_hash(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "messages": [
                            {
                                "messageId": "msg-meta-1",
                                "threadId": "thr-meta-1",
                                "labelIds": ["INBOX", "UNREAD"],
                                "messageTimestamp": "2026-12-16T08:45:00Z",
                                "subject": "Follow-up",
                                "sender": "Alice <alice@example.com>",
                                "snippet": "See you at 2pm",
                            },
                            {
                                "messageId": "msg-meta-2",
                                "threadId": "thr-meta-2",
                                "labelIds": ["INBOX"],
                                "messageTimestamp": "2026-12-16T08:50:00Z",
                                "subject": "System notice",
                                "sender": "",
                                "snippet": "Automated",
                            },
                        ]
                    },
                }
            }
        )
        src = GmailSource(conn, clock=clock)
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 2)

        expected_hash = compute_snapshot_hash(
            {
                "id": "msg-meta-1",
                "threadId": "thr-meta-1",
                "labels": ["INBOX", "UNREAD"],
                "timestamp": "2026-12-16T08:45:00Z",
            }
        )
        self.assertEqual(items[0].snapshot_hash, expected_hash)
        self.assertEqual(items[0].metadata["thread_id"], "thr-meta-1")
        self.assertEqual(items[0].metadata["participants"], ["Alice <alice@example.com>"])
        self.assertEqual(items[1].metadata["thread_id"], "thr-meta-2")
        self.assertEqual(items[1].metadata["participants"], [])

    def test_poll_stops_on_repeated_page_token_cycle(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "messages": [{"messageId": "m1", "subject": "Page 1"}],
                            "nextPageToken": "tok-loop",
                        },
                    }
                },
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "messages": [{"messageId": "m2", "subject": "Page 2"}],
                            "nextPageToken": "tok-loop",
                        },
                    }
                },
            ]
        )
        src = GmailSource(conn, clock=clock, max_pages=5)
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["m1", "m2"])
        self.assertEqual(len(conn.calls), 2)
        self.assertFalse(src.last_poll_truncated)

    def test_refetch_items_dedups_classifies_errors_and_unwraps_envelopes(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "messageId": "m-ok",
                            "threadId": "t-ok",
                            "subject": "Recovered",
                            "labelIds": ["INBOX"],
                        },
                    }
                },
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "message": {
                                "id": "m-nested-id",
                                "threadId": "t-nested",
                                "subject": "Nested REST Envelope",
                                "labelIds": ["INBOX"],
                            }
                        },
                    }
                },
                {"error": {"code": "404", "message": "Requested entity was not found"}},
                RuntimeError("404 not found"),
                {"error": {"code": "503", "message": "Service temporarily unavailable"}},
                {"response": {"successful": True, "data": {"not_a_message": True}}},
            ]
        )
        src = GmailSource(conn, clock=clock)
        result = src.refetch_items(
            ["  m-ok ", "m-ok", "", "m-nested-id", "m-404-resp", "m-404-exc", "m-503", "m-bad"]
        )
        self.assertEqual(len(conn.calls), 6)
        self.assertEqual([i.item_id for i in result.items], ["m-ok", "m-nested-id"])
        self.assertEqual(result.deleted_ids, ["m-404-resp", "m-404-exc"])
        self.assertEqual(result.failed_ids, ["m-503", "m-bad"])
        self.assertIsNotNone(result.error)
        self.assertEqual(src.refetch_items(["", "   "]).items, [])
        self.assertEqual(len(conn.calls), 6)


if __name__ == "__main__":
    unittest.main()
