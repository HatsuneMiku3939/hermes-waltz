"""Offline unit tests for waltz.sources."""

from __future__ import annotations

import unittest
import urllib.error
from datetime import UTC, datetime
from typing import Any

from waltz.kernel.models import (
    DEFAULT_MAX_REFETCH_PER_POLL,
    InboxItem,
    compute_snapshot_hash,
)
from waltz.sources import (
    DEFAULT_GMAIL_QUERY,
    GMAIL_FETCH_EMAILS_TOOL,
    GOOGLECALENDAR_EVENTS_LIST_TOOL,
    PHONE_CALENDAR_TOOL,
    PHONE_REMINDERS_TOOL,
    READONLY_CONNECTOR_ALLOWLIST,
    GenericConnectorSource,
    GmailSource,
    GoogleCalendarSource,
    OpenMeteoWeatherSource,
    PhoneCalendarSource,
    PhoneRemindersSource,
    SourceRegistry,
    enforce_device_allowlist,
    enforce_generic_readonly,
    enforce_readonly_allowlist,
    is_readonly_connector_tool,
    normalize_connector_tool_name,
)
from waltz.sources.connector_port import is_not_found_connector_error
from waltz.sources.gmail import GMAIL_FETCH_MESSAGE_TOOL
from waltz.sources.googlecalendar import GOOGLECALENDAR_EVENTS_GET_TOOL
from waltz.sources.validation import validate_source_configs, validate_sources


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now_utc(self) -> datetime:
        return self.current


class StubConnector:
    def __init__(
        self,
        response: dict[str, Any] | None = None,
        *,
        responses: list[dict[str, Any] | Exception] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.response = response or {}
        self.responses = list(responses) if responses is not None else None
        self.error = error
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        self.calls.append((tool_name, arguments, call_id))
        if self.responses is not None:
            idx = min(len(self.calls) - 1, len(self.responses) - 1)
            nxt = self.responses[idx]
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        if self.error is not None:
            raise self.error
        return self.response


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


class TestGoogleCalendarSource(unittest.TestCase):
    def test_stable_hashing_ignores_volatile_metadata(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        base_event = {
            "id": "evt-1",
            "updated": "2026-12-14T08:00:00Z",
            "status": "confirmed",
            "summary": "Dentist Appointment",
            "location": "Shibuya Clinic",
            "start": {"dateTime": "2026-12-14T15:00:00+09:00"},
            "end": {"dateTime": "2026-12-14T16:00:00+09:00"},
            "etag": '"etag-v1"',
            "htmlLink": "https://calendar.google.com/event?eid=1",
        }
        mutated_volatile = {
            **base_event,
            "etag": '"etag-v2-volatile"',
            "htmlLink": "https://calendar.google.com/event?eid=999",
            "sequence": 42,
        }

        conn1 = StubConnector({"response": {"successful": True, "data": {"items": [base_event]}}})
        conn2 = StubConnector(
            {"response": {"successful": True, "data": {"items": [mutated_volatile]}}}
        )

        src1 = GoogleCalendarSource(conn1, clock=clock, lookahead_hours=12, max_results=5)
        src2 = GoogleCalendarSource(conn2, clock=clock, lookahead_hours=12, max_results=5)

        items1, err1 = src1.poll()
        items2, err2 = src2.poll()

        self.assertIsNone(err1)
        self.assertIsNone(err2)
        self.assertEqual(len(items1), 1)
        self.assertEqual(len(items2), 1)
        self.assertEqual(items1[0].snapshot_hash, items2[0].snapshot_hash)
        self.assertEqual(items1[0].kind, "calendar_event")
        self.assertEqual(items1[0].source, "googlecalendar")
        self.assertTrue(items1[0].metadata["has_location"])
        self.assertEqual(items1[0].metadata["summary"], "Dentist Appointment")

        tool_name, args, _ = conn1.calls[0]
        self.assertEqual(tool_name, GOOGLECALENDAR_EVENTS_LIST_TOOL)
        self.assertEqual(args["calendarId"], "primary")
        self.assertEqual(args["timeMin"], "2026-12-14T09:00:00Z")
        self.assertEqual(args["timeMax"], "2026-12-14T21:00:00Z")
        self.assertEqual(args["maxResults"], 5)

        # Changing a stable field (summary) must produce a different snapshot_hash.
        changed_event = {**base_event, "summary": "Dentist Appointment (Moved)"}
        conn3 = StubConnector(
            {"response": {"successful": True, "data": {"items": [changed_event]}}}
        )
        items3, err3 = GoogleCalendarSource(conn3, clock=clock).poll()
        self.assertIsNone(err3)
        self.assertNotEqual(items1[0].snapshot_hash, items3[0].snapshot_hash)

    def test_handles_connection_required_error_cleanly(self) -> None:
        conn = StubConnector(
            {
                "error": {
                    "code": "CONNECTION_REQUIRED",
                    "message": "Google Calendar is not connected.",
                }
            }
        )
        items, err = GoogleCalendarSource(conn).poll()
        self.assertEqual(items, [])
        self.assertIsNotNone(err)
        assert err is not None
        self.assertIn("CONNECTION_REQUIRED", err)

    def test_default_single_events_order_by_and_extra_params_override(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        ok_resp = {"response": {"successful": True, "data": {"items": []}}}

        # Default singleEvents=True and orderBy="startTime"
        conn_default = StubConnector(ok_resp)
        _, err = GoogleCalendarSource(conn_default, clock=clock).poll()
        self.assertIsNone(err)
        default_args = conn_default.calls[0][1]
        self.assertTrue(default_args["singleEvents"])
        self.assertEqual(default_args["orderBy"], "startTime")

        # single_events=False omits singleEvents and orderBy
        conn_no_single = StubConnector(ok_resp)
        _, err = GoogleCalendarSource(conn_no_single, clock=clock, single_events=False).poll()
        self.assertIsNone(err)
        no_single_args = conn_no_single.calls[0][1]
        self.assertNotIn("singleEvents", no_single_args)
        self.assertNotIn("orderBy", no_single_args)

        # extra_params merges new keys and overrides existing ones
        conn_extra = StubConnector(ok_resp)
        _, err = GoogleCalendarSource(
            conn_extra,
            clock=clock,
            extra_params={"showDeleted": True, "orderBy": "updated", "q": "standup"},
        ).poll()
        self.assertIsNone(err)
        extra_args = conn_extra.calls[0][1]
        self.assertTrue(extra_args["showDeleted"])
        self.assertEqual(extra_args["orderBy"], "updated")
        self.assertEqual(extra_args["q"], "standup")

    def test_handles_exception_cleanly(self) -> None:
        conn = StubConnector(error=RuntimeError("network down"))
        items, err = GoogleCalendarSource(conn).poll()
        self.assertEqual(items, [])
        self.assertIsNotNone(err)
        assert err is not None
        self.assertIn("RuntimeError", err)
        self.assertIn("network down", err)

    def test_paginates_next_page_token_deduplicates_and_tracks_truncation(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))

        def _evt(eid: str) -> dict[str, Any]:
            return {
                "id": eid,
                "updated": "2026-12-14T08:00:00Z",
                "status": "confirmed",
                "summary": f"Event {eid}",
                "start": {"dateTime": "2026-12-14T11:00:00Z"},
                "end": {"dateTime": "2026-12-14T12:00:00Z"},
            }

        # Complete multi-page collection with duplicate across pages and snake_case token.
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {"items": [_evt("e1"), _evt("e2")], "nextPageToken": "tok-2"},
                    }
                },
                {
                    "response": {
                        "successful": True,
                        "data": {"items": [_evt("e2"), _evt("e3")], "next_page_token": "tok-3"},
                    }
                },
                {
                    "response": {
                        "successful": True,
                        "data": {"items": [_evt("e4")]},
                    }
                },
            ]
        )
        src = GoogleCalendarSource(
            conn,
            clock=clock,
            lookahead_hours=18,
            max_results=2,
            max_pages=5,
            max_total_items=10,
        )
        self.assertEqual(src.lookahead_hours, 18)
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertFalse(src.last_poll_truncated)
        self.assertEqual([item.item_id for item in items], ["e1", "e2", "e3", "e4"])
        self.assertEqual(len(conn.calls), 3)
        self.assertNotIn("pageToken", conn.calls[0][1])
        self.assertEqual(conn.calls[1][1]["pageToken"], "tok-2")
        self.assertEqual(conn.calls[2][1]["pageToken"], "tok-3")

        # Truncated when max_pages reached while nextPageToken still present.
        conn_max_pages = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {"items": [_evt("e1")], "nextPageToken": "tok-2"},
                    }
                },
                {
                    "response": {
                        "successful": True,
                        "data": {"items": [_evt("e2")], "nextPageToken": "tok-3"},
                    }
                },
            ]
        )
        src_max_pages = GoogleCalendarSource(
            conn_max_pages,
            clock=clock,
            max_results=1,
            max_pages=2,
            max_total_items=10,
        )
        items_mp, err_mp = src_max_pages.poll()
        self.assertIsNone(err_mp)
        self.assertTrue(src_max_pages.last_poll_truncated)
        self.assertEqual([item.item_id for item in items_mp], ["e1", "e2"])
        self.assertEqual(len(conn_max_pages.calls), 2)

        # Truncated when effective item cap reached while nextPageToken remains.
        conn_cap = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {"items": [_evt("e1"), _evt("e2")], "nextPageToken": "tok-2"},
                    }
                },
                {
                    "response": {
                        "successful": True,
                        "data": {"items": [_evt("e3"), _evt("e4")], "nextPageToken": "tok-3"},
                    }
                },
            ]
        )
        src_cap = GoogleCalendarSource(
            conn_cap,
            clock=clock,
            max_results=2,
            max_pages=5,
            max_total_items=3,
        )
        items_cap, err_cap = src_cap.poll()
        self.assertIsNone(err_cap)
        self.assertTrue(src_cap.last_poll_truncated)
        self.assertEqual([item.item_id for item in items_cap], ["e1", "e2", "e3"])

    def test_extracts_organizer_bounded_attendees_and_participants_without_changing_hash(
        self,
    ) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        attendees_raw: list[Any] = [
            {"email": "ALICE@example.com", "displayName": "Alice"},
            {"displayName": "Bob Display"},
        ] + [{"email": f"guest{i}@example.com"} for i in range(1, 18)]
        raw_event = {
            "id": "evt-meta-1",
            "updated": "2026-12-16T08:00:00Z",
            "status": "confirmed",
            "summary": "Architecture Sync",
            "location": "Room 3B",
            "start": {"dateTime": "2026-12-16T14:00:00Z"},
            "end": {"dateTime": "2026-12-16T15:00:00Z"},
            "organizer": {"email": "alice@example.com", "displayName": "Alice"},
            "attendees": attendees_raw,
        }
        conn = StubConnector({"response": {"successful": True, "data": {"items": [raw_event]}}})
        src = GoogleCalendarSource(conn, clock=clock)
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 1)
        item = items[0]
        expected_hash = compute_snapshot_hash(
            {
                "id": "evt-meta-1",
                "updated": "2026-12-16T08:00:00Z",
                "status": "confirmed",
                "start": "2026-12-16T14:00:00Z",
                "end": "2026-12-16T15:00:00Z",
                "summary": "Architecture Sync",
                "has_location": True,
            }
        )
        self.assertEqual(item.snapshot_hash, expected_hash)
        self.assertEqual(item.metadata["organizer"], "alice@example.com")
        self.assertEqual(len(item.metadata["attendees"]), 15)
        self.assertEqual(item.metadata["attendees"][0], "ALICE@example.com")
        self.assertEqual(item.metadata["attendees"][1], "Bob Display")
        # Organizer + 15 attendees, with case-insensitive dedup removing duplicate ALICE@example.com
        self.assertEqual(item.metadata["participants"][0], "alice@example.com")
        self.assertEqual(item.metadata["participants"][1], "Bob Display")
        self.assertEqual(len(item.metadata["participants"]), 15)
        self.assertNotIn("ALICE@example.com", item.metadata["participants"])
        self.assertEqual(item.metadata["status"], "confirmed")

    def test_preserves_cancelled_status_in_metadata_without_changing_hash(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        raw_event = {
            "id": "evt-cancelled-1",
            "updated": "2026-12-16T08:30:00Z",
            "status": "cancelled",
            "summary": "Cancelled Sync",
            "start": {"dateTime": "2026-12-16T14:00:00Z"},
            "end": {"dateTime": "2026-12-16T15:00:00Z"},
        }
        conn = StubConnector({"response": {"successful": True, "data": {"items": [raw_event]}}})
        src = GoogleCalendarSource(conn, clock=clock)
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 1)
        expected_hash = compute_snapshot_hash(
            {
                "id": "evt-cancelled-1",
                "updated": "2026-12-16T08:30:00Z",
                "status": "cancelled",
                "start": "2026-12-16T14:00:00Z",
                "end": "2026-12-16T15:00:00Z",
                "summary": "Cancelled Sync",
                "has_location": False,
            }
        )
        self.assertEqual(items[0].snapshot_hash, expected_hash)
        self.assertEqual(items[0].metadata["status"], "cancelled")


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


class TestOpenMeteoWeatherSource(unittest.TestCase):
    def test_condition_bucketing_suppresses_jitter_and_detects_precipitation(self) -> None:
        captured_urls: list[str] = []

        def make_stub(payload: dict[str, Any]):
            def _stub(url: str) -> dict[str, Any]:
                captured_urls.append(url)
                return payload

            return _stub

        clear_a = {
            "current": {"temperature_2m": 21.1, "precipitation": 0.0, "weather_code": 1},
            "hourly": {"precipitation_probability": [5, 12, 14, 10, 8, 5]},
        }
        clear_b_minor_jitter = {
            "current": {"temperature_2m": 21.4, "precipitation": 0.0, "weather_code": 1},
            "hourly": {"precipitation_probability": [8, 15, 19, 11, 9, 4]},
        }
        rain_starting = {
            "current": {"temperature_2m": 21.2, "precipitation": 1.4, "weather_code": 61},
            "hourly": {"precipitation_probability": [80, 75, 60, 40, 20, 10]},
        }

        src_a = OpenMeteoWeatherSource(35.6762, 139.6503, http_get=make_stub(clear_a))
        src_b = OpenMeteoWeatherSource(35.6762, 139.6503, http_get=make_stub(clear_b_minor_jitter))
        src_rain = OpenMeteoWeatherSource(35.6762, 139.6503, http_get=make_stub(rain_starting))

        items_a, err_a = src_a.poll()
        items_b, err_b = src_b.poll()
        items_rain, err_rain = src_rain.poll()

        self.assertIsNone(err_a)
        self.assertIsNone(err_b)
        self.assertIsNone(err_rain)
        self.assertEqual(len(items_a), 1)
        self.assertEqual(items_a[0].item_id, "35.68,139.65")
        self.assertEqual(items_a[0].kind, "weather_forecast")
        self.assertIn("forecast_hours=6", captured_urls[0])
        self.assertIn("timezone=UTC", captured_urls[0])

        # Minor temperature/probability jitter within the same buckets keeps the same hash.
        self.assertEqual(items_a[0].snapshot_hash, items_b[0].snapshot_hash)
        # Precipitation change produces a new hash.
        self.assertNotEqual(items_a[0].snapshot_hash, items_rain[0].snapshot_hash)
        self.assertFalse(items_a[0].metadata["is_precipitating"])
        self.assertTrue(items_rain[0].metadata["is_precipitating"])
        self.assertEqual(items_rain[0].metadata["max_precip_prob_bucket"], 80)

    def test_handles_http_and_parse_errors_cleanly(self) -> None:
        def failing_http(_url: str) -> dict[str, Any]:
            raise urllib.error.URLError("connection refused")

        items, err = OpenMeteoWeatherSource(35.68, 139.77, http_get=failing_http).poll()
        self.assertEqual(items, [])
        self.assertIsNotNone(err)
        assert err is not None
        self.assertIn("URLError", err)

        items_bad, err_bad = OpenMeteoWeatherSource(
            35.68, 139.77, http_get=lambda _url: {"unexpected": True}
        ).poll()
        self.assertEqual(items_bad, [])
        self.assertIsNotNone(err_bad)
        assert err_bad is not None
        self.assertIn("INVALID_RESPONSE", err_bad)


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

        kwargs = {
            "tool": "connectors__github__LIST_ISSUES",
            "name": "github-issues",
            "params": {"owner": "acme", "repo": "app"},
            "items_path": "data.issues",
            "id_field": "id",
            "title_field": "title",
            "timestamp_field": "updated_at",
            "snippet_field": "body",
            "clock": clock,
        }
        items1, err1 = GenericConnectorSource(conn1, **kwargs).poll()
        items2, err2 = GenericConnectorSource(conn2, **kwargs).poll()
        items3, err3 = GenericConnectorSource(conn3, **kwargs).poll()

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


class TestSourceRegistry(unittest.TestCase):
    def test_empty_source_list_is_valid(self) -> None:
        registry = SourceRegistry()
        self.assertEqual(
            registry.available_types(),
            (
                "connector",
                "gmail",
                "googlecalendar",
                "phone_calendar",
                "phone_reminders",
                "weather",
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
                {"type": "weather", "latitude": 37.77, "longitude": -122.42, "label": "SF"},
            ],
            connector=conn,
            clock=clock,
        )
        self.assertEqual([s.name for s in sources], ["googlecalendar", "work-mail", "weather"])
        self.assertIsInstance(sources[0], GoogleCalendarSource)
        self.assertIsInstance(sources[1], GmailSource)
        self.assertIsInstance(sources[2], OpenMeteoWeatherSource)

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


class TestVanishedRefetchSourcesAndValidation(unittest.TestCase):
    def test_allowlist_and_not_found_detection(self) -> None:
        self.assertIn("connectors__googlecalendar__EVENTS_GET", READONLY_CONNECTOR_ALLOWLIST)
        self.assertIn(
            "connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID",
            READONLY_CONNECTOR_ALLOWLIST,
        )
        self.assertIsNone(enforce_readonly_allowlist(GOOGLECALENDAR_EVENTS_GET_TOOL))
        self.assertIsNone(enforce_readonly_allowlist(GMAIL_FETCH_MESSAGE_TOOL))

        self.assertTrue(
            is_not_found_connector_error({"error": {"code": "NOT_FOUND", "message": "missing"}})
        )
        self.assertTrue(
            is_not_found_connector_error(
                {"response": {"successful": False, "error": "HTTP 410 Gone"}}
            )
        )
        self.assertTrue(is_not_found_connector_error({"status_code": 404}))
        self.assertTrue(
            is_not_found_connector_error(RuntimeError("Requested entity was not found"))
        )
        self.assertFalse(
            is_not_found_connector_error(
                {"error": {"code": "RATE_LIMITED", "message": "HTTP 429 Too Many Requests"}}
            )
        )
        self.assertFalse(
            is_not_found_connector_error(
                {"response": {"successful": True, "data": {"snippet": "gone fishing 404"}}}
            )
        )

    def test_gmail_refetch_items_metadata_deleted_and_transient_errors(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "messageId": "m-read",
                            "threadId": "th-1",
                            "labelIds": ["INBOX"],
                            "messageTimestamp": "2026-12-16T09:00:00Z",
                            "subject": "Quarterly Update",
                            "sender": "boss@example.com",
                            "snippet": "Read email snippet",
                        },
                    }
                },
                {
                    "error": {
                        "code": "NOT_FOUND",
                        "message": "404 Requested entity was not found",
                    }
                },
                {
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "429 Too Many Requests",
                    }
                },
                {"response": {"successful": True, "data": {}}},
            ]
        )
        source = GmailSource(connector=conn, clock=clock, user_id="me")
        self.assertFalse(source.track_vanished)
        self.assertEqual(source.max_refetch_per_poll, DEFAULT_MAX_REFETCH_PER_POLL)

        result = source.refetch_items(["m-read", "m-del", "m-429", "m-bad"])
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].item_id, "m-read")
        self.assertFalse(result.items[0].metadata["unread"])
        self.assertEqual(result.items[0].metadata["labels"], ["INBOX"])
        self.assertEqual(result.deleted_ids, ["m-del"])
        self.assertEqual(result.failed_ids, ["m-429", "m-bad"])
        self.assertIsNotNone(result.error)

        self.assertEqual(len(conn.calls), 4)
        self.assertEqual(conn.calls[0][0], GMAIL_FETCH_MESSAGE_TOOL)
        self.assertEqual(
            conn.calls[0][1],
            {"user_id": "me", "message_id": "m-read", "format": "metadata"},
        )

    def test_googlecalendar_refetch_items_cancelled_rescheduled_gone_and_transient(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "id": "evt-cancelled",
                            "status": "cancelled",
                            "summary": "Standup",
                            "updated": "2026-12-16T09:55:00Z",
                            "start": {"dateTime": "2026-12-16T14:00:00Z"},
                            "end": {"dateTime": "2026-12-16T14:30:00Z"},
                        },
                    }
                },
                {
                    "data": {
                        "id": "evt-moved",
                        "status": "confirmed",
                        "summary": "Design Review",
                        "updated": "2026-12-16T09:56:00Z",
                        "start": {"dateTime": "2026-12-20T15:00:00Z"},
                        "end": {"dateTime": "2026-12-20T16:00:00Z"},
                    }
                },
                {"response": {"successful": False, "error": "410 Gone"}},
                RuntimeError("503 Service Unavailable"),
            ]
        )
        source = GoogleCalendarSource(connector=conn, clock=clock, calendar_id="work")
        self.assertTrue(source.track_vanished)
        self.assertEqual(source.max_refetch_per_poll, DEFAULT_MAX_REFETCH_PER_POLL)

        result = source.refetch_items(["evt-cancelled", "evt-moved", "evt-gone", "evt-503"])
        self.assertEqual([item.item_id for item in result.items], ["evt-cancelled", "evt-moved"])
        self.assertEqual(result.items[0].metadata["status"], "cancelled")
        self.assertEqual(result.items[1].metadata["start"], "2026-12-20T15:00:00Z")
        self.assertEqual(result.deleted_ids, ["evt-gone"])
        self.assertEqual(result.failed_ids, ["evt-503"])
        self.assertIn("503", result.error or "")

        self.assertEqual(conn.calls[0][0], GOOGLECALENDAR_EVENTS_GET_TOOL)
        self.assertEqual(
            conn.calls[0][1],
            {"calendar_id": "work", "event_id": "evt-cancelled"},
        )

    def test_registry_and_validation_for_track_vanished_and_max_refetch(self) -> None:
        conn = StubConnector()
        registry = SourceRegistry()

        gmail_default = registry.build({"type": "gmail"}, connector=conn)
        self.assertIsInstance(gmail_default, GmailSource)
        assert isinstance(gmail_default, GmailSource)
        self.assertFalse(gmail_default.track_vanished)
        self.assertEqual(gmail_default.max_refetch_per_poll, 10)

        gmail_custom = registry.build(
            {"type": "gmail", "track_vanished": True, "max_refetch_per_poll": 25},
            connector=conn,
        )
        assert isinstance(gmail_custom, GmailSource)
        self.assertTrue(gmail_custom.track_vanished)
        self.assertEqual(gmail_custom.max_refetch_per_poll, 25)

        cal_default = registry.build({"type": "googlecalendar"}, connector=conn)
        assert isinstance(cal_default, GoogleCalendarSource)
        self.assertTrue(cal_default.track_vanished)
        self.assertEqual(cal_default.max_refetch_per_poll, 10)

        cal_off = registry.build(
            {"type": "googlecalendar", "track_vanished": False, "max_refetch_per_poll": 5},
            connector=conn,
        )
        assert isinstance(cal_off, GoogleCalendarSource)
        self.assertFalse(cal_off.track_vanished)
        self.assertEqual(cal_off.max_refetch_per_poll, 5)

        available = registry.available_types()
        valid = validate_source_configs(
            {
                "gmail": {"track_vanished": True, "max_refetch_per_poll": 15},
                "googlecalendar": {"track_vanished": False, "max_refetch_per_poll": 50},
            },
            available,
        )
        self.assertTrue(valid["gmail"]["track_vanished"])
        self.assertEqual(valid["gmail"]["max_refetch_per_poll"], 15)
        self.assertFalse(valid["googlecalendar"]["track_vanished"])
        self.assertEqual(valid["googlecalendar"]["max_refetch_per_poll"], 50)

        with self.assertRaises(ValueError):
            validate_source_configs({"gmail": {"track_vanished": "yes"}}, available)
        with self.assertRaises(ValueError):
            validate_source_configs({"googlecalendar": {"track_vanished": 1}}, available)
        with self.assertRaises(ValueError):
            validate_source_configs({"gmail": {"max_refetch_per_poll": 0}}, available)
        with self.assertRaises(ValueError):
            validate_source_configs({"googlecalendar": {"max_refetch_per_poll": 51}}, available)
        with self.assertRaises(ValueError):
            validate_source_configs({"gmail": {"max_refetch_per_poll": True}}, available)


class StubDevice:
    def __init__(
        self,
        response: dict[str, Any] | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.response = response if response is not None else {"status": "succeeded"}
        self.error = error
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        self.calls.append((tool_name, arguments, call_id))
        if self.error is not None:
            raise self.error
        return self.response


class TestPhoneSources(unittest.TestCase):
    def test_device_allowlist_blocks_writes(self) -> None:
        self.assertIsNone(enforce_device_allowlist(PHONE_REMINDERS_TOOL))
        self.assertIsNone(enforce_device_allowlist(PHONE_CALENDAR_TOOL))
        for blocked in (
            "mobile_reminder_create",
            "mobile_reminder_update",
            "mobile_reminder_complete",
            "mobile_calendar_create",
            "mobile_alarm_set",
        ):
            denied = enforce_device_allowlist(blocked)
            self.assertIsNotNone(denied)
            assert denied is not None
            self.assertEqual(denied["error"]["code"], "POLICY_DENIED")

    def test_reminders_poll_maps_timed_allday_and_undated(self) -> None:
        device = StubDevice(
            {
                "status": "succeeded",
                "reminders": [
                    {
                        "id": "r1",
                        "title": "Pay rent",
                        "due": "2026-12-16T09:00:00Z",
                        "notes": "n" * 250,
                        "list": "Home",
                        "list_id": "l1",
                        "priority": 1,
                    },
                    {
                        "id": "r2",
                        "title": "Birthday",
                        "due_date": "2026-12-20",
                        "all_day": True,
                        "list": "Family",
                    },
                    {"id": "r3", "title": "Undated", "list": "Inbox"},
                    {"id": "r3", "title": "Duplicate"},
                    {"title": "No id"},
                    "not-a-dict",
                ],
            }
        )
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        source = PhoneRemindersSource(device, clock=clock, max_results=10, wait_seconds=5)
        items, err = source.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["r1", "r2", "r3"])
        self.assertEqual(device.calls[0][0], PHONE_REMINDERS_TOOL)
        self.assertEqual(
            device.calls[0][1],
            {
                "status": "incomplete",
                "include_undated": True,
                "limit": 10,
                "offset": 0,
                "wait_seconds": 5,
                "notify_when_ready": False,
            },
        )
        first = items[0]
        self.assertEqual(first.kind, "reminder")
        self.assertEqual(first.metadata["timestamp"], "2026-12-16T09:00:00Z")
        self.assertEqual(len(first.metadata["snippet"]), 200)
        self.assertEqual(first.metadata["priority"], "1")
        self.assertEqual(items[1].metadata["timestamp"], "2026-12-20")
        self.assertTrue(items[1].metadata["all_day"])
        self.assertEqual(items[1].metadata["snippet"], "Family")
        self.assertEqual(items[2].metadata["timestamp"], "")

    def test_reminders_max_results_cap_and_nested_result(self) -> None:
        device = StubDevice(
            {
                "status": "succeeded",
                "result": {
                    "status": "succeeded",
                    "reminders": [{"id": f"r{i}", "title": f"T{i}"} for i in range(5)],
                },
            }
        )
        source = PhoneRemindersSource(device, max_results=2)
        items, err = source.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["r0", "r1"])
        self.assertEqual(device.calls[0][1]["limit"], 2)

    def test_reminders_pending_failed_exception_and_invalid_responses(self) -> None:
        for status in ("pending", "running", "expired"):
            items, err = PhoneRemindersSource(StubDevice({"status": status})).poll()
            self.assertEqual(items, [])
            self.assertTrue(err and err.startswith("DEVICE_PENDING:"))

        items, err = PhoneRemindersSource(
            StubDevice({"status": "failed", "error": "device locked"})
        ).poll()
        self.assertEqual(items, [])
        self.assertEqual(err, "DEVICE_FAILED: device locked")

        items, err = PhoneRemindersSource(StubDevice(error=RuntimeError("boom"))).poll()
        self.assertEqual(items, [])
        self.assertIn("RuntimeError: boom", err or "")

        items, err = PhoneRemindersSource(
            StubDevice({"status": "succeeded", "reminders": "nope"})
        ).poll()
        self.assertEqual(items, [])
        self.assertEqual(err, "INVALID_RESPONSE: reminders is not a list")

        class BadDevice:
            def call_readonly(self, *_args: Any) -> Any:
                return "not-a-dict"

        items, err = PhoneRemindersSource(BadDevice()).poll()
        self.assertEqual(items, [])
        self.assertIn("INVALID_RESPONSE", err or "")

    def test_calendar_poll_maps_events_and_builds_iso_range(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        device = StubDevice(
            {
                "status": "succeeded",
                "events": [
                    {
                        "id": "e1",
                        "title": "Standup",
                        "start": {"dateTime": "2026-12-16T09:00:00Z"},
                        "end": "2026-12-16T09:15:00Z",
                        "location": "Room 4",
                        "calendar": "Work",
                    },
                    {
                        "id": "e2",
                        "summary": "Deep work",
                        "start": "2026-12-16T10:00:00Z",
                        "end": "2026-12-16T11:00:00Z",
                        "notes": "Focus",
                    },
                    {
                        "id": "e3",
                        "summary": "Holiday",
                        "start": "2026-12-17",
                        "calendar_title": "Home",
                    },
                    {"id": "e1", "summary": "Dup"},
                    {"id": "", "summary": "No id"},
                ],
            }
        )
        source = PhoneCalendarSource(device, clock=clock, lookahead_hours=24, max_results=2)
        items, err = source.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["e1", "e2"])
        tool, args, _call_id = device.calls[0]
        self.assertEqual(tool, PHONE_CALENDAR_TOOL)
        self.assertEqual(args["start"], "2026-12-16T08:00:00+00:00")
        self.assertEqual(args["end"], "2026-12-17T08:00:00+00:00")
        self.assertEqual(args["wait_seconds"], 10)
        self.assertFalse(args["notify_when_ready"])
        first = items[0]
        self.assertEqual(first.kind, "calendar_event")
        self.assertEqual(first.metadata["title"], "Standup")
        self.assertEqual(first.metadata["timestamp"], "2026-12-16T09:00:00Z")
        self.assertEqual(first.metadata["snippet"], "Room 4")
        self.assertEqual(items[1].metadata["snippet"], "Focus")

        capped_device = StubDevice({"status": "succeeded", "events": []})
        capped = PhoneCalendarSource(capped_device, clock=clock, lookahead_hours=9999)
        capped.poll()
        args = capped_device.calls[0][1]
        self.assertEqual(args["end"], "2027-01-16T08:00:00+00:00")

    def test_calendar_lookahead_property_and_truncation_flag(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        capped = PhoneCalendarSource(
            StubDevice({"status": "succeeded", "events": []}),
            clock=clock,
            lookahead_hours=9999,
        )
        self.assertEqual(capped.lookahead_hours, 744)

        device = StubDevice(
            {
                "status": "succeeded",
                "events": [{"id": f"e{i}", "summary": f"E{i}"} for i in range(4)],
            }
        )
        truncated = PhoneCalendarSource(device, clock=clock, max_results=3)
        items, err = truncated.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 3)
        self.assertTrue(truncated.last_poll_truncated)

        exact = PhoneCalendarSource(
            StubDevice({"status": "succeeded", "events": [{"id": "e1"}]}),
            clock=clock,
            max_results=1,
        )
        exact_items, err = exact.poll()
        self.assertIsNone(err)
        self.assertEqual(len(exact_items), 1)
        self.assertFalse(exact.last_poll_truncated)

    def test_phone_sources_accept_nested_result_data_envelope(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        reminders = PhoneRemindersSource(
            StubDevice(
                {
                    "status": "succeeded",
                    "result": {
                        "status": "succeeded",
                        "data": {"reminders": [{"id": "r1", "title": "Pay rent"}]},
                    },
                }
            ),
            clock=clock,
        )
        items, err = reminders.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["r1"])

        calendar = PhoneCalendarSource(
            StubDevice(
                {
                    "status": "succeeded",
                    "result": {
                        "status": "succeeded",
                        "data": {"events": [{"id": "e1", "summary": "Standup"}]},
                    },
                }
            ),
            clock=clock,
        )
        items, err = calendar.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["e1"])

    def test_calendar_pending_and_max_results_cap(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        items, err = PhoneCalendarSource(StubDevice({"status": "pending"}), clock=clock).poll()
        self.assertEqual(items, [])
        self.assertTrue(err and err.startswith("DEVICE_PENDING:"))

        device = StubDevice(
            {
                "status": "succeeded",
                "events": [{"id": f"e{i}", "summary": f"E{i}"} for i in range(4)],
            }
        )
        items, err = PhoneCalendarSource(device, clock=clock, max_results=3).poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 3)

    def test_registry_builds_phone_sources_and_requires_device(self) -> None:
        registry = SourceRegistry()
        device = StubDevice()
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        reminders, calendar = registry.build_many(
            [
                {"type": "phone_reminders", "max_results": 5, "status": "all"},
                {"type": "phone_calendar", "lookahead_hours": 48, "name": "cal"},
            ],
            clock=clock,
            device=device,
        )
        self.assertIsInstance(reminders, PhoneRemindersSource)
        self.assertIsInstance(calendar, PhoneCalendarSource)
        self.assertEqual(calendar.name, "cal")
        reminders.poll()
        self.assertEqual(device.calls[0][1]["limit"], 5)
        self.assertEqual(device.calls[0][1]["status"], "all")
        calendar.poll()
        self.assertEqual(device.calls[1][1]["end"], "2026-12-18T08:00:00+00:00")

        with self.assertRaises(ValueError) as ctx:
            registry.build("phone_reminders")
        self.assertIn("DevicePort", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx2:
            registry.build("phone_calendar")
        self.assertIn("DevicePort", str(ctx2.exception))

    def test_validation_accepts_and_rejects_phone_configs(self) -> None:
        available = SourceRegistry().available_types()
        self.assertEqual(
            validate_sources(["phone_reminders", "phone_calendar"], available),
            ("phone_reminders", "phone_calendar"),
        )
        valid = validate_source_configs(
            {
                "phone_reminders": {
                    "max_results": 50,
                    "include_undated": False,
                    "wait_seconds": 0,
                    "status": "all",
                },
                "phone_calendar": {
                    "lookahead_hours": 744,
                    "max_results": 1,
                    "wait_seconds": 20,
                },
            },
            available,
        )
        self.assertEqual(valid["phone_reminders"]["status"], "all")
        self.assertEqual(valid["phone_calendar"]["lookahead_hours"], 744)

        bad_cases = [
            ({"phone_reminders": {"max_results": 0}}, "phone_reminders.max_results"),
            ({"phone_reminders": {"max_results": 101}}, "phone_reminders.max_results"),
            ({"phone_reminders": {"wait_seconds": 21}}, "phone_reminders.wait_seconds"),
            ({"phone_reminders": {"status": "bogus"}}, "phone_reminders.status"),
            ({"phone_reminders": {"include_undated": "yes"}}, "include_undated"),
            ({"phone_calendar": {"lookahead_hours": 745}}, "phone_calendar.lookahead_hours"),
            ({"phone_calendar": {"lookahead_hours": 0}}, "phone_calendar.lookahead_hours"),
            ({"phone_calendar": {"max_results": "5"}}, "phone_calendar.max_results"),
            ({"phone_calendar": {"wait_seconds": -1}}, "phone_calendar.wait_seconds"),
        ]
        for configs, needle in bad_cases:
            with self.assertRaises(ValueError) as ctx:
                validate_source_configs(configs, available)
            self.assertIn(needle, str(ctx.exception))

    def test_calendar_summary_title_and_calendar_snippet_fallback(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        device = StubDevice(
            {
                "status": "succeeded",
                "events": [
                    {
                        "id": "e1",
                        "summary": "Deep work",
                        "start": "2026-12-16T10:00:00Z",
                        "calendar": "Work",
                    }
                ],
            }
        )
        items, err = PhoneCalendarSource(device, clock=clock).poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].metadata["title"], "Deep work")
        self.assertEqual(items[0].metadata["summary"], "Deep work")
        self.assertEqual(items[0].metadata["snippet"], "Work")
        self.assertEqual(items[0].metadata["timestamp"], "2026-12-16T10:00:00Z")

    def test_calendar_failed_and_exception_return_error(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        items, err = PhoneCalendarSource(
            StubDevice({"status": "failed", "error": "device locked"}), clock=clock
        ).poll()
        self.assertEqual(items, [])
        self.assertEqual(err, "DEVICE_FAILED: device locked")

        items, err = PhoneCalendarSource(StubDevice(error=RuntimeError("boom")), clock=clock).poll()
        self.assertEqual(items, [])
        self.assertIn("RuntimeError: boom", err or "")


if __name__ == "__main__":
    unittest.main()
