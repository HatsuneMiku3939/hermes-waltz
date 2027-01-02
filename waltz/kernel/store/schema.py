"""SQLite schema, migrations, and shared timestamp/JSON parsing helpers."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from typing import Any

from waltz.kernel.models import default_route_settings, normalize_route_settings

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS routes (
    route_id TEXT PRIMARY KEY,
    session_key TEXT NOT NULL,
    sources_json TEXT NOT NULL,
    poll_interval_sec INTEGER NOT NULL DEFAULT 600,
    daily_brief_time TEXT,
    timezone TEXT NOT NULL DEFAULT 'UTC',
    last_daily_brief_date TEXT,
    seeded_at TEXT,
    updated_at TEXT NOT NULL,
    settings_json TEXT NOT NULL DEFAULT '{}',
    pending_manual_wake INTEGER NOT NULL DEFAULT 0,
    consecutive_delivery_failures INTEGER NOT NULL DEFAULT 0,
    expired_outbox_since_last_delivery INTEGER NOT NULL DEFAULT 0,
    last_delivery_ok_at TEXT,
    last_delivery_error_at TEXT,
    last_delivery_error TEXT NOT NULL DEFAULT '',
    rebound_at TEXT,
    last_health_alert_fingerprint TEXT,
    last_health_alert_at TEXT
);

CREATE TABLE IF NOT EXISTS inbox_events (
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
    remind_before_json TEXT NOT NULL DEFAULT '[]',
    reminded_offsets_json TEXT NOT NULL DEFAULT '[]',
    revision INTEGER NOT NULL DEFAULT 1,
    processed_revision INTEGER NOT NULL DEFAULT 0,
    notified_revision INTEGER NOT NULL DEFAULT 0,
    in_latest_poll INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (route_id, source, item_id)
);

CREATE TABLE IF NOT EXISTS timers (
    id TEXT PRIMARY KEY,
    route_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    due_at TEXT NOT NULL,
    title TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    completed_at TEXT,
    item_source TEXT,
    item_id TEXT,
    item_snapshot_json TEXT
);

CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id TEXT NOT NULL,
    digest_hash TEXT NOT NULL,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'sent',
    payload_json TEXT NOT NULL DEFAULT '{}',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT,
    expires_at TEXT,
    last_error TEXT NOT NULL DEFAULT '',
    updated_at TEXT,
    UNIQUE (route_id, digest_hash)
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id TEXT NOT NULL,
    trigger TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    changed_events INTEGER NOT NULL,
    due_timers INTEGER NOT NULL,
    decision TEXT NOT NULL,
    source_errors_json TEXT NOT NULL,
    trace_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS triage_results (
    token TEXT PRIMARY KEY,
    route_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    notify INTEGER NOT NULL,
    urgency TEXT NOT NULL,
    reason TEXT NOT NULL,
    brief_hint TEXT NOT NULL DEFAULT '',
    selected_item_ids_json TEXT NOT NULL,
    remind_before_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_state (
    route_id TEXT NOT NULL,
    source TEXT NOT NULL,
    seeded_at TEXT,
    last_ok_at TEXT,
    last_error_at TEXT,
    last_error TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (route_id, source)
);
"""


def parse_utc_timestamp(value: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a timezone-aware UTC datetime."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def format_utc_timestamp(dt: datetime) -> str:
    """Format a datetime as an ISO-8601 UTC string."""
    utc_dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return utc_dt.isoformat()


class _SchemaStoreMixin:
    _conn: sqlite3.Connection
    _lock: threading.RLock

    def _initialize(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(_SCHEMA_SQL)
            self._migrate_schema()
            self._ensure_indexes()
            self._conn.commit()

    def _ensure_indexes(self) -> None:
        """Create performance indexes that depend on migrated columns (e.g. in_latest_poll)."""
        self._conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_inbox_events_route_last_seen
            ON inbox_events (route_id, last_seen_at DESC, source ASC, item_id ASC)
            """
        )
        self._conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_inbox_events_route_scheduled
            ON inbox_events (
                route_id, in_latest_poll DESC, last_seen_at DESC, source ASC, item_id ASC
            )
            WHERE CASE
                WHEN json_valid(metadata_json) THEN (
                    json_extract(metadata_json, '$.start') IS NOT NULL
                    OR json_extract(metadata_json, '$.due_at') IS NOT NULL
                )
                ELSE 0
            END
            """
        )

    def _migrate_schema(self) -> None:
        columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(routes)").fetchall()
        }
        if "settings_json" not in columns:
            self._conn.execute(
                "ALTER TABLE routes ADD COLUMN settings_json TEXT NOT NULL DEFAULT '{}'"
            )
        if "pending_manual_wake" not in columns:
            self._conn.execute(
                "ALTER TABLE routes ADD COLUMN pending_manual_wake INTEGER NOT NULL DEFAULT 0"
            )
        if "consecutive_delivery_failures" not in columns:
            self._conn.execute(
                "ALTER TABLE routes ADD COLUMN consecutive_delivery_failures INTEGER NOT NULL DEFAULT 0"
            )
        if "expired_outbox_since_last_delivery" not in columns:
            self._conn.execute(
                "ALTER TABLE routes ADD COLUMN expired_outbox_since_last_delivery INTEGER NOT NULL DEFAULT 0"
            )
        if "last_delivery_ok_at" not in columns:
            self._conn.execute("ALTER TABLE routes ADD COLUMN last_delivery_ok_at TEXT")
        if "last_delivery_error_at" not in columns:
            self._conn.execute("ALTER TABLE routes ADD COLUMN last_delivery_error_at TEXT")
        if "last_delivery_error" not in columns:
            self._conn.execute(
                "ALTER TABLE routes ADD COLUMN last_delivery_error TEXT NOT NULL DEFAULT ''"
            )
        if "rebound_at" not in columns:
            self._conn.execute("ALTER TABLE routes ADD COLUMN rebound_at TEXT")
        if "last_health_alert_fingerprint" not in columns:
            self._conn.execute("ALTER TABLE routes ADD COLUMN last_health_alert_fingerprint TEXT")
        if "last_health_alert_at" not in columns:
            self._conn.execute("ALTER TABLE routes ADD COLUMN last_health_alert_at TEXT")
        run_columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(runs)").fetchall()
        }
        if "trace_json" not in run_columns:
            self._conn.execute("ALTER TABLE runs ADD COLUMN trace_json TEXT NOT NULL DEFAULT '{}'")
        inbox_columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(inbox_events)").fetchall()
        }
        if "remind_before_json" not in inbox_columns:
            self._conn.execute(
                "ALTER TABLE inbox_events ADD COLUMN remind_before_json TEXT NOT NULL DEFAULT '[]'"
            )
        if "reminded_offsets_json" not in inbox_columns:
            self._conn.execute(
                "ALTER TABLE inbox_events ADD COLUMN reminded_offsets_json TEXT NOT NULL DEFAULT '[]'"
            )
        added_revision_tracking = False
        if "revision" not in inbox_columns:
            self._conn.execute(
                "ALTER TABLE inbox_events ADD COLUMN revision INTEGER NOT NULL DEFAULT 1"
            )
            added_revision_tracking = True
        if "processed_revision" not in inbox_columns:
            self._conn.execute(
                "ALTER TABLE inbox_events ADD COLUMN processed_revision INTEGER NOT NULL DEFAULT 0"
            )
            added_revision_tracking = True
        if "notified_revision" not in inbox_columns:
            self._conn.execute(
                "ALTER TABLE inbox_events ADD COLUMN notified_revision INTEGER NOT NULL DEFAULT 0"
            )
            added_revision_tracking = True
        if "in_latest_poll" not in inbox_columns:
            self._conn.execute(
                "ALTER TABLE inbox_events ADD COLUMN in_latest_poll INTEGER NOT NULL DEFAULT 0"
            )
        if added_revision_tracking:
            self._conn.execute(
                """
                UPDATE inbox_events
                SET processed_revision = MAX(processed_revision, revision),
                    notified_revision = MAX(notified_revision, revision)
                WHERE reported_hash IS NOT NULL
                  AND reported_hash = snapshot_hash
                  AND notified_revision = 0
                """
            )
            self._conn.execute(
                """
                UPDATE inbox_events
                SET processed_revision = MAX(processed_revision, revision)
                WHERE triaged_silent_hash IS NOT NULL
                  AND triaged_silent_hash = snapshot_hash
                  AND processed_revision = 0
                """
            )
        triage_columns = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(triage_results)").fetchall()
        }
        if "brief_hint" not in triage_columns:
            self._conn.execute(
                "ALTER TABLE triage_results ADD COLUMN brief_hint TEXT NOT NULL DEFAULT ''"
            )
        if "remind_before_json" not in triage_columns:
            self._conn.execute(
                "ALTER TABLE triage_results ADD COLUMN remind_before_json TEXT NOT NULL DEFAULT '{}'"
            )
        outbox_columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(outbox)").fetchall()
        }
        if "status" not in outbox_columns:
            self._conn.execute("ALTER TABLE outbox ADD COLUMN status TEXT NOT NULL DEFAULT 'sent'")
        if "payload_json" not in outbox_columns:
            self._conn.execute(
                "ALTER TABLE outbox ADD COLUMN payload_json TEXT NOT NULL DEFAULT '{}'"
            )
        if "attempts" not in outbox_columns:
            self._conn.execute("ALTER TABLE outbox ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
        if "next_retry_at" not in outbox_columns:
            self._conn.execute("ALTER TABLE outbox ADD COLUMN next_retry_at TEXT")
        if "expires_at" not in outbox_columns:
            self._conn.execute("ALTER TABLE outbox ADD COLUMN expires_at TEXT")
        if "last_error" not in outbox_columns:
            self._conn.execute("ALTER TABLE outbox ADD COLUMN last_error TEXT NOT NULL DEFAULT ''")
        if "updated_at" not in outbox_columns:
            self._conn.execute("ALTER TABLE outbox ADD COLUMN updated_at TEXT")
        timer_columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(timers)").fetchall()
        }
        if "item_source" not in timer_columns:
            self._conn.execute("ALTER TABLE timers ADD COLUMN item_source TEXT")
        if "item_id" not in timer_columns:
            self._conn.execute("ALTER TABLE timers ADD COLUMN item_id TEXT")
        if "item_snapshot_json" not in timer_columns:
            self._conn.execute("ALTER TABLE timers ADD COLUMN item_snapshot_json TEXT")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS source_state (
                route_id TEXT NOT NULL,
                source TEXT NOT NULL,
                seeded_at TEXT,
                last_ok_at TEXT,
                last_error_at TEXT,
                last_error TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (route_id, source)
            )
            """
        )

    @staticmethod
    def _parse_trace_json(raw: Any) -> dict[str, Any]:
        if not isinstance(raw, str) or not raw.strip():
            return {}
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return loaded if isinstance(loaded, dict) else {}

    @staticmethod
    def _parse_settings_json(raw: Any) -> dict[str, Any]:
        if not isinstance(raw, str) or not raw.strip():
            return default_route_settings()
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError:
            return default_route_settings()
        return normalize_route_settings(loaded if isinstance(loaded, dict) else None)
