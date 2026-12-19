"""Offline unit tests for waltz.kernel.store and waltz.kernel.models."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from waltz.kernel.models import (
    InboxItem,
    RouteConfig,
    compute_snapshot_hash,
)
from waltz.kernel.store import WaltzStore, format_utc_timestamp


class TestInboxReferenceContextContract(unittest.TestCase):
    def test_build_reference_context_collects_upcoming_related_and_timers(self) -> None:
        t0 = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
        t0_iso = format_utc_timestamp(t0)
        with WaltzStore(":memory:") as store:
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="agent:main:dm:1",
                    sources=("googlecalendar", "gmail"),
                ),
                t0_iso,
            )
            upcoming_meta = {
                "title": "Design sync",
                "start": format_utc_timestamp(t0 + timedelta(hours=2)),
                "attendees": ["alice@example.com"],
            }
            cancelled_meta = {
                "title": "Cancelled sync",
                "start": format_utc_timestamp(t0 + timedelta(hours=1)),
                "status": "cancelled",
            }
            related_email_meta = {
                "title": "Re: Budget",
                "from": "Alice <alice@example.com>",
                "thread_id": "thr-99",
            }
            changed_email_meta = {
                "title": "Updated Budget",
                "from": "bob@example.com",
                "thread_id": "thr-99",
            }
            items = [
                InboxItem(
                    source="googlecalendar",
                    item_id="cal-1",
                    kind="event",
                    snapshot_hash=compute_snapshot_hash(upcoming_meta),
                    metadata=upcoming_meta,
                ),
                InboxItem(
                    source="googlecalendar",
                    item_id="cal-cancelled",
                    kind="event",
                    snapshot_hash=compute_snapshot_hash(cancelled_meta),
                    metadata=cancelled_meta,
                ),
                InboxItem(
                    source="gmail",
                    item_id="mail-old",
                    kind="email",
                    snapshot_hash=compute_snapshot_hash(related_email_meta),
                    metadata=related_email_meta,
                ),
                InboxItem(
                    source="gmail",
                    item_id="mail-new",
                    kind="email",
                    snapshot_hash=compute_snapshot_hash(changed_email_meta),
                    metadata=changed_email_meta,
                ),
            ]
            store.upsert_and_diff_events("personal", items, t0_iso)
            store.add_timer(
                "personal",
                "followup",
                due_at=format_utc_timestamp(t0 + timedelta(hours=3)),
                title="Confirm deck",
                created_at=t0_iso,
            )

            ctx = store.build_reference_context(
                "personal",
                changed_items=[items[3]],
                now_utc=t0,
                lookahead_hours=12,
            )
            upcoming_ids = [entry["item_id"] for entry in ctx["upcoming_items"]]
            related_ids = [entry["item_id"] for entry in ctx["related_items"]]
            self.assertEqual(upcoming_ids, ["cal-1"])
            self.assertEqual(related_ids, ["mail-old"])
            self.assertEqual(len(ctx["pending_timers"]), 1)
            self.assertEqual(ctx["pending_timers"][0]["title"], "Confirm deck")


class TestInboxStore(unittest.TestCase):
    def test_event_diff_reported_and_triaged_silent_transitions(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-14T09:00:00+00:00"
            item_v1 = InboxItem(
                source="gmail",
                item_id="msg-1",
                kind="email",
                snapshot_hash=compute_snapshot_hash({"id": "msg-1", "v": 1}),
                metadata={"subject": "Hello"},
            )
            # First time seen -> changed with revision 1.
            changed = store.upsert_and_diff_events("personal", [item_v1], now)
            expected_v1 = InboxItem(
                source=item_v1.source,
                item_id=item_v1.item_id,
                kind=item_v1.kind,
                snapshot_hash=item_v1.snapshot_hash,
                metadata=item_v1.metadata,
                revision=1,
            )
            self.assertEqual(changed, [expected_v1])

            # Still uncommitted -> remains changed at revision 1 on next diff.
            changed_again = store.upsert_and_diff_events("personal", [item_v1], now)
            self.assertEqual(changed_again, [expected_v1])

            # Marked triaged silent -> suppressed for same hash/revision.
            store.mark_events_triaged_silent("personal", changed_again)
            self.assertEqual(store.upsert_and_diff_events("personal", [item_v1], now), [])

            # Snapshot hash changes -> detected as changed again at revision 2.
            item_v2 = InboxItem(
                source="gmail",
                item_id="msg-1",
                kind="email",
                snapshot_hash=compute_snapshot_hash({"id": "msg-1", "v": 2}),
                metadata={"subject": "Hello (updated)"},
            )
            changed_v2 = store.upsert_and_diff_events("personal", [item_v2], now)
            expected_v2 = InboxItem(
                source=item_v2.source,
                item_id=item_v2.item_id,
                kind=item_v2.kind,
                snapshot_hash=item_v2.snapshot_hash,
                metadata=item_v2.metadata,
                revision=2,
            )
            self.assertEqual(changed_v2, [expected_v2])

            # Marked reported -> suppressed for same hash/revision.
            store.mark_events_reported("personal", changed_v2)
            self.assertEqual(store.upsert_and_diff_events("personal", [item_v2], now), [])

    def test_remind_before_migration_and_hash_change_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy.db"
            conn = sqlite3.connect(str(db_path))
            try:
                conn.executescript(
                    """
                    CREATE TABLE inbox_events (
                        route_id TEXT NOT NULL,
                        source TEXT NOT NULL,
                        item_id TEXT NOT NULL,
                        snapshot_hash TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        metadata_json TEXT NOT NULL,
                        first_seen_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL,
                        reported_hash TEXT,
                        triaged_silent_hash TEXT,
                        PRIMARY KEY (route_id, source, item_id)
                    );
                    CREATE TABLE triage_results (
                        token TEXT PRIMARY KEY,
                        route_id TEXT NOT NULL,
                        mode TEXT NOT NULL,
                        notify INTEGER NOT NULL,
                        urgency TEXT NOT NULL,
                        reason TEXT NOT NULL,
                        brief_hint TEXT NOT NULL DEFAULT '',
                        selected_item_ids_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

            with WaltzStore(db_path) as store:
                now = format_utc_timestamp(datetime(2026, 12, 15, 8, 0, tzinfo=UTC))
                item_v1 = InboxItem(
                    source="googlecalendar",
                    item_id="evt-1",
                    kind="calendar_event",
                    snapshot_hash=compute_snapshot_hash({"start": "2026-12-15T10:00:00+00:00"}),
                    metadata={"start": "2026-12-15T10:00:00+00:00", "summary": "Dentist"},
                )
                store.upsert_and_diff_events("personal", [item_v1], now)
                store.set_item_remind_before("personal", "googlecalendar", "evt-1", [60, 15])
                store.mark_item_reminded_offset("personal", "googlecalendar", "evt-1", 60)
                self.assertEqual(
                    store.get_item_reminder_state("personal", "googlecalendar", "evt-1"),
                    ([60, 15], [60]),
                )

                # Unchanged hash preserves reminded_offsets.
                store.upsert_and_diff_events("personal", [item_v1], now)
                self.assertEqual(
                    store.get_item_reminder_state("personal", "googlecalendar", "evt-1"),
                    ([60, 15], [60]),
                )

                # Changed hash (start time moved) resets reminded_offsets so reminders fire again.
                item_v2 = InboxItem(
                    source="googlecalendar",
                    item_id="evt-1",
                    kind="calendar_event",
                    snapshot_hash=compute_snapshot_hash({"start": "2026-12-15T12:00:00+00:00"}),
                    metadata={"start": "2026-12-15T12:00:00+00:00", "summary": "Dentist"},
                )
                store.upsert_and_diff_events("personal", [item_v2], now)
                self.assertEqual(
                    store.get_item_reminder_state("personal", "googlecalendar", "evt-1"),
                    ([60, 15], []),
                )

    def test_source_state_lifecycle_and_list_active_future_items(self) -> None:
        with WaltzStore(":memory:") as store:
            t0 = "2026-12-16T08:00:00+00:00"
            t1 = "2026-12-16T08:10:00+00:00"
            t2 = "2026-12-16T08:20:00+00:00"
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("gmail", "googlecalendar"),
                ),
                t0,
            )

            store.record_source_poll_result(
                "personal", "gmail", ok=True, now_iso=t0, mark_seeded=True
            )
            store.record_source_poll_result(
                "personal",
                "googlecalendar",
                ok=False,
                now_iso=t0,
                error="CONNECTION_REQUIRED",
                mark_seeded=False,
            )
            # Subsequent error on gmail preserves seeded_at and last_ok_at.
            store.record_source_poll_result(
                "personal",
                "gmail",
                ok=False,
                now_iso=t1,
                error="TIMEOUT",
            )
            states = store.get_source_states("personal")
            self.assertEqual(states["gmail"]["seeded_at"], t0)
            self.assertEqual(states["gmail"]["last_ok_at"], t0)
            self.assertEqual(states["gmail"]["last_error_at"], t1)
            self.assertEqual(states["gmail"]["last_error"], "TIMEOUT")
            self.assertIsNone(states["googlecalendar"]["seeded_at"])
            self.assertIsNone(states["googlecalendar"]["last_ok_at"])
            self.assertEqual(states["googlecalendar"]["last_error_at"], t0)
            self.assertEqual(states["googlecalendar"]["last_error"], "CONNECTION_REQUIRED")

            # Recovery clears last_error and sets seeded_at when mark_seeded=True.
            store.record_source_poll_result(
                "personal", "googlecalendar", ok=True, now_iso=t2, mark_seeded=True
            )
            status = store.route_status("personal")
            self.assertEqual(status["source_states"]["googlecalendar"]["seeded_at"], t2)
            self.assertEqual(status["source_states"]["googlecalendar"]["last_ok_at"], t2)
            self.assertEqual(status["source_states"]["googlecalendar"]["last_error"], "")

            # list_active_future_items filters by window, kind, source, and status != removed.
            store.upsert_and_diff_events(
                "personal",
                [
                    InboxItem(
                        source="googlecalendar",
                        item_id="evt-past",
                        kind="calendar_event",
                        snapshot_hash=compute_snapshot_hash({"id": "evt-past"}),
                        metadata={"start": "2026-12-16T08:00:00Z", "summary": "Past"},
                    ),
                    InboxItem(
                        source="googlecalendar",
                        item_id="evt-active",
                        kind="calendar_event",
                        snapshot_hash=compute_snapshot_hash({"id": "evt-active"}),
                        metadata={"start": "2026-12-16T10:00:00Z", "summary": "Active"},
                    ),
                    InboxItem(
                        source="googlecalendar",
                        item_id="evt-removed",
                        kind="calendar_event",
                        snapshot_hash=compute_snapshot_hash({"id": "evt-removed"}),
                        metadata={
                            "start": "2026-12-16T11:00:00Z",
                            "summary": "Removed",
                            "status": "removed",
                        },
                    ),
                    InboxItem(
                        source="googlecalendar",
                        item_id="evt-far",
                        kind="calendar_event",
                        snapshot_hash=compute_snapshot_hash({"id": "evt-far"}),
                        metadata={"start": "2026-12-18T10:00:00Z", "summary": "Far"},
                    ),
                ],
                t0,
            )
            future = store.list_active_future_items(
                "personal",
                "googlecalendar",
                kind="calendar_event",
                after_utc=datetime(2026, 12, 16, 8, 0, tzinfo=UTC),
                before_utc=datetime(2026, 12, 17, 8, 0, tzinfo=UTC),
            )
            self.assertEqual([item.item_id for item in future], ["evt-active"])

    def test_upsert_and_diff_events_respects_seeded_at_by_source(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-16T09:00:00+00:00"
            seed_dt = datetime(2026, 12, 16, 8, 0, tzinfo=UTC)
            gmail_old = InboxItem(
                source="gmail",
                item_id="m-old",
                kind="email_message",
                snapshot_hash=compute_snapshot_hash({"id": "m-old"}),
                metadata={"timestamp": "2026-12-16T07:00:00Z"},
            )
            cal_recovered = InboxItem(
                source="googlecalendar",
                item_id="e-rec",
                kind="calendar_event",
                snapshot_hash=compute_snapshot_hash({"id": "e-rec"}),
                metadata={"timestamp": "2026-12-16T07:00:00Z"},
            )
            statuses: dict[tuple[str, str], str] = {}
            changed = store.upsert_and_diff_events(
                "personal",
                [gmail_old, cal_recovered],
                now,
                seeded_at=seed_dt,
                seeded_at_by_source={"gmail": seed_dt, "googlecalendar": None},
                statuses_out=statuses,
            )
            self.assertEqual([item.item_id for item in changed], ["e-rec"])
            self.assertEqual(statuses[("gmail", "m-old")], "historical_absorbed")
            self.assertEqual(statuses[("googlecalendar", "e-rec")], "changed")

    def test_in_latest_poll_migration_and_tracking(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy.db"
            # Create a legacy inbox_events table without in_latest_poll.
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE inbox_events (
                    route_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    snapshot_hash TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    reported_hash TEXT,
                    triaged_silent_hash TEXT,
                    PRIMARY KEY (route_id, source, item_id)
                );
                INSERT INTO inbox_events (
                    route_id, source, item_id, snapshot_hash, kind,
                    metadata_json, first_seen_at, last_seen_at
                ) VALUES (
                    'personal', 'gmail', 'legacy-1', 'abcd1234abcd1234', 'email_message',
                    '{"subject": "Legacy"}', '2026-12-16T08:00:00+00:00',
                    '2026-12-16T08:00:00+00:00'
                );
                """
            )
            conn.commit()
            conn.close()

            with WaltzStore(db_path) as store:
                # Migrated legacy rows default to in_latest_poll = 0 (no spurious vanished alerts).
                self.assertEqual(store.list_latest_poll_items("personal", "gmail"), [])

                t1 = "2026-12-16T09:00:00+00:00"
                store.upsert_and_diff_events(
                    "personal",
                    [
                        InboxItem(
                            source="gmail",
                            item_id="m-active",
                            kind="email_message",
                            snapshot_hash=compute_snapshot_hash({"id": "m-active"}),
                            metadata={"subject": "Active"},
                        ),
                        InboxItem(
                            source="gmail",
                            item_id="m-deleted",
                            kind="email_message",
                            snapshot_hash=compute_snapshot_hash({"id": "m-deleted"}),
                            metadata={"subject": "Deleted", "status": "deleted"},
                        ),
                        InboxItem(
                            source="gmail",
                            item_id="m-vanished",
                            kind="email_message",
                            snapshot_hash=compute_snapshot_hash({"id": "m-vanished"}),
                            metadata={"subject": "Vanished", "status": "vanished"},
                        ),
                        InboxItem(
                            source="googlecalendar",
                            item_id="evt-1",
                            kind="calendar_event",
                            snapshot_hash=compute_snapshot_hash({"id": "evt-1"}),
                            metadata={"summary": "Meeting"},
                        ),
                    ],
                    t1,
                )
                store.set_items_in_latest_poll(
                    "personal", "gmail", {"m-active", "m-deleted", "m-vanished"}
                )
                store.set_items_in_latest_poll("personal", "googlecalendar", {"evt-1"})

                # list_latest_poll_items filters out inactive statuses (deleted/vanished).
                gmail_latest = store.list_latest_poll_items("personal", "gmail")
                self.assertEqual([item.item_id for item in gmail_latest], ["m-active"])

                # Updating gmail leaves googlecalendar untouched.
                store.set_items_in_latest_poll("personal", "gmail", set())
                self.assertEqual(store.list_latest_poll_items("personal", "gmail"), [])
                cal_latest = store.list_latest_poll_items("personal", "googlecalendar")
                self.assertEqual([item.item_id for item in cal_latest], ["evt-1"])

    def test_get_inbox_event_and_timer_item_columns_roundtrip(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-19T10:00:00+00:00"
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="discord:1"),
                now,
            )
            item = InboxItem(
                source="gmail",
                item_id="msg-42",
                kind="email",
                snapshot_hash="hash-v1",
                metadata={"subject": "Flight itinerary", "sender": "airline@example.com"},
            )
            store.upsert_and_diff_events("personal", [item], now)

            fetched = store.get_inbox_event("personal", "gmail", "msg-42")
            self.assertIsNotNone(fetched)
            assert fetched is not None
            self.assertEqual(fetched.snapshot_hash, "hash-v1")
            self.assertEqual(fetched.metadata["subject"], "Flight itinerary")

            # Case-insensitive source fallback
            fetched_ci = store.get_inbox_event("personal", "GMAIL", "msg-42")
            self.assertIsNotNone(fetched_ci)
            assert fetched_ci is not None
            self.assertEqual(fetched_ci.source, "gmail")

            # Missing item
            self.assertIsNone(store.get_inbox_event("personal", "gmail", "missing"))

            snapshot = {
                "source": "gmail",
                "item_id": "msg-42",
                "kind": "email",
                "snapshot_hash": "hash-v1",
                "captured_at": now,
                "found": True,
                "metadata": item.metadata,
            }
            timer = store.add_timer(
                "personal",
                "followup",
                "2026-12-19T11:00:00+00:00",
                "Check flight reply",
                payload={"note": "urgent"},
                created_at=now,
                item_source="gmail",
                item_id="msg-42",
                item_snapshot=snapshot,
            )
            self.assertEqual(timer.item_source, "gmail")
            self.assertEqual(timer.item_id, "msg-42")
            self.assertEqual(timer.item_snapshot, snapshot)

            listed = store.list_timers("personal", status="pending")
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0].item_source, "gmail")
            self.assertEqual(listed[0].item_id, "msg-42")
            self.assertEqual(listed[0].item_snapshot, snapshot)

            status = store.route_status("personal")
            self.assertEqual(status["active_timers"][0]["item_source"], "gmail")
            self.assertEqual(status["active_timers"][0]["item_id"], "msg-42")
            self.assertEqual(status["active_timers"][0]["item_snapshot"], snapshot)


if __name__ == "__main__":
    unittest.main()
