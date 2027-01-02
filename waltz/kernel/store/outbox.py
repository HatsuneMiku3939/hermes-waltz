"""Durable outbox queue, retry/expiry transitions, and atomic delivery commits."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from typing import Any

from waltz.kernel.models import InboxItem, OutboxRecord
from waltz.kernel.store.schema import parse_utc_timestamp


class _OutboxStoreMixin:
    _conn: sqlite3.Connection
    _lock: threading.RLock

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

    def get_outbox_by_digest_hash(self, route_id: str, digest_hash: str) -> OutboxRecord | None:
        """Return the OutboxRecord for (route_id, digest_hash), or None if not found."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM outbox
                WHERE route_id = ? AND digest_hash = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (route_id, digest_hash),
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

    def get_pending_outbox_stats(self, route_id: str) -> tuple[int, str | None]:
        """Return (pending_count, oldest_pending_created_at) for route_id."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*) AS cnt, MIN(created_at) AS oldest_created_at
                FROM outbox
                WHERE route_id = ? AND status = 'pending'
                """,
                (route_id,),
            ).fetchone()
        if row is None:
            return (0, None)
        count = int(row["cnt"] or 0)
        if count <= 0:
            return (0, None)
        oldest = row["oldest_created_at"]
        return (count, str(oldest) if isinstance(oldest, str) and oldest else None)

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

    def _record_route_delivery_ok_locked(self, route_id: str, now_iso: str) -> None:
        """Reset route delivery failure counters after a successful delivery."""
        self._conn.execute(
            """
            UPDATE routes
            SET consecutive_delivery_failures = 0,
                expired_outbox_since_last_delivery = 0,
                last_delivery_ok_at = ?,
                last_delivery_error = '',
                rebound_at = NULL
            WHERE route_id = ?
            """,
            (now_iso, route_id),
        )

    def has_daily_brief_outbox_for_date(
        self,
        route_id: str,
        local_date: str,
    ) -> bool:
        """Return True if today's daily brief is already pending or expired in outbox."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT payload_json
                FROM outbox
                WHERE route_id = ? AND status IN ('pending', 'expired')
                ORDER BY id DESC
                """,
                (route_id,),
            ).fetchall()

        for row in rows:
            raw_payload = row["payload_json"]
            if not isinstance(raw_payload, str) or not raw_payload.strip():
                continue
            try:
                payload = json.loads(raw_payload)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and payload.get("daily_brief_date") == local_date:
                return True
        return False

    def reset_pending_outbox_backoff(self, route_id: str, now_iso: str) -> int:
        """Clear retry backoff and attempt counts on pending outbox rows while keeping TTL."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                UPDATE outbox
                SET next_retry_at = NULL,
                    attempts = 0,
                    updated_at = ?
                WHERE route_id = ? AND status = 'pending'
                """,
                (now_iso, route_id),
            )
        return int(cursor.rowcount or 0)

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
                cursor = self._conn.execute(
                    """
                    UPDATE outbox
                    SET status = 'expired', next_retry_at = NULL, updated_at = ?
                    WHERE route_id = ? AND id = ? AND status = 'pending'
                    """,
                    (now_iso, route_id, record.id),
                )
                if cursor.rowcount <= 0:
                    continue
                resolved_error = (
                    record.last_error or "Outbox delivery expired before reaching bound channel"
                )
                self._conn.execute(
                    """
                    UPDATE routes
                    SET expired_outbox_since_last_delivery = expired_outbox_since_last_delivery + 1,
                        last_delivery_error_at = ?,
                        last_delivery_error = ?
                    WHERE route_id = ?
                    """,
                    (now_iso, resolved_error, route_id),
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

    def _commit_delivery_artifacts_locked(
        self,
        route_id: str,
        *,
        items: list[InboxItem],
        timer_ids: list[str],
        now_iso: str,
        daily_brief_date: str | None = None,
    ) -> None:
        """Update inbox_events, timers, daily_brief_date, and delivery health inside a tx."""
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
        self._record_route_delivery_ok_locked(route_id, now_iso)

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
            self._commit_delivery_artifacts_locked(
                route_id,
                items=items,
                timer_ids=timer_ids,
                now_iso=now_iso,
                daily_brief_date=daily_brief_date,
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
            expired_inc = 1 if exhausted else 0
            self._conn.execute(
                """
                UPDATE routes
                SET consecutive_delivery_failures = consecutive_delivery_failures + 1,
                    expired_outbox_since_last_delivery = expired_outbox_since_last_delivery + ?,
                    last_delivery_error_at = ?,
                    last_delivery_error = ?,
                    rebound_at = NULL
                WHERE route_id = ?
                """,
                (expired_inc, now_iso, last_error, route_id),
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
            self._conn.execute(
                """
                INSERT OR IGNORE INTO outbox (route_id, digest_hash, summary, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (route_id, digest_hash, summary, now_iso),
            )
            self._commit_delivery_artifacts_locked(
                route_id,
                items=items,
                timer_ids=timer_ids,
                now_iso=now_iso,
                daily_brief_date=daily_brief_date,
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
