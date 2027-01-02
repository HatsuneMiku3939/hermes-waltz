"""One-shot follow-up timer persistence."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from waltz.kernel.models import TimerRecord
from waltz.kernel.store.schema import parse_utc_timestamp


class _TimersStoreMixin:
    _conn: sqlite3.Connection
    _lock: threading.RLock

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

    def list_timers_for_item(
        self,
        route_id: str,
        source: str,
        item_id: str,
    ) -> list[TimerRecord]:
        """List timers linked to (source, item_id) for route_id, ordered by created_at ASC."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM timers
                WHERE route_id = ? AND LOWER(item_source) = LOWER(?) AND item_id = ?
                ORDER BY created_at ASC, id ASC
                """,
                (route_id, source, item_id),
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
