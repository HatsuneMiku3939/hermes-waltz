"""Offline unit tests for waltz.kernel.store and waltz.kernel.models."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from waltz.kernel.models import (
    DEFAULT_BRIEF_INSTRUCTIONS,
    DEFAULT_TRIAGE_INSTRUCTIONS,
    InboxItem,
    RouteConfig,
    SourceError,
    TriageDecision,
    compute_snapshot_hash,
    format_duration_minutes,
    normalize_remind_before_map,
    parse_duration_minutes,
    parse_remind_before_durations,
)
from waltz.kernel.store import WaltzStore, bound_followup_metadata, format_utc_timestamp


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
                        {
                            "routes",
                            "inbox_events",
                            "timers",
                            "outbox",
                            "runs",
                            "triage_results",
                            "source_state",
                        }.issubset(tables)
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
                    store.save_triage_result(
                        f"{route_id}:tok123",
                        route_id,
                        "full",
                        TriageDecision(
                            should_notify=True,
                            urgency="high",
                            reason="important",
                            selected_item_ids=(f"msg-{route_id}",),
                        ),
                        now,
                    )
                    store.record_source_poll_result(
                        route_id,
                        "gmail",
                        ok=True,
                        now_iso=now,
                        mark_seeded=True,
                    )

                self.assertTrue(store.delete_route("personal"))
                self.assertFalse(store.delete_route("personal"))
                self.assertFalse(store.delete_route("unknown"))
                self.assertIsNone(store.get_route("personal"))
                self.assertIsNotNone(store.get_route("work"))

            conn = sqlite3.connect(str(db_path))
            try:
                for table in (
                    "routes",
                    "inbox_events",
                    "timers",
                    "outbox",
                    "runs",
                    "triage_results",
                    "source_state",
                ):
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
                self.assertTrue(route.settings["daily_brief_enabled"])
                self.assertEqual(route.settings["brief_instructions"], DEFAULT_BRIEF_INSTRUCTIONS)
                self.assertEqual(route.settings["triage_instructions"], DEFAULT_TRIAGE_INSTRUCTIONS)
                self.assertNotIn("custom_instructions", route.settings)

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

    def test_legacy_runs_table_auto_migrates_trace_json_and_get_run_detail(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy_runs.db"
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
                    CREATE TABLE runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        route_id TEXT NOT NULL,
                        trigger TEXT NOT NULL,
                        started_at TEXT NOT NULL,
                        finished_at TEXT NOT NULL,
                        changed_events INTEGER NOT NULL,
                        due_timers INTEGER NOT NULL,
                        decision TEXT NOT NULL,
                        source_errors_json TEXT NOT NULL
                    );
                    INSERT INTO routes (
                        route_id, session_key, sources_json, updated_at
                    ) VALUES ('personal', 'discord:1', '["gmail"]', '2026-12-14T00:00:00+00:00');
                    INSERT INTO runs (
                        route_id, trigger, started_at, finished_at,
                        changed_events, due_timers, decision, source_errors_json
                    ) VALUES (
                        'personal', 'poll', '2026-12-14T08:00:00+00:00',
                        '2026-12-14T08:00:01+00:00', 0, 0, 'SILENT', '[]'
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

            with WaltzStore(db_path) as store:
                # Legacy run migrated with empty trace_json -> has_trace is False.
                legacy_detail = store.get_run_detail("personal", 1)
                self.assertIsNotNone(legacy_detail)
                assert legacy_detail is not None
                self.assertEqual(legacy_detail["decision"], "SILENT")
                self.assertEqual(legacy_detail["trace"], {})

                # New run with trace -> has_trace is True and get_run_detail parses it.
                sample_trace = {
                    "sources_polled": ["gmail"],
                    "fetched_count": 1,
                    "triage": {"ran": True, "notify": False, "reason": "newsletter"},
                }
                new_id = store.record_run(
                    "personal",
                    trigger="poll",
                    started_at="2026-12-14T09:00:00+00:00",
                    finished_at="2026-12-14T09:00:02+00:00",
                    changed_events=1,
                    due_timers=0,
                    decision="TRIAGED_SILENT",
                    source_errors=[],
                    trace=sample_trace,
                )

                detail = store.get_run_detail("personal", new_id)
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail["id"], new_id)
                self.assertEqual(detail["trace"], sample_trace)

                # Unknown route or run_id -> None.
                self.assertIsNone(store.get_run_detail("personal", 9999))
                self.assertIsNone(store.get_run_detail("other-route", new_id))

                # route_status exposes id, has_trace, fetched_items, and total_runs.
                status = store.route_status("personal")
                self.assertEqual(status["total_runs"], 2)
                runs_by_id = {run["id"]: run for run in status["recent_runs"]}
                self.assertFalse(runs_by_id[1]["has_trace"])
                self.assertIsNone(runs_by_id[1]["fetched_items"])
                self.assertTrue(runs_by_id[new_id]["has_trace"])
                self.assertEqual(runs_by_id[new_id]["fetched_items"], 1)

    def test_list_runs_pagination_and_route_status_total_runs(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-14T10:00:00+00:00"
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="sess-p"),
                now,
            )
            store.upsert_route(
                RouteConfig(route_id="other", session_key="sess-o"),
                now,
            )
            # Record 5 runs for "personal" and 1 for "other".
            personal_ids: list[int] = []
            for idx in range(5):
                run_id = store.record_run(
                    "personal",
                    trigger="poll",
                    started_at=f"2026-12-14T10:0{idx}:00+00:00",
                    finished_at=f"2026-12-14T10:0{idx}:01+00:00",
                    changed_events=idx,
                    due_timers=0,
                    decision="SILENT" if idx % 2 == 0 else "DELIVERED",
                    source_errors=[],
                    trace={"fetched_count": idx} if idx == 4 else None,
                )
                personal_ids.append(run_id)

            store.record_run(
                "other",
                trigger="poll",
                started_at=now,
                finished_at=now,
                changed_events=0,
                due_timers=0,
                decision="SILENT",
                source_errors=[],
            )

            # Page 1: newest 2 runs
            page1, total1 = store.list_runs("personal", limit=2, offset=0)
            self.assertEqual(total1, 5)
            self.assertEqual([r["id"] for r in page1], [personal_ids[4], personal_ids[3]])
            self.assertTrue(page1[0]["has_trace"])
            self.assertEqual(page1[0]["fetched_items"], 4)
            self.assertFalse(page1[1]["has_trace"])
            self.assertIsNone(page1[1]["fetched_items"])

            # Page 2: next 2 runs
            page2, total2 = store.list_runs("personal", limit=2, offset=2)
            self.assertEqual(total2, 5)
            self.assertEqual([r["id"] for r in page2], [personal_ids[2], personal_ids[1]])

            # Page 3: final 1 run
            page3, total3 = store.list_runs("personal", limit=2, offset=4)
            self.assertEqual(total3, 5)
            self.assertEqual([r["id"] for r in page3], [personal_ids[0]])

            # Past end: empty slice, total still 5
            page4, total4 = store.list_runs("personal", limit=2, offset=10)
            self.assertEqual(total4, 5)
            self.assertEqual(page4, [])

            # route_status includes total_runs even when recent_runs_limit truncates recent_runs
            status = store.route_status("personal", recent_runs_limit=2)
            self.assertEqual(status["total_runs"], 5)
            self.assertEqual(len(status["recent_runs"]), 2)
            self.assertEqual(
                [r["id"] for r in status["recent_runs"]],
                [personal_ids[4], personal_ids[3]],
            )

    def test_triage_results_save_replace_and_get(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-14T10:00:00+00:00"
            self.assertIsNone(store.get_triage_result("personal:missing"))

            initial = TriageDecision(
                should_notify=False,
                urgency="low",
                reason="newsletter archived",
                brief_hint="",
                selected_item_ids=(),
            )
            store.save_triage_result("personal:tok1", "personal", "full", initial, now)
            loaded = store.get_triage_result("personal:tok1")
            self.assertEqual(loaded, initial)

            updated = TriageDecision(
                should_notify=True,
                urgency="high",
                reason="urgent flight delay",
                brief_hint="Gate changed to B12",
                selected_item_ids=("msg-1", "msg-2"),
                remind_before={"evt-1": [60, 30]},
            )
            store.save_triage_result("personal:tok1", "personal", "light", updated, now)
            reloaded = store.get_triage_result("personal:tok1")
            self.assertEqual(reloaded, updated)

    def test_remind_before_duration_parsing_and_formatting(self) -> None:
        self.assertEqual(parse_duration_minutes("1h30m"), 90)
        self.assertEqual(parse_duration_minutes("1h 30m"), 90)
        self.assertEqual(parse_duration_minutes("45m"), 45)
        self.assertEqual(parse_duration_minutes("2d"), 2880)
        self.assertEqual(parse_duration_minutes("2d 4h"), 3120)
        self.assertEqual(parse_duration_minutes("30"), 30)
        self.assertEqual(parse_duration_minutes(30), 30)
        for bad in ("", "invalid", "-5m", "0m", 0, True, None, 525_601):
            with self.assertRaises(ValueError):
                parse_duration_minutes(bad)

        self.assertEqual(parse_remind_before_durations("1h, 30m"), [60, 30])
        self.assertEqual(parse_remind_before_durations("1h 30m"), [90])
        self.assertEqual(parse_remind_before_durations("1h30m"), [90])
        self.assertEqual(parse_remind_before_durations(["1d", "15m"]), [1440, 15])
        self.assertEqual(parse_remind_before_durations(30), [30])
        self.assertEqual(parse_remind_before_durations("30"), [30])
        self.assertEqual(
            parse_remind_before_durations(
                ["1h", "60m", "invalid", "-5m", "0m", "8d", 10081, 0, True, None]
            ),
            [60],
        )
        self.assertEqual(parse_remind_before_durations(None), [])
        self.assertEqual(parse_remind_before_durations(True), [])

        self.assertEqual(format_duration_minutes(90), "1h30m")
        self.assertEqual(format_duration_minutes(60), "1h")
        self.assertEqual(format_duration_minutes(30), "30m")
        self.assertEqual(format_duration_minutes(1440), "1d")

        self.assertEqual(
            normalize_remind_before_map(
                {
                    "evt-1": ["30m", "1h", "bad"],
                    "evt-2": ["invalid"],
                    "  ": ["15m"],
                }
            ),
            {"evt-1": [60, 30]},
        )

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

    def test_legacy_outbox_table_migration_defaults_existing_rows_to_sent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy_outbox.db"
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
                    CREATE TABLE outbox (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        route_id TEXT NOT NULL,
                        digest_hash TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        UNIQUE (route_id, digest_hash)
                    );
                    INSERT INTO routes (
                        route_id, session_key, sources_json, updated_at
                    ) VALUES ('personal', 'discord:1', '["gmail"]', '2026-12-15T08:00:00+00:00');
                    INSERT INTO outbox (
                        route_id, digest_hash, summary, created_at
                    ) VALUES (
                        'personal', 'legacyhash123456', 'legacy summary',
                        '2026-12-15T09:00:00+00:00'
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

            with WaltzStore(db_path) as store:
                now = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
                self.assertTrue(store.has_outbox_digest("personal", "legacyhash123456"))
                self.assertEqual(
                    store.get_outbox_status("personal", "legacyhash123456"),
                    "sent",
                )
                self.assertFalse(store.has_due_outbox("personal", now))
                rows = store.list_outbox("personal")
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0].status, "sent")
                self.assertEqual(rows[0].attempts, 0)
                self.assertEqual(rows[0].payload_data, {})
                self.assertEqual(store.route_status("personal")["pending_outbox_count"], 0)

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

    def test_prune_history_deletes_aged_logs_and_preserves_active_state(self) -> None:
        with WaltzStore(":memory:") as store:
            now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
            old_ts = "2026-11-01T12:00:00Z"  # 45 days old (Z suffix)
            old_ts_offset = "2026-11-10T12:00:00+00:00"  # 36 days old (+00:00 suffix)
            recent_ts = "2026-12-10T12:00:00+00:00"  # 6 days old

            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:dm:1",
                    sources=("gmail",),
                ),
                old_ts_offset,
            )
            store.record_source_poll_result(
                "personal",
                "gmail",
                ok=True,
                now_iso=old_ts_offset,
                mark_seeded=True,
            )
            store.upsert_and_diff_events(
                "personal",
                [
                    InboxItem(
                        source="gmail",
                        item_id="msg-1",
                        kind="email_message",
                        snapshot_hash=compute_snapshot_hash({"id": "msg-1"}),
                        metadata={"subject": "Keep me"},
                    )
                ],
                old_ts_offset,
            )
            store.add_timer(
                "personal",
                "followup",
                "2026-12-17T12:00:00+00:00",
                "Keep pending timer",
                created_at=old_ts_offset,
                timer_id="timer-pending",
            )
            store.add_timer(
                "personal",
                "followup",
                "2026-12-17T13:00:00+00:00",
                "Keep delivering timer",
                created_at=old_ts_offset,
                timer_id="timer-delivering",
            )
            store.enqueue_outbox(
                "personal",
                digest_hash="digest-pending-old",
                summary="Old pending outbox",
                payload_data={"timer_ids": ["timer-delivering"]},
                now_iso=old_ts_offset,
                expires_at="2026-12-18T12:00:00+00:00",
                items=[],
                timer_ids=["timer-delivering"],
            )

            # Old terminal outbox rows (sent and expired) + recent sent outbox row.
            store.insert_outbox("personal", "digest-sent-old", "Old sent", old_ts)
            expired_rec = store.enqueue_outbox(
                "personal",
                digest_hash="digest-expired-old",
                summary="Old expired",
                payload_data={},
                now_iso=old_ts_offset,
                expires_at="2026-11-11T12:00:00+00:00",
                items=[],
                timer_ids=[],
            )
            assert expired_rec is not None
            store.expire_stale_outbox(
                "personal",
                datetime(2026, 11, 12, 0, 0, tzinfo=UTC),
                "2026-11-12T00:00:00+00:00",
            )
            store.insert_outbox("personal", "digest-sent-recent", "Recent sent", recent_ts)

            # Aged and recent runs.
            store.record_run(
                "personal",
                trigger="poll",
                started_at=old_ts,
                finished_at=old_ts,
                changed_events=0,
                due_timers=0,
                decision="SILENT",
                source_errors=[],
            )
            store.record_run(
                "personal",
                trigger="poll",
                started_at=old_ts_offset,
                finished_at=old_ts_offset,
                changed_events=1,
                due_timers=0,
                decision="DELIVERED",
                source_errors=[],
            )
            store.record_run(
                "personal",
                trigger="poll",
                started_at=recent_ts,
                finished_at=recent_ts,
                changed_events=1,
                due_timers=0,
                decision="DELIVERED",
                source_errors=[],
            )

            # Aged and recent triage results.
            decision = TriageDecision(
                should_notify=False,
                urgency="low",
                reason="routine",
                selected_item_ids=(),
            )
            store.save_triage_result("tok-old", "personal", "full", decision, old_ts)
            store.save_triage_result("tok-recent", "personal", "full", decision, recent_ts)

            # retention_days=0 is a strict no-op.
            noop = store.prune_history(retention_days=0, now_utc=now)
            self.assertEqual(noop, {"runs": 0, "triage_results": 0, "outbox": 0})
            _, total_before = store.list_runs("personal", limit=10)
            self.assertEqual(total_before, 3)

            # Prune with retention_days=30.
            pruned = store.prune_history(retention_days=30, now_utc=now)
            self.assertEqual(pruned, {"runs": 2, "triage_results": 1, "outbox": 2})

            # Recent records remain.
            recent_runs, total_after = store.list_runs("personal", limit=10)
            self.assertEqual(total_after, 1)
            self.assertEqual(recent_runs[0]["started_at"], recent_ts)
            self.assertIsNone(store.get_triage_result("tok-old"))
            self.assertIsNotNone(store.get_triage_result("tok-recent"))
            self.assertIsNone(store.get_outbox_status("personal", "digest-sent-old"))
            self.assertIsNone(store.get_outbox_status("personal", "digest-expired-old"))
            self.assertEqual(store.get_outbox_status("personal", "digest-sent-recent"), "sent")

            # Active state strictly preserved.
            self.assertIsNotNone(store.get_route("personal"))
            self.assertIn("gmail", store.get_source_states("personal"))
            self.assertEqual(store.route_status("personal")["tracked_events_count"], 1)
            self.assertEqual(
                {t.id for t in store.list_timers("personal")},
                {"timer-pending", "timer-delivering"},
            )
            self.assertEqual(
                store.get_outbox_status("personal", "digest-pending-old"),
                "pending",
            )

            # Idempotent second run deletes nothing.
            self.assertEqual(
                store.prune_history(retention_days=30, now_utc=now),
                {"runs": 0, "triage_results": 0, "outbox": 0},
            )

    def test_route_summary_stats_computes_24h_and_7d_windows(self) -> None:
        with WaltzStore(":memory:") as store:
            now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:dm:1",
                    sources=("gmail",),
                ),
                format_utc_timestamp(now),
            )
            # 2 pending outbox rows + 1 sent outbox row.
            store.enqueue_outbox(
                "personal",
                digest_hash="p1",
                summary="Pending 1",
                payload_data={},
                now_iso=format_utc_timestamp(now),
                expires_at=None,
                items=[],
                timer_ids=[],
            )
            store.enqueue_outbox(
                "personal",
                digest_hash="p2",
                summary="Pending 2",
                payload_data={},
                now_iso=format_utc_timestamp(now),
                expires_at=None,
                items=[],
                timer_ids=[],
            )
            store.insert_outbox("personal", "s1", "Sent 1", format_utc_timestamp(now))

            # Within 24h: 1 DELIVERED, 1 SILENT, 1 TRIAGED_SILENT (with source error),
            # 1 DELIVERY_FAILED, 1 TRIAGE_ERROR.
            within_24h = [
                ("2026-12-16T11:00:00+00:00", "DELIVERED", []),
                ("2026-12-16T08:00:00Z", "SILENT", []),
                (
                    "2026-12-16T02:00:00+00:00",
                    "TRIAGED_SILENT",
                    [SourceError(source="gmail", error="timeout")],
                ),
                ("2026-12-15T18:00:00+00:00", "DELIVERY_FAILED", []),
                ("2026-12-15T13:00:00+00:00", "TRIAGE_ERROR", []),
            ]
            # Between 24h and 7d: 1 DELIVERED, 1 SILENT_DUPLICATE_DIGEST,
            # 1 OUTBOX_EXPIRED (with source error).
            within_7d_only = [
                ("2026-12-14T10:00:00+00:00", "DELIVERED", []),
                ("2026-12-12T10:00:00+00:00", "SILENT_DUPLICATE_DIGEST", []),
                (
                    "2026-12-10T10:00:00+00:00",
                    "OUTBOX_EXPIRED",
                    [SourceError(source="googlecalendar", error="503")],
                ),
            ]
            # Older than 7d: should be excluded from both windows.
            older_than_7d = [
                ("2026-12-01T10:00:00+00:00", "DELIVERED", []),
                ("2026-12-01T09:00:00+00:00", "DELIVERY_FAILED", []),
            ]

            for ts, dec, errs in [*within_24h, *within_7d_only, *older_than_7d]:
                store.record_run(
                    "personal",
                    trigger="poll",
                    started_at=ts,
                    finished_at=ts,
                    changed_events=0,
                    due_timers=0,
                    decision=dec,
                    source_errors=errs,
                )

            stats = store.route_summary_stats("personal", now_utc=now)
            self.assertEqual(
                stats["24h"],
                {
                    "total_runs": 5,
                    "delivered": 1,
                    "silent": 2,
                    "errors": 2,
                    "source_error_runs": 1,
                    "pending_outbox": 2,
                },
            )
            self.assertEqual(
                stats["7d"],
                {
                    "total_runs": 8,
                    "delivered": 2,
                    "silent": 3,
                    "errors": 3,
                    "source_error_runs": 2,
                    "pending_outbox": 2,
                },
            )

            status = store.route_status("personal")
            self.assertIn("summary_stats", status)
            self.assertIn("24h", status["summary_stats"])
            self.assertIn("7d", status["summary_stats"])

    def test_get_outbox_by_id_found_and_missing(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-17T08:00:00+00:00"
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="discord:1"),
                now,
            )
            self.assertIsNone(store.get_outbox_by_id(999))

            enqueued = store.enqueue_outbox(
                "personal",
                digest_hash="digest-by-id",
                summary="trigger=poll changed_events=1",
                payload_data={"trigger": "poll", "started_iso": now, "changed_items": []},
                now_iso=now,
                expires_at="2026-12-17T14:00:00+00:00",
                items=[],
                timer_ids=[],
            )
            self.assertIsNotNone(enqueued)
            assert enqueued is not None

            fetched = store.get_outbox_by_id(enqueued.id)
            self.assertIsNotNone(fetched)
            assert fetched is not None
            self.assertEqual(fetched.id, enqueued.id)
            self.assertEqual(fetched.route_id, "personal")
            self.assertEqual(fetched.digest_hash, "digest-by-id")
            self.assertEqual(fetched.status, "pending")
            self.assertEqual(fetched.payload_data["trigger"], "poll")
            self.assertIsNone(store.get_outbox_by_id(enqueued.id + 1))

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

    def test_timers_schema_migration_adds_item_columns_to_legacy_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy.db"
            conn = sqlite3.connect(db_path)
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
                CREATE TABLE timers (
                    id TEXT PRIMARY KEY,
                    route_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    title TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );
                INSERT INTO routes (route_id, session_key, sources_json, updated_at)
                VALUES ('personal', 'discord:1', '["gmail"]', '2026-12-19T00:00:00+00:00');
                INSERT INTO timers (id, route_id, kind, due_at, title, payload_json, status, created_at)
                VALUES (
                    'legacy-t1', 'personal', 'followup', '2026-12-19T12:00:00+00:00',
                    'Legacy reminder', '{}', 'pending', '2026-12-19T00:00:00+00:00'
                );
                """
            )
            conn.commit()
            conn.close()

            with WaltzStore(db_path) as store:
                timers = store.list_timers("personal", status="pending")
                self.assertEqual(len(timers), 1)
                self.assertEqual(timers[0].id, "legacy-t1")
                self.assertIsNone(timers[0].item_source)
                self.assertIsNone(timers[0].item_id)
                self.assertIsNone(timers[0].item_snapshot)

    def test_bound_followup_metadata_enforces_size_and_structure_limits(self) -> None:
        huge = {
            "subject": "A" * 1000,
            "items": list(range(50)),
            "nested": {"a": {"b": {"c": {"d": {"e": "deep"}}}}},
            **{f"extra_{idx:02d}": "x" * 400 for idx in range(50)},
        }
        bounded = bound_followup_metadata(huge)
        self.assertTrue(bounded.get("_truncated"))
        import json as _json

        encoded = _json.dumps(bounded, sort_keys=True, default=str).encode("utf-8")
        self.assertLessEqual(len(encoded), 8192)
        self.assertLessEqual(len(bounded["items"]), 20)

        # An alphabetically-early oversized key (>8KB alone) must not drop smaller later keys.
        oversized_early = {
            "aaa_blob": [{"k1": "y" * 160, "k2": "y" * 160, "k3": "y" * 160} for _ in range(20)],
            "sender": "alice@example.com",
            "subject": "Quarterly review",
        }
        bounded_early = bound_followup_metadata(oversized_early)
        self.assertTrue(bounded_early.get("_truncated"))
        self.assertNotIn("aaa_blob", bounded_early)
        self.assertEqual(bounded_early.get("sender"), "alice@example.com")
        self.assertEqual(bounded_early.get("subject"), "Quarterly review")
        self.assertLessEqual(
            len(_json.dumps(bounded_early, sort_keys=True, default=str).encode("utf-8")),
            8192,
        )


if __name__ == "__main__":
    unittest.main()
