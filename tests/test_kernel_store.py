"""Offline unit tests for waltz.kernel.store and waltz.kernel.models."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from waltz.kernel.models import (
    InboxItem,
    RouteConfig,
    SourceError,
    compute_snapshot_hash,
)
from waltz.kernel.store import WaltzStore, format_utc_timestamp


class TestSnapshotHash(unittest.TestCase):
    def test_deterministic_16_char_lowercase_hex(self) -> None:
        h1 = compute_snapshot_hash({"b": 2, "a": 1, "nested": {"y": True, "x": "ok"}})
        h2 = compute_snapshot_hash({"nested": {"x": "ok", "y": True}, "a": 1, "b": 2})
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 16)
        self.assertEqual(h1, h1.lower())
        int(h1, 16)

    def test_distinct_fields_produce_distinct_hashes(self) -> None:
        h1 = compute_snapshot_hash({"id": "evt-1", "updated": "2026-12-14T10:00:00Z"})
        h2 = compute_snapshot_hash({"id": "evt-1", "updated": "2026-12-14T10:05:00Z"})
        self.assertNotEqual(h1, h2)


class TestWaltzStore(unittest.TestCase):
    def test_schema_and_wal_mode_on_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "state" / "waltz.db"
            with WaltzStore(db_path) as store:
                self.assertTrue(db_path.exists())
                # Verify WAL mode and all five canonical tables directly via sqlite3.
                conn = sqlite3.connect(str(db_path))
                try:
                    mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
                    self.assertEqual(mode.lower(), "wal")
                    tables = {
                        row[0]
                        for row in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }
                    self.assertTrue(
                        {"routes", "inbox_events", "timers", "outbox", "runs"}.issubset(tables)
                    )
                finally:
                    conn.close()
                # Confirm store is usable before context exit.
                self.assertEqual(store.list_routes(), [])

    def test_route_upsert_preserves_seed_and_daily_brief_date(self) -> None:
        with WaltzStore(":memory:") as store:
            t0 = "2026-12-14T09:00:00+00:00"
            t1 = "2026-12-14T10:00:00+00:00"
            cfg = RouteConfig(
                route_id="personal",
                session_key="discord:channel:1",
                sources=("gmail", "googlecalendar"),
                poll_interval_sec=300,
                daily_brief_time="08:00",
                timezone="Asia/Tokyo",
            )
            store.upsert_route(cfg, t0)
            store.mark_seeded("personal", t0)
            store.update_last_daily_brief_date("personal", "2026-12-14", t0)

            updated_cfg = RouteConfig(
                route_id="personal",
                session_key="discord:channel:2",
                sources=("gmail",),
                poll_interval_sec=600,
                daily_brief_time="09:00",
                timezone="UTC",
            )
            store.upsert_route(updated_cfg, t1)

            loaded = store.get_route("personal")
            self.assertEqual(loaded, updated_cfg)
            meta = store.get_route_meta("personal")
            self.assertIsNotNone(meta)
            assert meta is not None
            self.assertEqual(meta["seeded_at"], t0)
            self.assertEqual(meta["last_daily_brief_date"], "2026-12-14")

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
            # First time seen -> changed.
            changed = store.upsert_and_diff_events("personal", [item_v1], now)
            self.assertEqual(changed, [item_v1])

            # Still uncommitted -> remains changed on next diff.
            changed_again = store.upsert_and_diff_events("personal", [item_v1], now)
            self.assertEqual(changed_again, [item_v1])

            # Marked triaged silent -> suppressed for same hash.
            store.mark_events_triaged_silent("personal", [item_v1])
            self.assertEqual(store.upsert_and_diff_events("personal", [item_v1], now), [])

            # Snapshot hash changes -> detected as changed again.
            item_v2 = InboxItem(
                source="gmail",
                item_id="msg-1",
                kind="email",
                snapshot_hash=compute_snapshot_hash({"id": "msg-1", "v": 2}),
                metadata={"subject": "Hello (updated)"},
            )
            self.assertEqual(store.upsert_and_diff_events("personal", [item_v2], now), [item_v2])

            # Marked reported -> suppressed for same hash.
            store.mark_events_reported("personal", [item_v2])
            self.assertEqual(store.upsert_and_diff_events("personal", [item_v2], now), [])

    def test_timers_due_filtering_and_completion(self) -> None:
        with WaltzStore(":memory:") as store:
            created = "2026-12-14T08:00:00+00:00"
            t_due = store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T09:00:00Z",
                title="Check flight status",
                payload={"flight": "NH101"},
                created_at=created,
            )
            t_future = store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T12:00:00+00:00",
                title="Afternoon check",
                created_at=created,
            )

            now = datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC)
            due = store.get_due_timers("personal", now)
            self.assertEqual([t.id for t in due], [t_due.id])

            store.complete_timers("personal", [t_due.id], format_utc_timestamp(now))
            self.assertEqual(store.get_due_timers("personal", now), [])
            pending = store.list_timers("personal", status="pending")
            self.assertEqual([t.id for t in pending], [t_future.id])

    def test_outbox_idempotency_and_route_status(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-14T10:00:00+00:00"
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="sess-p"),
                now,
            )
            store.upsert_route(
                RouteConfig(route_id="work", session_key="sess-w"),
                now,
            )

            self.assertTrue(store.insert_outbox("personal", "abc123", "summary 1", now))
            self.assertFalse(store.insert_outbox("personal", "abc123", "summary 1", now))
            self.assertTrue(store.has_outbox_digest("personal", "abc123"))
            self.assertFalse(store.has_outbox_digest("work", "abc123"))
            self.assertTrue(store.insert_outbox("work", "abc123", "summary work", now))

            store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T11:00:00+00:00",
                title="Follow up",
                created_at=now,
            )
            store.record_run(
                "personal",
                trigger="poll",
                started_at=now,
                finished_at=now,
                changed_events=1,
                due_timers=0,
                decision="DELIVERED",
                source_errors=[SourceError(source="gmail", error="CONNECTION_REQUIRED")],
            )

            status = store.route_status("personal")
            self.assertEqual(status["route"]["route_id"], "personal")
            self.assertEqual(len(status["active_timers"]), 1)
            self.assertEqual(len(status["recent_runs"]), 1)
            self.assertEqual(
                status["source_errors"],
                [{"source": "gmail", "error": "CONNECTION_REQUIRED"}],
            )

    def test_delete_route_cleans_all_tables_and_handles_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "waltz.db"
            now = "2026-12-14T10:00:00+00:00"
            with WaltzStore(db_path) as store:
                for route_id in ("personal", "work"):
                    store.upsert_route(
                        RouteConfig(route_id=route_id, session_key=f"sess-{route_id}"),
                        now,
                    )
                    store.upsert_and_diff_events(
                        route_id,
                        [
                            InboxItem(
                                source="gmail",
                                item_id=f"msg-{route_id}",
                                kind="email",
                                snapshot_hash=compute_snapshot_hash({"id": route_id}),
                                metadata={"subject": route_id},
                            )
                        ],
                        now,
                    )
                    store.add_timer(
                        route_id=route_id,
                        kind="followup",
                        due_at="2026-12-14T11:00:00+00:00",
                        title=f"Timer {route_id}",
                        created_at=now,
                    )
                    store.insert_outbox(route_id, f"hash-{route_id}", "summary", now)
                    store.record_run(
                        route_id,
                        trigger="poll",
                        started_at=now,
                        finished_at=now,
                        changed_events=1,
                        due_timers=0,
                        decision="DELIVERED",
                        source_errors=[],
                    )

                self.assertTrue(store.delete_route("personal"))
                self.assertFalse(store.delete_route("personal"))
                self.assertFalse(store.delete_route("unknown"))
                self.assertIsNone(store.get_route("personal"))
                self.assertIsNotNone(store.get_route("work"))

            conn = sqlite3.connect(str(db_path))
            try:
                for table in ("routes", "inbox_events", "timers", "outbox", "runs"):
                    personal_cnt = conn.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE route_id = ?",
                        ("personal",),
                    ).fetchone()[0]
                    work_cnt = conn.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE route_id = ?",
                        ("work",),
                    ).fetchone()[0]
                    self.assertEqual(personal_cnt, 0, f"Expected 0 personal rows in {table}")
                    self.assertEqual(work_cnt, 1, f"Expected 1 work row in {table}")
            finally:
                conn.close()

    def test_cancel_timer_updates_pending_and_ignores_non_pending_or_missing(self) -> None:
        with WaltzStore(":memory:") as store:
            created = "2026-12-14T08:00:00+00:00"
            done_at = "2026-12-14T09:00:00+00:00"
            cancelled_at = "2026-12-14T09:30:00+00:00"
            t_pending = store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T11:00:00+00:00",
                title="Cancel me",
                created_at=created,
            )
            t_done = store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T08:30:00+00:00",
                title="Already done",
                created_at=created,
            )
            store.complete_timers("personal", [t_done.id], done_at)

            # Wrong route_id or missing timer -> False.
            self.assertFalse(store.cancel_timer("work", t_pending.id, cancelled_at))
            self.assertFalse(store.cancel_timer("personal", "missing-id", cancelled_at))
            # Already completed timer -> False.
            self.assertFalse(store.cancel_timer("personal", t_done.id, cancelled_at))

            # Pending timer -> True, moves to cancelled with completed_at set.
            self.assertTrue(store.cancel_timer("personal", t_pending.id, cancelled_at))
            # Cancelling again -> False.
            self.assertFalse(store.cancel_timer("personal", t_pending.id, cancelled_at))

            self.assertEqual(store.list_timers("personal", status="pending"), [])
            cancelled = store.list_timers("personal", status="cancelled")
            self.assertEqual(len(cancelled), 1)
            self.assertEqual(cancelled[0].id, t_pending.id)
            self.assertEqual(cancelled[0].status, "cancelled")
            self.assertEqual(cancelled[0].completed_at, cancelled_at)

    def test_legacy_db_auto_migrates_settings_and_manual_wake(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy_waltz.db"
            # Create a legacy routes table WITHOUT settings_json or pending_manual_wake.
            conn = sqlite3.connect(str(db_path))
            try:
                conn.executescript(
                    """
                    CREATE TABLE routes (
                        route_id TEXT PRIMARY KEY,
                        session_key TEXT NOT NULL,
                        sources_json TEXT NOT NULL,
                        poll_interval_sec INTEGER NOT NULL DEFAULT 600,
                        daily_brief_time TEXT,
                        timezone TEXT NOT NULL DEFAULT 'UTC',
                        last_daily_brief_date TEXT,
                        seeded_at TEXT,
                        updated_at TEXT NOT NULL
                    );
                    INSERT INTO routes (
                        route_id, session_key, sources_json, poll_interval_sec,
                        daily_brief_time, timezone, last_daily_brief_date, seeded_at, updated_at
                    ) VALUES (
                        'legacy', 'telegram:dm:99', '["gmail"]', 300,
                        '08:00', 'Asia/Tokyo', '2026-12-13', '2026-12-12T00:00:00+00:00',
                        '2026-12-13T00:00:00+00:00'
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

            with WaltzStore(db_path) as store:
                route = store.get_route("legacy")
                self.assertIsNotNone(route)
                assert route is not None
                self.assertEqual(route.session_key, "telegram:dm:99")
                self.assertEqual(route.sources, ("gmail",))
                self.assertEqual(route.poll_interval_sec, 300)
                self.assertTrue(route.settings["triage_enabled"])
                self.assertEqual(route.settings["source_configs"], {})
                self.assertEqual(
                    route.settings["quiet_hours"],
                    {"enabled": False, "start": "23:00", "end": "07:00"},
                )
                self.assertEqual(route.settings["custom_instructions"], "")

                meta = store.get_route_meta("legacy")
                assert meta is not None
                self.assertFalse(meta["pending_manual_wake"])
                self.assertEqual(meta["seeded_at"], "2026-12-12T00:00:00+00:00")
                self.assertEqual(meta["last_daily_brief_date"], "2026-12-13")

                # Manual wake request & atomic consume.
                self.assertFalse(store.request_manual_wake("missing"))
                self.assertTrue(store.request_manual_wake("legacy"))
                meta_queued = store.get_route_meta("legacy")
                assert meta_queued is not None
                self.assertTrue(meta_queued["pending_manual_wake"])
                self.assertTrue(store.consume_manual_wake("legacy"))
                self.assertFalse(store.consume_manual_wake("legacy"))
                meta_cleared = store.get_route_meta("legacy")
                assert meta_cleared is not None
                self.assertFalse(meta_cleared["pending_manual_wake"])


if __name__ == "__main__":
    unittest.main()
