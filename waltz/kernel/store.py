"""SQLite single-source-of-truth store for the Waltz Kernel."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from waltz.kernel.models import (
    InboxItem,
    OutboxRecord,
    RouteConfig,
    SourceError,
    TimerRecord,
    TriageDecision,
    default_route_settings,
    normalize_remind_before_map,
    normalize_route_settings,
    parse_remind_before_durations,
)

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
    pending_manual_wake INTEGER NOT NULL DEFAULT 0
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


_ANGLE_EMAIL_RE = re.compile(r"<([^<>\s]+@[^<>\s]+)>")
_INACTIVE_ITEM_STATUSES = frozenset({"removed", "cancelled", "canceled", "deleted", "vanished"})
_SILENT_DECISIONS = frozenset({"SILENT", "TRIAGED_SILENT", "SILENT_DUPLICATE_DIGEST"})
_ERROR_DECISIONS = frozenset({"DELIVERY_FAILED", "TRIAGE_ERROR", "OUTBOX_EXPIRED"})
_PRUNE_DELETE_BATCH_SIZE = 500


def _is_inactive_item_status(metadata: dict[str, Any]) -> bool:
    """Return True when metadata marks an item as removed or cancelled."""
    raw_status = metadata.get("status")
    if not isinstance(raw_status, str):
        return False
    return raw_status.strip().lower() in _INACTIVE_ITEM_STATUSES


def parse_utc_timestamp(value: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a timezone-aware UTC datetime."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_aware_utc_timestamp(value: Any) -> datetime | None:
    """Parse a timezone-aware ISO-8601 timestamp string into UTC, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or ("T" not in text and " " not in text):
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(UTC)


def _normalize_participant_token(raw: Any) -> str:
    """Normalize a participant string to a lowercase email or identifier token."""
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    match = _ANGLE_EMAIL_RE.search(cleaned)
    if match:
        return match.group(1).strip().lower()
    return cleaned.lower()


def _extract_participant_tokens(metadata: dict[str, Any]) -> set[str]:
    """Extract normalized participant tokens from item metadata."""
    tokens: set[str] = set()
    raw_participants = metadata.get("participants")
    if isinstance(raw_participants, list):
        for entry in raw_participants:
            token = _normalize_participant_token(entry)
            if token:
                tokens.add(token)
    for key in ("sender", "organizer"):
        token = _normalize_participant_token(metadata.get(key))
        if token:
            tokens.add(token)
    return tokens


def _compact_reference_item(
    source: str,
    item_id: str,
    kind: str,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Build a compact read-only reference dictionary for an inbox_events row."""
    title = ""
    for key in ("title", "subject", "summary", "label"):
        val = metadata.get(key)
        if isinstance(val, str) and val.strip():
            title = val.strip()[:160]
            break
    if not title:
        title = item_id[:160]

    compact: dict[str, Any] = {
        "source": source,
        "item_id": item_id,
        "kind": kind,
        "title": title,
    }
    for key in ("start", "due_at", "timestamp", "thread_id"):
        val = metadata.get(key)
        if isinstance(val, str) and val.strip():
            compact[key] = val.strip()
    raw_participants = metadata.get("participants")
    if isinstance(raw_participants, list):
        participants = [str(p).strip() for p in raw_participants[:15] if str(p).strip()]
        if participants:
            compact["participants"] = participants
    raw_snippet = metadata.get("snippet")
    if isinstance(raw_snippet, str) and raw_snippet.strip():
        compact["snippet"] = raw_snippet.strip()[:160]
    return compact


_MAX_FOLLOWUP_META_STR_CHARS = 500
_MAX_FOLLOWUP_META_KEY_CHARS = 120
_MAX_FOLLOWUP_META_LIST_ITEMS = 20
_MAX_FOLLOWUP_META_DICT_KEYS = 40
_MAX_FOLLOWUP_META_DEPTH = 4
_MAX_FOLLOWUP_META_BYTES = 8192


def _truncate_str(value: str, max_chars: int) -> tuple[str, bool]:
    if len(value) <= max_chars:
        return value, False
    if max_chars <= 1:
        return value[:max_chars], True
    return f"{value[: max_chars - 1]}…", True


def _bound_followup_value(
    value: Any,
    *,
    depth: int,
    max_str_chars: int,
) -> tuple[Any, bool]:
    if value is None or isinstance(value, bool | int | float):
        return value, False
    if isinstance(value, str):
        return _truncate_str(value, max_str_chars)
    if depth >= _MAX_FOLLOWUP_META_DEPTH:
        text, _ = _truncate_str(str(value), max_str_chars)
        return text, True
    if isinstance(value, list | tuple):
        truncated = len(value) > _MAX_FOLLOWUP_META_LIST_ITEMS
        bounded_list: list[Any] = []
        for entry in list(value)[:_MAX_FOLLOWUP_META_LIST_ITEMS]:
            item_val, item_trunc = _bound_followup_value(
                entry,
                depth=depth + 1,
                max_str_chars=max_str_chars,
            )
            bounded_list.append(item_val)
            truncated = truncated or item_trunc
        return bounded_list, truncated
    if isinstance(value, dict):
        items = list(value.items())
        truncated = len(items) > _MAX_FOLLOWUP_META_DICT_KEYS
        bounded_dict: dict[str, Any] = {}
        for raw_key, raw_val in items[:_MAX_FOLLOWUP_META_DICT_KEYS]:
            key_str, key_trunc = _truncate_str(str(raw_key), _MAX_FOLLOWUP_META_KEY_CHARS)
            val_bounded, val_trunc = _bound_followup_value(
                raw_val,
                depth=depth + 1,
                max_str_chars=max_str_chars,
            )
            bounded_dict[key_str] = val_bounded
            truncated = truncated or key_trunc or val_trunc
        return bounded_dict, truncated
    return _truncate_str(str(value), max_str_chars)


def _json_byte_len(data: Any) -> int:
    return len(json.dumps(data, sort_keys=True, default=str).encode("utf-8"))


def bound_followup_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Return a bounded copy of inbox_events metadata safe for follow-up persistence."""
    if not isinstance(metadata, dict) or not metadata:
        return {}

    bounded, truncated = _bound_followup_value(
        metadata,
        depth=0,
        max_str_chars=_MAX_FOLLOWUP_META_STR_CHARS,
    )
    assert isinstance(bounded, dict)
    if truncated:
        bounded["_truncated"] = True

    if _json_byte_len(bounded) <= _MAX_FOLLOWUP_META_BYTES:
        return bounded

    bounded, _ = _bound_followup_value(metadata, depth=0, max_str_chars=160)
    assert isinstance(bounded, dict)
    bounded["_truncated"] = True
    if _json_byte_len(bounded) <= _MAX_FOLLOWUP_META_BYTES:
        return bounded

    # Final byte-budget guard: pack keys in deterministic order until the byte budget is reached.
    packed: dict[str, Any] = {"_truncated": True}
    for key in sorted(k for k in bounded if k != "_truncated"):
        candidate = dict(packed)
        candidate[key] = bounded[key]
        if _json_byte_len(candidate) <= _MAX_FOLLOWUP_META_BYTES:
            packed = candidate
    return packed


def build_followup_inbox_item_snapshot(
    item: InboxItem | None,
    *,
    source: str,
    item_id: str,
    captured_at: str,
) -> dict[str, Any]:
    """Build a durable follow-up inbox item snapshot (or reference-only record if missing)."""
    if item is None:
        return {
            "source": source,
            "item_id": item_id,
            "captured_at": captured_at,
            "found": False,
        }
    return {
        "source": item.source,
        "item_id": item.item_id,
        "kind": item.kind,
        "snapshot_hash": item.snapshot_hash,
        "captured_at": captured_at,
        "found": True,
        "metadata": bound_followup_metadata(item.metadata),
    }


def resolve_followup_item_link(
    store: WaltzStore,
    route_id: str,
    *,
    source: str | None,
    item_id: str | None,
    captured_at: str,
) -> tuple[str | None, str | None, dict[str, Any] | None, str | None]:
    """Validate and hydrate an optional (source, item_id) follow-up inbox item link."""
    if (source is not None and not isinstance(source, str)) or (
        item_id is not None and not isinstance(item_id, str)
    ):
        raise ValueError("Follow-up 'source' and 'item_id' must be strings when provided.")

    norm_source = source.strip().lower() if isinstance(source, str) else ""
    norm_item_id = item_id.strip() if isinstance(item_id, str) else ""
    if bool(norm_source) != bool(norm_item_id):
        raise ValueError("Provide both 'source' and 'item_id' together when linking an inbox item.")
    if not norm_source:
        return None, None, None, None

    item = store.get_inbox_event(route_id, norm_source, norm_item_id)
    stored_source = item.source if item is not None else norm_source
    snapshot = build_followup_inbox_item_snapshot(
        item,
        source=stored_source,
        item_id=norm_item_id,
        captured_at=captured_at,
    )
    warning: str | None = None
    if item is None:
        warning = (
            f"Inbox item (source={norm_source!r}, item_id={norm_item_id!r}) was not found "
            "in durable state; saved reference only."
        )
    return stored_source, norm_item_id, snapshot, warning


def format_utc_timestamp(dt: datetime) -> str:
    """Format a datetime as an ISO-8601 UTC string."""
    utc_dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return utc_dt.isoformat()


class WaltzStore:
    """Thread-safe, route-scoped SQLite store for Waltz Kernel state."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._initialize()

    def _initialize(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(_SCHEMA_SQL)
            self._migrate_schema()
            self._conn.commit()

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

    def __enter__(self) -> WaltzStore:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    def upsert_route(self, config: RouteConfig, now_iso: str) -> None:
        """Insert or update a route while preserving seed, brief date, and manual wake state."""
        sources_json = json.dumps(list(config.sources))
        settings_json = json.dumps(
            normalize_route_settings(config.settings),
            sort_keys=True,
            ensure_ascii=False,
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO routes (
                    route_id,
                    session_key,
                    sources_json,
                    poll_interval_sec,
                    daily_brief_time,
                    timezone,
                    settings_json,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(route_id) DO UPDATE SET
                    session_key = excluded.session_key,
                    sources_json = excluded.sources_json,
                    poll_interval_sec = excluded.poll_interval_sec,
                    daily_brief_time = excluded.daily_brief_time,
                    timezone = excluded.timezone,
                    settings_json = excluded.settings_json,
                    updated_at = excluded.updated_at
                """,
                (
                    config.route_id,
                    config.session_key,
                    sources_json,
                    config.poll_interval_sec,
                    config.daily_brief_time,
                    config.timezone,
                    settings_json,
                    now_iso,
                ),
            )

    def get_route(self, route_id: str) -> RouteConfig | None:
        """Return the RouteConfig for route_id, or None if not registered."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM routes WHERE route_id = ?",
                (route_id,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_route_config(row)

    def get_route_meta(self, route_id: str) -> dict[str, Any] | None:
        """Return full route metadata including seeded_at and last_daily_brief_date."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM routes WHERE route_id = ?",
                (route_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "route_id": row["route_id"],
            "session_key": row["session_key"],
            "sources": json.loads(row["sources_json"]),
            "poll_interval_sec": row["poll_interval_sec"],
            "daily_brief_time": row["daily_brief_time"],
            "timezone": row["timezone"],
            "last_daily_brief_date": row["last_daily_brief_date"],
            "seeded_at": row["seeded_at"],
            "updated_at": row["updated_at"],
            "settings": self._parse_settings_json(row["settings_json"]),
            "pending_manual_wake": bool(row["pending_manual_wake"]),
        }

    def list_routes(self) -> list[RouteConfig]:
        """Return all registered routes ordered by route_id."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM routes ORDER BY route_id ASC").fetchall()
        return [self._row_to_route_config(row) for row in rows]

    def delete_route(self, route_id: str) -> bool:
        """Atomically delete a route and all of its state across all tables."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM inbox_events WHERE route_id = ?", (route_id,))
            self._conn.execute("DELETE FROM timers WHERE route_id = ?", (route_id,))
            self._conn.execute("DELETE FROM outbox WHERE route_id = ?", (route_id,))
            self._conn.execute("DELETE FROM runs WHERE route_id = ?", (route_id,))
            self._conn.execute("DELETE FROM triage_results WHERE route_id = ?", (route_id,))
            self._conn.execute("DELETE FROM source_state WHERE route_id = ?", (route_id,))
            cursor = self._conn.execute("DELETE FROM routes WHERE route_id = ?", (route_id,))
        return cursor.rowcount > 0

    def mark_seeded(self, route_id: str, seeded_at: str) -> None:
        """Record the baseline seed timestamp for a route."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE routes
                SET seeded_at = ?, updated_at = ?
                WHERE route_id = ?
                """,
                (seeded_at, seeded_at, route_id),
            )

    def update_last_daily_brief_date(
        self,
        route_id: str,
        local_date: str,
        updated_at: str,
    ) -> None:
        """Record the local calendar date (YYYY-MM-DD) of the latest delivered daily brief."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE routes
                SET last_daily_brief_date = ?, updated_at = ?
                WHERE route_id = ?
                """,
                (local_date, updated_at, route_id),
            )

    def request_manual_wake(self, route_id: str) -> bool:
        """Mark pending_manual_wake=1 for route_id; return True if the route exists."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                UPDATE routes
                SET pending_manual_wake = 1
                WHERE route_id = ?
                """,
                (route_id,),
            )
        return cursor.rowcount > 0

    def consume_manual_wake(self, route_id: str) -> bool:
        """Atomically clear pending_manual_wake for route_id; return True if it was queued."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                UPDATE routes
                SET pending_manual_wake = 0
                WHERE route_id = ? AND pending_manual_wake != 0
                """,
                (route_id,),
            )
        return cursor.rowcount > 0

    def record_source_poll_result(
        self,
        route_id: str,
        source: str,
        *,
        ok: bool,
        now_iso: str,
        error: str = "",
        mark_seeded: bool = False,
    ) -> None:
        """Persist per-source poll health and optional seed timestamp."""
        with self._lock, self._conn:
            if ok:
                seeded_value = now_iso if mark_seeded else None
                self._conn.execute(
                    """
                    INSERT INTO source_state (
                        route_id,
                        source,
                        seeded_at,
                        last_ok_at,
                        last_error_at,
                        last_error
                    )
                    VALUES (?, ?, ?, ?, NULL, '')
                    ON CONFLICT(route_id, source) DO UPDATE SET
                        seeded_at = COALESCE(source_state.seeded_at, excluded.seeded_at),
                        last_ok_at = excluded.last_ok_at,
                        last_error = ''
                    """,
                    (route_id, source, seeded_value, now_iso),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO source_state (
                        route_id,
                        source,
                        seeded_at,
                        last_ok_at,
                        last_error_at,
                        last_error
                    )
                    VALUES (?, ?, NULL, NULL, ?, ?)
                    ON CONFLICT(route_id, source) DO UPDATE SET
                        last_error_at = excluded.last_error_at,
                        last_error = excluded.last_error
                    """,
                    (route_id, source, now_iso, error),
                )

    def get_source_states(self, route_id: str) -> dict[str, dict[str, Any]]:
        """Return per-source seed and health state keyed by source name."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT source, seeded_at, last_ok_at, last_error_at, last_error
                FROM source_state
                WHERE route_id = ?
                ORDER BY source ASC
                """,
                (route_id,),
            ).fetchall()
        return {
            str(row["source"]): {
                "seeded_at": row["seeded_at"],
                "last_ok_at": row["last_ok_at"],
                "last_error_at": row["last_error_at"],
                "last_error": str(row["last_error"] or ""),
            }
            for row in rows
        }

    def list_latest_poll_items(self, route_id: str, source: str) -> list[InboxItem]:
        """Return active inbox items observed directly in the latest successful poll."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT source, item_id, kind, snapshot_hash, metadata_json, revision
                FROM inbox_events
                WHERE route_id = ? AND source = ? AND in_latest_poll = 1
                ORDER BY item_id ASC
                """,
                (route_id, source),
            ).fetchall()

        items: list[InboxItem] = []
        for row in rows:
            try:
                metadata = json.loads(row["metadata_json"])
            except (ValueError, TypeError):
                continue
            if not isinstance(metadata, dict):
                continue
            if _is_inactive_item_status(metadata):
                continue
            items.append(
                InboxItem(
                    source=str(row["source"]),
                    item_id=str(row["item_id"]),
                    kind=str(row["kind"]),
                    snapshot_hash=str(row["snapshot_hash"]),
                    metadata=metadata,
                    revision=int(row["revision"]),
                )
            )
        return items

    def set_items_in_latest_poll(
        self,
        route_id: str,
        source: str,
        active_item_ids: set[str],
    ) -> None:
        """Mark only active_item_ids as in_latest_poll=1 for (route_id, source)."""
        cleaned_ids = [
            item_id for item_id in active_item_ids if isinstance(item_id, str) and item_id
        ]
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE inbox_events
                SET in_latest_poll = 0
                WHERE route_id = ? AND source = ? AND in_latest_poll != 0
                """,
                (route_id, source),
            )
            if cleaned_ids:
                chunk_size = 500
                for start in range(0, len(cleaned_ids), chunk_size):
                    chunk = cleaned_ids[start : start + chunk_size]
                    placeholders = ", ".join("?" for _ in chunk)
                    self._conn.execute(
                        f"""
                        UPDATE inbox_events
                        SET in_latest_poll = 1
                        WHERE route_id = ? AND source = ? AND item_id IN ({placeholders})
                        """,
                        (route_id, source, *chunk),
                    )

    def list_active_future_items(
        self,
        route_id: str,
        source: str,
        *,
        kind: str,
        after_utc: datetime,
        before_utc: datetime,
    ) -> list[InboxItem]:
        """Return non-removed inbox items whose start timestamp lies in (after_utc, before_utc]."""
        after_dt = (
            after_utc.replace(tzinfo=UTC) if after_utc.tzinfo is None else after_utc.astimezone(UTC)
        )
        before_dt = (
            before_utc.replace(tzinfo=UTC)
            if before_utc.tzinfo is None
            else before_utc.astimezone(UTC)
        )
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT source, item_id, kind, snapshot_hash, metadata_json, revision
                FROM inbox_events
                WHERE route_id = ? AND source = ? AND kind = ?
                ORDER BY item_id ASC
                """,
                (route_id, source, kind),
            ).fetchall()

        items: list[InboxItem] = []
        for row in rows:
            try:
                metadata = json.loads(row["metadata_json"])
            except (ValueError, TypeError):
                continue
            if not isinstance(metadata, dict):
                continue
            if _is_inactive_item_status(metadata):
                continue
            raw_start = metadata.get("start")
            if not isinstance(raw_start, str) or not raw_start.strip():
                continue
            try:
                start_utc = parse_utc_timestamp(raw_start.strip())
            except ValueError:
                continue
            if after_dt < start_utc <= before_dt:
                items.append(
                    InboxItem(
                        source=str(row["source"]),
                        item_id=str(row["item_id"]),
                        kind=str(row["kind"]),
                        snapshot_hash=str(row["snapshot_hash"]),
                        metadata=metadata,
                        revision=int(row["revision"]),
                    )
                )
        return items

    def build_reference_context(
        self,
        route_id: str,
        *,
        changed_items: list[InboxItem],
        now_utc: datetime,
        lookahead_hours: int = 12,
        max_upcoming: int = 10,
        max_related: int = 5,
        max_timers: int = 5,
        sources: set[str] | None = None,
    ) -> dict[str, Any]:
        """Query local SQLite for read-only cross-source context related to changed_items."""
        now_dt = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
        window_start = now_dt - timedelta(minutes=30)
        window_end = now_dt + timedelta(hours=max(1, int(lookahead_hours)))
        upcoming_cap = max(0, int(max_upcoming))
        related_cap = max(0, int(max_related))
        timers_cap = max(0, int(max_timers))

        changed_keys: set[tuple[str, str]] = {(item.source, item.item_id) for item in changed_items}
        changed_threads: set[str] = set()
        changed_participants: set[str] = set()
        for item in changed_items:
            meta = item.metadata or {}
            raw_tid = meta.get("thread_id")
            if isinstance(raw_tid, str) and raw_tid.strip():
                changed_threads.add(raw_tid.strip())
            changed_participants.update(_extract_participant_tokens(meta))

        with self._lock:
            event_rows = self._conn.execute(
                """
                SELECT source, item_id, kind, metadata_json, last_seen_at
                FROM inbox_events
                WHERE route_id = ?
                ORDER BY last_seen_at DESC
                """,
                (route_id,),
            ).fetchall()
            timer_rows = (
                self._conn.execute(
                    """
                    SELECT id, kind, due_at, title
                    FROM timers
                    WHERE route_id = ? AND status = 'pending'
                    ORDER BY due_at ASC
                    LIMIT ?
                    """,
                    (route_id, timers_cap),
                ).fetchall()
                if timers_cap > 0
                else []
            )

        parsed_rows: list[tuple[str, str, str, dict[str, Any]]] = []
        upcoming_candidates: list[tuple[datetime, str, str, dict[str, Any]]] = []

        for row in event_rows:
            source = str(row["source"])
            if sources is not None and source not in sources:
                continue
            item_id = str(row["item_id"])
            if (source, item_id) in changed_keys:
                continue
            try:
                metadata = json.loads(row["metadata_json"])
            except (ValueError, TypeError):
                continue
            if not isinstance(metadata, dict):
                continue
            if _is_inactive_item_status(metadata):
                continue

            kind = str(row["kind"])
            parsed_rows.append((source, item_id, kind, metadata))

            event_dt = _parse_aware_utc_timestamp(metadata.get("start"))
            if event_dt is None:
                event_dt = _parse_aware_utc_timestamp(metadata.get("due_at"))
            if event_dt is not None and window_start <= event_dt <= window_end:
                upcoming_candidates.append(
                    (
                        event_dt,
                        source,
                        item_id,
                        _compact_reference_item(source, item_id, kind, metadata),
                    )
                )

        upcoming_candidates.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
        upcoming_selected = upcoming_candidates[:upcoming_cap]
        upcoming_items = [entry[3] for entry in upcoming_selected]
        upcoming_keys = {(entry[1], entry[2]) for entry in upcoming_selected}

        related_items: list[dict[str, Any]] = []
        if related_cap > 0 and (changed_threads or changed_participants):
            for source, item_id, kind, metadata in parsed_rows:
                if (source, item_id) in upcoming_keys:
                    continue
                raw_tid = metadata.get("thread_id")
                tid_match = (
                    isinstance(raw_tid, str)
                    and bool(raw_tid.strip())
                    and raw_tid.strip() in changed_threads
                )
                participant_match = bool(
                    changed_participants
                    and _extract_participant_tokens(metadata).intersection(changed_participants)
                )
                if tid_match or participant_match:
                    related_items.append(_compact_reference_item(source, item_id, kind, metadata))
                    if len(related_items) >= related_cap:
                        break

        pending_timers = [
            {
                "id": str(row["id"]),
                "kind": str(row["kind"]),
                "due_at": str(row["due_at"]),
                "title": str(row["title"])[:160],
            }
            for row in timer_rows
        ]

        return {
            "upcoming_items": upcoming_items,
            "related_items": related_items,
            "pending_timers": pending_timers,
        }

    def upsert_and_diff_events(
        self,
        route_id: str,
        items: list[InboxItem],
        now_iso: str,
        *,
        seeded_at: datetime | None = None,
        seeded_at_by_source: dict[str, datetime | None] | None = None,
        statuses_out: dict[tuple[str, str], str] | None = None,
    ) -> list[InboxItem]:
        """Upsert polled InboxItems and return those with an unprocessed monotonic revision."""
        deduped: dict[tuple[str, str], InboxItem] = {}
        for item in items:
            deduped[(item.source, item.item_id)] = item

        seeded_at_utc = (
            None
            if seeded_at is None
            else (
                seeded_at.replace(tzinfo=UTC)
                if seeded_at.tzinfo is None
                else seeded_at.astimezone(UTC)
            )
        )
        seeded_at_by_source_utc: dict[str, datetime | None] | None = None
        if seeded_at_by_source is not None:
            seeded_at_by_source_utc = {
                src: (
                    None
                    if dt is None
                    else (dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC))
                )
                for src, dt in seeded_at_by_source.items()
            }

        changed: list[InboxItem] = []
        with self._lock, self._conn:
            for item in deduped.values():
                metadata_json = json.dumps(item.metadata, sort_keys=True, default=str)
                row = self._conn.execute(
                    """
                    SELECT snapshot_hash, revision, processed_revision, notified_revision
                    FROM inbox_events
                    WHERE route_id = ? AND source = ? AND item_id = ?
                    """,
                    (route_id, item.source, item.item_id),
                ).fetchone()

                if row is None:
                    effective_seeded_at = (
                        seeded_at_by_source_utc[item.source]
                        if seeded_at_by_source_utc is not None
                        and item.source in seeded_at_by_source_utc
                        else seeded_at_utc
                    )
                    is_historical = False
                    if effective_seeded_at is not None:
                        raw_ts = item.metadata.get("timestamp")
                        if isinstance(raw_ts, str) and raw_ts.strip():
                            try:
                                item_ts = parse_utc_timestamp(raw_ts.strip())
                            except ValueError:
                                item_ts = None
                            if item_ts is not None and item_ts < effective_seeded_at:
                                is_historical = True

                    reported_hash = item.snapshot_hash if is_historical else None
                    processed_rev = 1 if is_historical else 0
                    notified_rev = 1 if is_historical else 0
                    self._conn.execute(
                        """
                        INSERT INTO inbox_events (
                            route_id,
                            source,
                            item_id,
                            snapshot_hash,
                            kind,
                            metadata_json,
                            first_seen_at,
                            last_seen_at,
                            reported_hash,
                            revision,
                            processed_revision,
                            notified_revision
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                        """,
                        (
                            route_id,
                            item.source,
                            item.item_id,
                            item.snapshot_hash,
                            item.kind,
                            metadata_json,
                            now_iso,
                            now_iso,
                            reported_hash,
                            processed_rev,
                            notified_rev,
                        ),
                    )
                    if is_historical:
                        if statuses_out is not None:
                            statuses_out[(item.source, item.item_id)] = "historical_absorbed"
                    else:
                        changed.append(
                            InboxItem(
                                source=item.source,
                                item_id=item.item_id,
                                kind=item.kind,
                                snapshot_hash=item.snapshot_hash,
                                metadata=item.metadata,
                                revision=1,
                            )
                        )
                        if statuses_out is not None:
                            statuses_out[(item.source, item.item_id)] = "changed"
                else:
                    current_revision = int(row["revision"])
                    processed_revision = int(row["processed_revision"])
                    hash_changed = item.snapshot_hash != row["snapshot_hash"]
                    if hash_changed:
                        new_revision = current_revision + 1
                        self._conn.execute(
                            """
                            UPDATE inbox_events
                            SET snapshot_hash = ?,
                                revision = ?,
                                kind = ?,
                                metadata_json = ?,
                                last_seen_at = ?,
                                reminded_offsets_json = '[]'
                            WHERE route_id = ? AND source = ? AND item_id = ?
                            """,
                            (
                                item.snapshot_hash,
                                new_revision,
                                item.kind,
                                metadata_json,
                                now_iso,
                                route_id,
                                item.source,
                                item.item_id,
                            ),
                        )
                    else:
                        new_revision = current_revision
                        self._conn.execute(
                            """
                            UPDATE inbox_events
                            SET kind = ?,
                                metadata_json = ?,
                                last_seen_at = ?
                            WHERE route_id = ? AND source = ? AND item_id = ?
                            """,
                            (
                                item.kind,
                                metadata_json,
                                now_iso,
                                route_id,
                                item.source,
                                item.item_id,
                            ),
                        )
                    if new_revision > processed_revision:
                        changed.append(
                            InboxItem(
                                source=item.source,
                                item_id=item.item_id,
                                kind=item.kind,
                                snapshot_hash=item.snapshot_hash,
                                metadata=item.metadata,
                                revision=new_revision,
                            )
                        )
                        if statuses_out is not None:
                            statuses_out[(item.source, item.item_id)] = "changed"
                    elif statuses_out is not None:
                        statuses_out[(item.source, item.item_id)] = "unchanged"

        return changed

    def get_item_revision(
        self,
        route_id: str,
        source: str,
        item_id: str,
    ) -> int | None:
        """Return the current monotonic revision for an inbox item, or None if absent."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT revision
                FROM inbox_events
                WHERE route_id = ? AND source = ? AND item_id = ?
                """,
                (route_id, source, item_id),
            ).fetchone()
        if row is None:
            return None
        return int(row["revision"])

    def get_inbox_event(
        self,
        route_id: str,
        source: str,
        item_id: str,
    ) -> InboxItem | None:
        """Return the durable InboxItem for (route_id, source, item_id), or None if absent."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT source, item_id, snapshot_hash, kind, metadata_json, revision
                FROM inbox_events
                WHERE route_id = ? AND source = ? AND item_id = ?
                """,
                (route_id, source, item_id),
            ).fetchone()
            if row is None:
                row = self._conn.execute(
                    """
                    SELECT source, item_id, snapshot_hash, kind, metadata_json, revision
                    FROM inbox_events
                    WHERE route_id = ? AND LOWER(source) = LOWER(?) AND item_id = ?
                    LIMIT 1
                    """,
                    (route_id, source, item_id),
                ).fetchone()
        if row is None:
            return None
        try:
            raw_meta = json.loads(row["metadata_json"])
        except json.JSONDecodeError:
            raw_meta = {}
        metadata = raw_meta if isinstance(raw_meta, dict) else {}
        return InboxItem(
            source=row["source"],
            item_id=row["item_id"],
            snapshot_hash=row["snapshot_hash"],
            kind=row["kind"],
            metadata=metadata,
            revision=int(row["revision"]),
        )

    def mark_events_reported(self, route_id: str, items: list[InboxItem]) -> None:
        """Mark each item's current snapshot_hash and revision as reported."""
        if not items:
            return
        with self._lock, self._conn:
            self._conn.executemany(
                """
                UPDATE inbox_events
                SET reported_hash = ?,
                    processed_revision = MAX(processed_revision, COALESCE(?, revision)),
                    notified_revision = MAX(notified_revision, COALESCE(?, revision))
                WHERE route_id = ? AND source = ? AND item_id = ?
                """,
                [
                    (
                        item.snapshot_hash,
                        item.revision,
                        item.revision,
                        route_id,
                        item.source,
                        item.item_id,
                    )
                    for item in items
                ],
            )

    def mark_events_triaged_silent(self, route_id: str, items: list[InboxItem]) -> None:
        """Mark each item's current snapshot_hash and revision as triaged silent."""
        if not items:
            return
        with self._lock, self._conn:
            self._conn.executemany(
                """
                UPDATE inbox_events
                SET triaged_silent_hash = ?,
                    processed_revision = MAX(processed_revision, COALESCE(?, revision))
                WHERE route_id = ? AND source = ? AND item_id = ?
                """,
                [
                    (item.snapshot_hash, item.revision, route_id, item.source, item.item_id)
                    for item in items
                ],
            )

    def mark_events_processed(self, route_id: str, items: list[InboxItem]) -> None:
        """Advance processed_revision for items without altering reported/silent hashes."""
        if not items:
            return
        with self._lock, self._conn:
            self._conn.executemany(
                """
                UPDATE inbox_events
                SET processed_revision = MAX(processed_revision, COALESCE(?, revision))
                WHERE route_id = ? AND source = ? AND item_id = ?
                """,
                [(item.revision, route_id, item.source, item.item_id) for item in items],
            )

    def set_item_remind_before(
        self,
        route_id: str,
        source: str,
        item_id: str,
        offsets_minutes: list[int],
        *,
        reset_fired: bool = False,
    ) -> None:
        """Persist normalized remind_before lead-time offsets (in minutes) for an inbox item."""
        normalized = parse_remind_before_durations(offsets_minutes)
        offsets_json = json.dumps(normalized)
        with self._lock, self._conn:
            if reset_fired:
                self._conn.execute(
                    """
                    UPDATE inbox_events
                    SET remind_before_json = ?, reminded_offsets_json = '[]'
                    WHERE route_id = ? AND source = ? AND item_id = ?
                    """,
                    (offsets_json, route_id, source, item_id),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE inbox_events
                    SET remind_before_json = ?
                    WHERE route_id = ? AND source = ? AND item_id = ?
                    """,
                    (offsets_json, route_id, source, item_id),
                )

    def mark_item_reminded_offset(
        self,
        route_id: str,
        source: str,
        item_id: str,
        offset_minutes: int,
    ) -> None:
        """Record a remind_before offset (in minutes) as fired for the current snapshot."""
        if isinstance(offset_minutes, bool) or not isinstance(offset_minutes, int):
            return
        with self._lock, self._conn:
            row = self._conn.execute(
                """
                SELECT reminded_offsets_json
                FROM inbox_events
                WHERE route_id = ? AND source = ? AND item_id = ?
                """,
                (route_id, source, item_id),
            ).fetchone()
            if row is None:
                return
            try:
                loaded = json.loads(row["reminded_offsets_json"])
            except (ValueError, TypeError):
                loaded = []
            existing = set(parse_remind_before_durations(loaded))
            if offset_minutes >= 1:
                existing.add(offset_minutes)
            updated_json = json.dumps(sorted(existing, reverse=True))
            self._conn.execute(
                """
                UPDATE inbox_events
                SET reminded_offsets_json = ?
                WHERE route_id = ? AND source = ? AND item_id = ?
                """,
                (updated_json, route_id, source, item_id),
            )

    def get_item_reminder_state(
        self,
        route_id: str,
        source: str,
        item_id: str,
    ) -> tuple[list[int], list[int]]:
        """Return (remind_before_minutes, reminded_offsets) for an inbox item."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT remind_before_json, reminded_offsets_json
                FROM inbox_events
                WHERE route_id = ? AND source = ? AND item_id = ?
                """,
                (route_id, source, item_id),
            ).fetchone()
        if row is None:
            return [], []
        try:
            raw_remind = json.loads(row["remind_before_json"])
        except (ValueError, TypeError):
            raw_remind = []
        try:
            raw_reminded = json.loads(row["reminded_offsets_json"])
        except (ValueError, TypeError):
            raw_reminded = []
        return (
            parse_remind_before_durations(raw_remind),
            parse_remind_before_durations(raw_reminded),
        )

    def add_timer(
        self,
        route_id: str,
        kind: str,
        due_at: str,
        title: str,
        *,
        payload: dict[str, Any] | None = None,
        created_at: str,
        timer_id: str | None = None,
        item_source: str | None = None,
        item_id: str | None = None,
        item_snapshot: dict[str, Any] | None = None,
    ) -> TimerRecord:
        """Create and persist a pending timer for a route."""
        resolved_id = timer_id or uuid.uuid4().hex
        resolved_payload = dict(payload) if payload is not None else {}
        payload_json = json.dumps(resolved_payload, sort_keys=True, default=str)
        resolved_snapshot = dict(item_snapshot) if item_snapshot is not None else None
        snapshot_json = (
            json.dumps(resolved_snapshot, sort_keys=True, default=str)
            if resolved_snapshot is not None
            else None
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO timers (
                    id,
                    route_id,
                    kind,
                    due_at,
                    title,
                    payload_json,
                    status,
                    created_at,
                    item_source,
                    item_id,
                    item_snapshot_json
                )
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
                """,
                (
                    resolved_id,
                    route_id,
                    kind,
                    due_at,
                    title,
                    payload_json,
                    created_at,
                    item_source,
                    item_id,
                    snapshot_json,
                ),
            )
        return TimerRecord(
            id=resolved_id,
            route_id=route_id,
            kind=kind,
            due_at=due_at,
            title=title,
            payload=resolved_payload,
            status="pending",
            created_at=created_at,
            completed_at=None,
            item_source=item_source,
            item_id=item_id,
            item_snapshot=resolved_snapshot,
        )

    def list_timers(self, route_id: str, *, status: str | None = None) -> list[TimerRecord]:
        """List timers for a route, optionally filtered by status."""
        with self._lock:
            if status is None:
                rows = self._conn.execute(
                    "SELECT * FROM timers WHERE route_id = ? ORDER BY due_at ASC, id ASC",
                    (route_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM timers
                    WHERE route_id = ? AND status = ?
                    ORDER BY due_at ASC, id ASC
                    """,
                    (route_id, status),
                ).fetchall()
        return [self._row_to_timer(row) for row in rows]

    def get_due_timers(self, route_id: str, now_utc: datetime) -> list[TimerRecord]:
        """Return all pending timers for route_id whose due_at <= now_utc."""
        utc_now = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
        pending = self.list_timers(route_id, status="pending")
        return [timer for timer in pending if parse_utc_timestamp(timer.due_at) <= utc_now]

    def complete_timers(self, route_id: str, timer_ids: list[str], completed_at: str) -> None:
        """Mark the given timer IDs as done."""
        if not timer_ids:
            return
        with self._lock, self._conn:
            self._conn.executemany(
                """
                UPDATE timers
                SET status = 'done', completed_at = ?
                WHERE route_id = ? AND id = ?
                """,
                [(completed_at, route_id, timer_id) for timer_id in timer_ids],
            )

    def cancel_timer(self, route_id: str, timer_id: str, cancelled_at: str) -> bool:
        """Cancel a pending timer; return True if updated, else False."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                UPDATE timers
                SET status = 'cancelled', completed_at = ?
                WHERE route_id = ? AND id = ? AND status = 'pending'
                """,
                (cancelled_at, route_id, timer_id),
            )
        return cursor.rowcount > 0

    def has_outbox_digest(self, route_id: str, digest_hash: str) -> bool:
        """Return True if an outbox row for (route_id, digest_hash) already exists."""
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM outbox WHERE route_id = ? AND digest_hash = ?",
                (route_id, digest_hash),
            ).fetchone()
        return row is not None

    def get_outbox_status(self, route_id: str, digest_hash: str) -> str | None:
        """Return the status of an outbox row for (route_id, digest_hash), or None if absent."""
        with self._lock:
            row = self._conn.execute(
                "SELECT status FROM outbox WHERE route_id = ? AND digest_hash = ?",
                (route_id, digest_hash),
            ).fetchone()
        if row is None:
            return None
        return str(row["status"])

    def get_outbox_by_id(self, outbox_id: int) -> OutboxRecord | None:
        """Return the OutboxRecord for outbox_id, or None if not found."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM outbox WHERE id = ?",
                (outbox_id,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_outbox(row)

    def list_outbox(self, route_id: str, *, status: str | None = None) -> list[OutboxRecord]:
        """List outbox rows for a route ordered by id ASC, optionally filtered by status."""
        with self._lock:
            if status is None:
                rows = self._conn.execute(
                    "SELECT * FROM outbox WHERE route_id = ? ORDER BY id ASC",
                    (route_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM outbox
                    WHERE route_id = ? AND status = ?
                    ORDER BY id ASC
                    """,
                    (route_id, status),
                ).fetchall()
        return [self._row_to_outbox(row) for row in rows]

    def enqueue_outbox(
        self,
        route_id: str,
        *,
        digest_hash: str,
        summary: str,
        payload_data: dict[str, Any],
        now_iso: str,
        expires_at: str | None,
        items: list[InboxItem],
        timer_ids: list[str],
    ) -> OutboxRecord | None:
        """Atomically enqueue a pending outbox row and lock associated item revisions and timers."""
        payload_json = json.dumps(payload_data, sort_keys=True, ensure_ascii=False, default=str)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT OR IGNORE INTO outbox (
                    route_id,
                    digest_hash,
                    summary,
                    created_at,
                    status,
                    payload_json,
                    attempts,
                    next_retry_at,
                    expires_at,
                    last_error,
                    updated_at
                )
                VALUES (?, ?, ?, ?, 'pending', ?, 0, NULL, ?, '', ?)
                """,
                (
                    route_id,
                    digest_hash,
                    summary,
                    now_iso,
                    payload_json,
                    expires_at,
                    now_iso,
                ),
            )
            if cursor.rowcount == 0:
                return None
            outbox_id = int(cursor.lastrowid or 0)
            if items:
                self._conn.executemany(
                    """
                    UPDATE inbox_events
                    SET processed_revision = MAX(processed_revision, COALESCE(?, revision))
                    WHERE route_id = ? AND source = ? AND item_id = ?
                    """,
                    [(item.revision, route_id, item.source, item.item_id) for item in items],
                )
            if timer_ids:
                self._conn.executemany(
                    """
                    UPDATE timers
                    SET status = 'delivering'
                    WHERE route_id = ? AND id = ? AND status = 'pending'
                    """,
                    [(route_id, timer_id) for timer_id in timer_ids],
                )
            row = self._conn.execute(
                "SELECT * FROM outbox WHERE id = ?",
                (outbox_id,),
            ).fetchone()
        return self._row_to_outbox(row) if row is not None else None

    def get_due_pending_outbox(
        self,
        route_id: str,
        now_utc: datetime,
        *,
        ignore_backoff: bool = False,
    ) -> list[OutboxRecord]:
        """Return non-expired pending outbox rows for route_id that are due at now_utc."""
        utc_now = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
        pending = self.list_outbox(route_id, status="pending")
        due: list[OutboxRecord] = []
        for record in pending:
            if record.expires_at and parse_utc_timestamp(record.expires_at) <= utc_now:
                continue
            if (
                ignore_backoff
                or record.next_retry_at is None
                or parse_utc_timestamp(record.next_retry_at) <= utc_now
            ):
                due.append(record)
        return due

    def has_due_outbox(self, route_id: str, now_utc: datetime) -> bool:
        """Return True if any pending outbox row is due for retry or ready for TTL expiry."""
        utc_now = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT next_retry_at, expires_at
                FROM outbox
                WHERE route_id = ? AND status = 'pending'
                """,
                (route_id,),
            ).fetchall()
        for row in rows:
            raw_expires = row["expires_at"]
            if raw_expires and parse_utc_timestamp(raw_expires) <= utc_now:
                return True
            raw_next = row["next_retry_at"]
            if raw_next is None or parse_utc_timestamp(raw_next) <= utc_now:
                return True
        return False

    def expire_stale_outbox(
        self,
        route_id: str,
        now_utc: datetime,
        now_iso: str,
    ) -> list[OutboxRecord]:
        """Mark expired pending outbox rows and their linked delivering timers as expired."""
        utc_now = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
        expired: list[OutboxRecord] = []
        with self._lock, self._conn:
            rows = self._conn.execute(
                """
                SELECT * FROM outbox
                WHERE route_id = ? AND status = 'pending' AND expires_at IS NOT NULL
                ORDER BY id ASC
                """,
                (route_id,),
            ).fetchall()
            for row in rows:
                raw_expires = row["expires_at"]
                if not raw_expires or parse_utc_timestamp(raw_expires) > utc_now:
                    continue
                record = self._row_to_outbox(row)
                self._conn.execute(
                    """
                    UPDATE outbox
                    SET status = 'expired', next_retry_at = NULL, updated_at = ?
                    WHERE route_id = ? AND id = ? AND status = 'pending'
                    """,
                    (now_iso, route_id, record.id),
                )
                timer_ids = self._extract_outbox_timer_ids(record.payload_data)
                if timer_ids:
                    self._conn.executemany(
                        """
                        UPDATE timers
                        SET status = 'expired', completed_at = ?
                        WHERE route_id = ? AND id = ? AND status = 'delivering'
                        """,
                        [(now_iso, route_id, timer_id) for timer_id in timer_ids],
                    )
                expired.append(
                    OutboxRecord(
                        id=record.id,
                        route_id=record.route_id,
                        digest_hash=record.digest_hash,
                        summary=record.summary,
                        status="expired",
                        payload_data=record.payload_data,
                        attempts=record.attempts,
                        next_retry_at=None,
                        expires_at=record.expires_at,
                        last_error=record.last_error,
                        created_at=record.created_at,
                        updated_at=now_iso,
                    )
                )
        return expired

    def mark_outbox_sent(
        self,
        route_id: str,
        outbox_id: int,
        *,
        items: list[InboxItem],
        timer_ids: list[str],
        now_iso: str,
        daily_brief_date: str | None = None,
    ) -> None:
        """Atomically mark an outbox row sent and commit events, timers, and daily brief date."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE outbox
                SET status = 'sent',
                    attempts = attempts + 1,
                    next_retry_at = NULL,
                    last_error = '',
                    updated_at = ?
                WHERE route_id = ? AND id = ?
                """,
                (now_iso, route_id, outbox_id),
            )
            if items:
                self._conn.executemany(
                    """
                    UPDATE inbox_events
                    SET reported_hash = ?,
                        processed_revision = MAX(processed_revision, COALESCE(?, revision)),
                        notified_revision = MAX(notified_revision, COALESCE(?, revision))
                    WHERE route_id = ? AND source = ? AND item_id = ?
                    """,
                    [
                        (
                            item.snapshot_hash,
                            item.revision,
                            item.revision,
                            route_id,
                            item.source,
                            item.item_id,
                        )
                        for item in items
                    ],
                )
            if timer_ids:
                self._conn.executemany(
                    """
                    UPDATE timers
                    SET status = 'done', completed_at = ?
                    WHERE route_id = ? AND id = ?
                    """,
                    [(now_iso, route_id, timer_id) for timer_id in timer_ids],
                )
            if daily_brief_date is not None:
                self._conn.execute(
                    """
                    UPDATE routes
                    SET last_daily_brief_date = ?, updated_at = ?
                    WHERE route_id = ?
                    """,
                    (daily_brief_date, now_iso, route_id),
                )

    def mark_outbox_retry(
        self,
        route_id: str,
        outbox_id: int,
        *,
        next_retry_at: str | None,
        last_error: str,
        now_iso: str,
        exhausted: bool = False,
        timer_ids: list[str] | tuple[str, ...] = (),
    ) -> str:
        """Record a failed delivery attempt, scheduling retry or expiring if exhausted."""
        final_status = "expired" if exhausted else "pending"
        resolved_next_retry = None if exhausted else next_retry_at
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE outbox
                SET status = ?,
                    attempts = attempts + 1,
                    next_retry_at = ?,
                    last_error = ?,
                    updated_at = ?
                WHERE route_id = ? AND id = ?
                """,
                (
                    final_status,
                    resolved_next_retry,
                    last_error,
                    now_iso,
                    route_id,
                    outbox_id,
                ),
            )
            if exhausted and timer_ids:
                self._conn.executemany(
                    """
                    UPDATE timers
                    SET status = 'expired', completed_at = ?
                    WHERE route_id = ? AND id = ? AND status = 'delivering'
                    """,
                    [(now_iso, route_id, timer_id) for timer_id in timer_ids],
                )
        return final_status

    def insert_outbox(
        self,
        route_id: str,
        digest_hash: str,
        summary: str,
        created_at: str,
    ) -> bool:
        """Idempotently insert an outbox digest row; return True if newly inserted."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT OR IGNORE INTO outbox (route_id, digest_hash, summary, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (route_id, digest_hash, summary, created_at),
            )
        return cursor.rowcount > 0

    def commit_delivery(
        self,
        route_id: str,
        *,
        items: list[InboxItem],
        timer_ids: list[str],
        digest_hash: str,
        summary: str,
        now_iso: str,
        daily_brief_date: str | None = None,
    ) -> None:
        """Atomically commit reported hashes, completed timers, outbox digest, and brief date."""
        with self._lock, self._conn:
            if items:
                self._conn.executemany(
                    """
                    UPDATE inbox_events
                    SET reported_hash = ?,
                        processed_revision = MAX(processed_revision, COALESCE(?, revision)),
                        notified_revision = MAX(notified_revision, COALESCE(?, revision))
                    WHERE route_id = ? AND source = ? AND item_id = ?
                    """,
                    [
                        (
                            item.snapshot_hash,
                            item.revision,
                            item.revision,
                            route_id,
                            item.source,
                            item.item_id,
                        )
                        for item in items
                    ],
                )
            if timer_ids:
                self._conn.executemany(
                    """
                    UPDATE timers
                    SET status = 'done', completed_at = ?
                    WHERE route_id = ? AND id = ?
                    """,
                    [(now_iso, route_id, timer_id) for timer_id in timer_ids],
                )
            self._conn.execute(
                """
                INSERT OR IGNORE INTO outbox (route_id, digest_hash, summary, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (route_id, digest_hash, summary, now_iso),
            )
            if daily_brief_date is not None:
                self._conn.execute(
                    """
                    UPDATE routes
                    SET last_daily_brief_date = ?, updated_at = ?
                    WHERE route_id = ?
                    """,
                    (daily_brief_date, now_iso, route_id),
                )

    def record_run(
        self,
        route_id: str,
        *,
        trigger: str,
        started_at: str,
        finished_at: str,
        changed_events: int,
        due_timers: int,
        decision: str,
        source_errors: list[SourceError] | tuple[SourceError, ...],
        trace: dict[str, Any] | None = None,
    ) -> int:
        """Persist a wake run record and return its row ID."""
        errors_json = json.dumps(
            [{"source": err.source, "error": err.error} for err in source_errors]
        )
        trace_json = json.dumps(trace or {}, sort_keys=True, ensure_ascii=False, default=str)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO runs (
                    route_id,
                    trigger,
                    started_at,
                    finished_at,
                    changed_events,
                    due_timers,
                    decision,
                    source_errors_json,
                    trace_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    route_id,
                    trigger,
                    started_at,
                    finished_at,
                    changed_events,
                    due_timers,
                    decision,
                    errors_json,
                    trace_json,
                ),
            )
        return int(cursor.lastrowid or 0)

    def save_triage_result(
        self,
        token: str,
        route_id: str,
        mode: str,
        decision: TriageDecision,
        created_at: str,
    ) -> None:
        """Persist a triage decision keyed by its per-invocation token."""
        selected_json = json.dumps(list(decision.selected_item_ids), ensure_ascii=False)
        remind_before_json = json.dumps(
            normalize_remind_before_map(decision.remind_before),
            sort_keys=True,
            ensure_ascii=False,
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO triage_results (
                    token,
                    route_id,
                    mode,
                    notify,
                    urgency,
                    reason,
                    brief_hint,
                    selected_item_ids_json,
                    remind_before_json,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token,
                    route_id,
                    mode,
                    1 if decision.should_notify else 0,
                    decision.urgency,
                    decision.reason,
                    decision.brief_hint,
                    selected_json,
                    remind_before_json,
                    created_at,
                ),
            )

    def get_triage_result(self, token: str) -> TriageDecision | None:
        """Return the stored TriageDecision for token, or None if not found."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    notify,
                    urgency,
                    reason,
                    brief_hint,
                    selected_item_ids_json,
                    remind_before_json
                FROM triage_results
                WHERE token = ?
                """,
                (token,),
            ).fetchone()
        if row is None:
            return None
        try:
            raw_selected = json.loads(row["selected_item_ids_json"])
        except (ValueError, TypeError):
            raw_selected = []
        selected_ids = (
            tuple(item_id for item_id in raw_selected if isinstance(item_id, str))
            if isinstance(raw_selected, list)
            else ()
        )
        try:
            raw_remind_before = json.loads(row["remind_before_json"])
        except (ValueError, TypeError):
            raw_remind_before = {}
        remind_before = normalize_remind_before_map(raw_remind_before)
        return TriageDecision(
            should_notify=bool(row["notify"]),
            urgency=str(row["urgency"]),
            reason=str(row["reason"]),
            brief_hint=str(row["brief_hint"] or ""),
            selected_item_ids=selected_ids,
            remind_before=remind_before,
        )

    def get_run_detail(self, route_id: str, run_id: int) -> dict[str, Any] | None:
        """Return full details including parsed trace for a single wake run."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM runs
                WHERE route_id = ? AND id = ?
                """,
                (route_id, run_id),
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "route_id": row["route_id"],
            "trigger": row["trigger"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "changed_events": row["changed_events"],
            "due_timers": row["due_timers"],
            "decision": row["decision"],
            "source_errors": json.loads(row["source_errors_json"]),
            "trace": self._parse_trace_json(row["trace_json"]),
        }

    def get_last_run_at(
        self,
        route_id: str,
        *,
        triggers: tuple[str, ...] | None = None,
    ) -> datetime | None:
        """Return the finished_at UTC datetime of the latest run for route_id."""
        with self._lock:
            if triggers:
                placeholders = ", ".join("?" for _ in triggers)
                row = self._conn.execute(
                    f"""
                    SELECT finished_at FROM runs
                    WHERE route_id = ? AND trigger IN ({placeholders})
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (route_id, *triggers),
                ).fetchone()
            else:
                row = self._conn.execute(
                    """
                    SELECT finished_at FROM runs
                    WHERE route_id = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (route_id,),
                ).fetchone()
        if row is None:
            return None
        return parse_utc_timestamp(row["finished_at"])

    def list_runs(
        self,
        route_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return a paginated slice of runs (newest first) and total run count for route_id."""
        with self._lock:
            count_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM runs WHERE route_id = ?",
                (route_id,),
            ).fetchone()
            total = int(count_row["cnt"]) if count_row else 0
            run_rows = self._conn.execute(
                """
                SELECT * FROM runs
                WHERE route_id = ?
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (route_id, limit, offset),
            ).fetchall()

        return [self._row_to_run_summary(row) for row in run_rows], total

    def route_status(self, route_id: str, *, recent_runs_limit: int = 10) -> dict[str, Any]:
        """Return durable status for a route: config, active timers, recent runs, and errors."""
        meta = self.get_route_meta(route_id)
        if meta is None:
            raise KeyError(f"Unknown route: {route_id}")

        active_timers = self.list_timers(route_id, status="pending")
        with self._lock:
            recent_runs, total_runs = self.list_runs(route_id, limit=recent_runs_limit, offset=0)
            event_count_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM inbox_events WHERE route_id = ?",
                (route_id,),
            ).fetchone()
            outbox_count_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM outbox WHERE route_id = ? AND status = 'pending'",
                (route_id,),
            ).fetchone()

        latest_errors = recent_runs[0]["source_errors"] if recent_runs else []

        return {
            "route": meta,
            "active_timers": [
                {
                    "id": timer.id,
                    "route_id": timer.route_id,
                    "kind": timer.kind,
                    "due_at": timer.due_at,
                    "title": timer.title,
                    "payload": timer.payload,
                    "status": timer.status,
                    "created_at": timer.created_at,
                    "completed_at": timer.completed_at,
                    "item_source": timer.item_source,
                    "item_id": timer.item_id,
                    "item_snapshot": timer.item_snapshot,
                }
                for timer in active_timers
            ],
            "recent_runs": recent_runs,
            "total_runs": total_runs,
            "source_errors": latest_errors,
            "source_states": self.get_source_states(route_id),
            "tracked_events_count": int(event_count_row["cnt"]) if event_count_row else 0,
            "pending_outbox_count": int(outbox_count_row["cnt"]) if outbox_count_row else 0,
            "summary_stats": self.route_summary_stats(route_id),
        }

    def prune_history(
        self,
        *,
        retention_days: int,
        now_utc: datetime | None = None,
    ) -> dict[str, int]:
        """Delete aged runs, triage_results, and terminal outbox rows older than retention_days.

        Preserves routes, inbox_events, source_state, timers, and pending outbox rows.
        When retention_days <= 0, returns zero counts without modifying any rows.
        """
        if isinstance(retention_days, bool) or retention_days <= 0:
            return {"runs": 0, "triage_results": 0, "outbox": 0}

        now_dt = (
            datetime.now(UTC)
            if now_utc is None
            else (
                now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
            )
        )
        cutoff = now_dt - timedelta(days=int(retention_days))

        def _is_before_cutoff(raw_ts: Any) -> bool:
            if not isinstance(raw_ts, str) or not raw_ts.strip():
                return False
            try:
                return parse_utc_timestamp(raw_ts.strip()) < cutoff
            except ValueError:
                return False

        deleted_runs = 0
        deleted_triage = 0
        deleted_outbox = 0

        with self._lock, self._conn:
            run_ids = [
                int(row["id"])
                for row in self._conn.execute("SELECT id, started_at FROM runs").fetchall()
                if _is_before_cutoff(row["started_at"])
            ]
            for i in range(0, len(run_ids), _PRUNE_DELETE_BATCH_SIZE):
                chunk = run_ids[i : i + _PRUNE_DELETE_BATCH_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                cursor = self._conn.execute(
                    f"DELETE FROM runs WHERE id IN ({placeholders})",
                    chunk,
                )
                deleted_runs += cursor.rowcount

            triage_tokens = [
                str(row["token"])
                for row in self._conn.execute(
                    "SELECT token, created_at FROM triage_results"
                ).fetchall()
                if _is_before_cutoff(row["created_at"])
            ]
            for i in range(0, len(triage_tokens), _PRUNE_DELETE_BATCH_SIZE):
                chunk = triage_tokens[i : i + _PRUNE_DELETE_BATCH_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                cursor = self._conn.execute(
                    f"DELETE FROM triage_results WHERE token IN ({placeholders})",
                    chunk,
                )
                deleted_triage += cursor.rowcount

            outbox_ids = [
                int(row["id"])
                for row in self._conn.execute(
                    """
                    SELECT id, updated_at, created_at
                    FROM outbox
                    WHERE status IN ('sent', 'expired')
                    """
                ).fetchall()
                if _is_before_cutoff(row["updated_at"] or row["created_at"])
            ]
            for i in range(0, len(outbox_ids), _PRUNE_DELETE_BATCH_SIZE):
                chunk = outbox_ids[i : i + _PRUNE_DELETE_BATCH_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                cursor = self._conn.execute(
                    f"""
                    DELETE FROM outbox
                    WHERE status IN ('sent', 'expired') AND id IN ({placeholders})
                    """,
                    chunk,
                )
                deleted_outbox += cursor.rowcount

        return {
            "runs": deleted_runs,
            "triage_results": deleted_triage,
            "outbox": deleted_outbox,
        }

    def route_summary_stats(
        self,
        route_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> dict[str, dict[str, int]]:
        """Compute 24h and 7d run summary statistics and current pending outbox count for route_id."""
        now_dt = (
            datetime.now(UTC)
            if now_utc is None
            else (
                now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
            )
        )
        cutoff_24h = now_dt - timedelta(hours=24)
        cutoff_7d = now_dt - timedelta(days=7)

        with self._lock:
            run_rows = self._conn.execute(
                """
                SELECT started_at, decision, source_errors_json
                FROM runs
                WHERE route_id = ?
                """,
                (route_id,),
            ).fetchall()
            outbox_count_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM outbox WHERE route_id = ? AND status = 'pending'",
                (route_id,),
            ).fetchone()

        pending_outbox = int(outbox_count_row["cnt"]) if outbox_count_row else 0

        def _empty_bucket() -> dict[str, int]:
            return {
                "total_runs": 0,
                "delivered": 0,
                "silent": 0,
                "errors": 0,
                "source_error_runs": 0,
                "pending_outbox": pending_outbox,
            }

        stats_24h = _empty_bucket()
        stats_7d = _empty_bucket()

        for row in run_rows:
            raw_started = row["started_at"]
            if not isinstance(raw_started, str) or not raw_started.strip():
                continue
            try:
                started_dt = parse_utc_timestamp(raw_started.strip())
            except ValueError:
                continue
            if started_dt < cutoff_7d:
                continue

            decision = str(row["decision"] or "")
            is_delivered = decision == "DELIVERED"
            is_silent = decision in _SILENT_DECISIONS
            is_error = decision in _ERROR_DECISIONS
            has_source_errors = False
            raw_errors = row["source_errors_json"]
            if isinstance(raw_errors, str) and raw_errors.strip():
                try:
                    parsed_errors = json.loads(raw_errors)
                except (ValueError, TypeError):
                    parsed_errors = None
                if isinstance(parsed_errors, list) and len(parsed_errors) > 0:
                    has_source_errors = True

            buckets = [stats_7d]
            if started_dt >= cutoff_24h:
                buckets.append(stats_24h)
            for bucket in buckets:
                bucket["total_runs"] += 1
                if is_delivered:
                    bucket["delivered"] += 1
                if is_silent:
                    bucket["silent"] += 1
                if is_error:
                    bucket["errors"] += 1
                if has_source_errors:
                    bucket["source_error_runs"] += 1

        return {"24h": stats_24h, "7d": stats_7d}

    @staticmethod
    def _row_to_run_summary(row: sqlite3.Row) -> dict[str, Any]:
        raw_trace = dict(row).get("trace_json") or "{}"
        try:
            parsed = json.loads(raw_trace)
        except (ValueError, TypeError):
            parsed = None
        raw_fetched = parsed.get("fetched_count") if isinstance(parsed, dict) else None
        fetched_items = (
            raw_fetched
            if isinstance(raw_fetched, int) and not isinstance(raw_fetched, bool)
            else None
        )
        return {
            "id": row["id"],
            "route_id": row["route_id"],
            "trigger": row["trigger"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "changed_events": row["changed_events"],
            "due_timers": row["due_timers"],
            "decision": row["decision"],
            "source_errors": json.loads(row["source_errors_json"]),
            "has_trace": bool(raw_trace and raw_trace.strip() not in ("", "{}")),
            "fetched_items": fetched_items,
        }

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

    @classmethod
    def _row_to_route_config(cls, row: sqlite3.Row) -> RouteConfig:
        return RouteConfig(
            route_id=row["route_id"],
            session_key=row["session_key"],
            sources=tuple(json.loads(row["sources_json"])),
            poll_interval_sec=int(row["poll_interval_sec"]),
            daily_brief_time=row["daily_brief_time"],
            timezone=row["timezone"],
            settings=cls._parse_settings_json(row["settings_json"]),
        )

    @staticmethod
    def _row_to_timer(row: sqlite3.Row) -> TimerRecord:
        raw_snapshot_json = row["item_snapshot_json"]
        item_snapshot: dict[str, Any] | None = None
        if isinstance(raw_snapshot_json, str) and raw_snapshot_json.strip():
            try:
                parsed_snapshot = json.loads(raw_snapshot_json)
            except json.JSONDecodeError:
                parsed_snapshot = None
            if isinstance(parsed_snapshot, dict):
                item_snapshot = parsed_snapshot
        return TimerRecord(
            id=row["id"],
            route_id=row["route_id"],
            kind=row["kind"],
            due_at=row["due_at"],
            title=row["title"],
            payload=json.loads(row["payload_json"]),
            status=row["status"],
            created_at=row["created_at"],
            completed_at=row["completed_at"],
            item_source=row["item_source"],
            item_id=row["item_id"],
            item_snapshot=item_snapshot,
        )

    @staticmethod
    def _extract_outbox_timer_ids(payload_data: dict[str, Any]) -> list[str]:
        timer_ids: list[str] = []
        seen: set[str] = set()
        raw_due = payload_data.get("due_timers")
        if isinstance(raw_due, list):
            for entry in raw_due:
                if isinstance(entry, dict):
                    tid = entry.get("id")
                    if isinstance(tid, str) and tid and tid not in seen:
                        seen.add(tid)
                        timer_ids.append(tid)
        raw_ids = payload_data.get("timer_ids")
        if isinstance(raw_ids, list):
            for tid in raw_ids:
                if isinstance(tid, str) and tid and tid not in seen:
                    seen.add(tid)
                    timer_ids.append(tid)
        return timer_ids

    @staticmethod
    def _row_to_outbox(row: sqlite3.Row) -> OutboxRecord:
        raw_payload = row["payload_json"]
        payload_data: dict[str, Any] = {}
        if isinstance(raw_payload, str) and raw_payload.strip():
            try:
                loaded = json.loads(raw_payload)
            except json.JSONDecodeError:
                loaded = {}
            if isinstance(loaded, dict):
                payload_data = loaded
        return OutboxRecord(
            id=int(row["id"]),
            route_id=str(row["route_id"]),
            digest_hash=str(row["digest_hash"]),
            summary=str(row["summary"]),
            status=str(row["status"]),
            payload_data=payload_data,
            attempts=int(row["attempts"]),
            next_retry_at=row["next_retry_at"],
            expires_at=row["expires_at"],
            last_error=str(row["last_error"] or ""),
            created_at=str(row["created_at"]),
            updated_at=row["updated_at"],
        )
