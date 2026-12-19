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
)
from waltz.kernel.store import WaltzStore


class TestStoreSchema(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
