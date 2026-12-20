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
    GOOGLECALENDAR_EVENTS_LIST_TOOL,
    GoogleCalendarSource,
)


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

    def test_poll_stops_on_repeated_page_token_cycle(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "items": [{"id": "e1", "summary": "First"}],
                            "nextPageToken": "tok-loop",
                        },
                    }
                },
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "items": [{"id": "e2", "summary": "Second"}],
                            "nextPageToken": "tok-loop",
                        },
                    }
                },
            ]
        )
        src = GoogleCalendarSource(conn, clock=clock, max_pages=5)
        items, err = src.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["e1", "e2"])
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
                            "event": {
                                "id": "e-ok",
                                "summary": "Recovered Event",
                                "status": "confirmed",
                                "start": {"dateTime": "2026-12-16T14:00:00Z"},
                                "end": {"dateTime": "2026-12-16T15:00:00Z"},
                            }
                        },
                    }
                },
                {"error": {"code": "404", "message": "Event not found"}},
                RuntimeError("410 Gone"),
                {"error": {"code": "503", "message": "Backend unavailable"}},
                {"response": {"successful": True, "data": {"unexpected": True}}},
            ]
        )
        src = GoogleCalendarSource(conn, clock=clock)
        result = src.refetch_items(
            [" e-ok ", "e-ok", "", "e-404-resp", "e-410-exc", "e-503", "e-bad"]
        )
        self.assertEqual(len(conn.calls), 5)
        self.assertEqual([i.item_id for i in result.items], ["e-ok"])
        self.assertEqual(result.deleted_ids, ["e-404-resp", "e-410-exc"])
        self.assertEqual(result.failed_ids, ["e-503", "e-bad"])
        self.assertIsNotNone(result.error)
        self.assertEqual(src.refetch_items(["  "]).items, [])
        self.assertEqual(len(conn.calls), 5)


if __name__ == "__main__":
    unittest.main()
