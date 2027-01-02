"""Inbox event diffing, latest-poll tracking, and reminder state persistence."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from typing import Any

from waltz.kernel.lifecycle import is_item_inactive
from waltz.kernel.models import (
    InboxItem,
    parse_remind_before_durations,
)
from waltz.kernel.schedule import parse_aware_utc_iso
from waltz.kernel.store.schema import parse_utc_timestamp


def _item_matches_query(item_id: str, metadata: dict[str, Any], needle: str) -> bool:
    """Return True if casefolded needle matches item_id or any text value in metadata."""
    if needle in item_id.casefold():
        return True
    for value in metadata.values():
        if isinstance(value, str):
            if needle in value.casefold():
                return True
        elif isinstance(value, list):
            for entry in value:
                if isinstance(entry, str) and needle in entry.casefold():
                    return True
    return False


class _InboxStoreMixin:
    _conn: sqlite3.Connection
    _lock: threading.RLock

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
            if is_item_inactive(metadata):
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
            if is_item_inactive(metadata):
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
                    if effective_seeded_at is not None and item.metadata.get("all_day") is not True:
                        raw_ts = item.metadata.get("timestamp")
                        item_ts = parse_aware_utc_iso(raw_ts)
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

    @staticmethod
    def _row_to_inbox_event_state(row: sqlite3.Row) -> dict[str, Any]:
        """Convert an inbox_events SQLite row into a full read-only state dict."""
        try:
            raw_meta = json.loads(row["metadata_json"])
        except (ValueError, TypeError):
            raw_meta = {}
        metadata = raw_meta if isinstance(raw_meta, dict) else {}
        try:
            raw_remind = json.loads(row["remind_before_json"])
        except (ValueError, TypeError):
            raw_remind = []
        try:
            raw_reminded = json.loads(row["reminded_offsets_json"])
        except (ValueError, TypeError):
            raw_reminded = []
        return {
            "source": str(row["source"]),
            "item_id": str(row["item_id"]),
            "kind": str(row["kind"]),
            "snapshot_hash": str(row["snapshot_hash"]),
            "first_seen_at": str(row["first_seen_at"]),
            "last_seen_at": str(row["last_seen_at"]),
            "revision": int(row["revision"]),
            "processed_revision": int(row["processed_revision"]),
            "notified_revision": int(row["notified_revision"]),
            "reported_hash": (
                str(row["reported_hash"]) if row["reported_hash"] is not None else None
            ),
            "triaged_silent_hash": (
                str(row["triaged_silent_hash"]) if row["triaged_silent_hash"] is not None else None
            ),
            "in_latest_poll": bool(row["in_latest_poll"]),
            "remind_before": parse_remind_before_durations(raw_remind),
            "reminded_offsets": parse_remind_before_durations(raw_reminded),
            "metadata": metadata,
        }

    def get_inbox_event_state(
        self,
        route_id: str,
        source: str,
        item_id: str,
    ) -> dict[str, Any] | None:
        """Return full read-only inbox_events state for (route_id, source, item_id), or None."""
        select_cols = """
            SELECT source, item_id, kind, snapshot_hash, first_seen_at, last_seen_at,
                   revision, processed_revision, notified_revision, reported_hash,
                   triaged_silent_hash, in_latest_poll, remind_before_json,
                   reminded_offsets_json, metadata_json
            FROM inbox_events
        """
        with self._lock:
            row = self._conn.execute(
                f"{select_cols} WHERE route_id = ? AND source = ? AND item_id = ?",
                (route_id, source, item_id),
            ).fetchone()
            if row is None:
                row = self._conn.execute(
                    f"""
                    {select_cols}
                    WHERE route_id = ? AND LOWER(source) = LOWER(?) AND item_id = ?
                    LIMIT 1
                    """,
                    (route_id, source, item_id),
                ).fetchone()
        if row is None:
            return None
        return self._row_to_inbox_event_state(row)

    def find_inbox_events_by_item_id(
        self,
        route_id: str,
        item_id: str,
    ) -> list[dict[str, Any]]:
        """Return all inbox_events rows matching item_id across sources for route_id."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT source, item_id, kind, snapshot_hash, first_seen_at, last_seen_at,
                       revision, processed_revision, notified_revision, reported_hash,
                       triaged_silent_hash, in_latest_poll, remind_before_json,
                       reminded_offsets_json, metadata_json
                FROM inbox_events
                WHERE route_id = ? AND item_id = ?
                ORDER BY last_seen_at DESC, source ASC
                """,
                (route_id, item_id),
            ).fetchall()
        return [self._row_to_inbox_event_state(row) for row in rows]

    def list_recent_inbox_events(
        self,
        route_id: str,
        *,
        source: str | None = None,
        query: str | None = None,
        limit: int = 20,
        max_scan: int = 2000,
    ) -> list[dict[str, Any]]:
        """List or search recent inbox_events for a route without mutating SQLite.

        When `query` is non-empty, decodes `metadata_json` in Python and performs
        case-insensitive (`casefold()`) substring matching so non-ASCII text stored
        as ASCII-escaped JSON matches reliably without FTS5.
        """
        effective_limit = max(1, int(limit))
        effective_max_scan = max(effective_limit, int(max_scan))
        normalized_source = source.strip() if isinstance(source, str) else ""
        normalized_query = query.strip().casefold() if isinstance(query, str) else ""
        fetch_limit = effective_max_scan if normalized_query else effective_limit

        with self._lock:
            if normalized_source:
                rows = self._conn.execute(
                    """
                    SELECT source, item_id, snapshot_hash, kind, metadata_json,
                           last_seen_at, in_latest_poll, revision
                    FROM inbox_events
                    WHERE route_id = ? AND LOWER(source) = LOWER(?)
                    ORDER BY last_seen_at DESC, source ASC, item_id ASC
                    LIMIT ?
                    """,
                    (route_id, normalized_source, fetch_limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT source, item_id, snapshot_hash, kind, metadata_json,
                           last_seen_at, in_latest_poll, revision
                    FROM inbox_events
                    WHERE route_id = ?
                    ORDER BY last_seen_at DESC, source ASC, item_id ASC
                    LIMIT ?
                    """,
                    (route_id, fetch_limit),
                ).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            try:
                raw_meta = json.loads(row["metadata_json"])
            except json.JSONDecodeError:
                raw_meta = {}
            metadata = raw_meta if isinstance(raw_meta, dict) else {}
            if normalized_query and not _item_matches_query(
                str(row["item_id"]),
                metadata,
                normalized_query,
            ):
                continue
            results.append(
                {
                    "source": str(row["source"]),
                    "item_id": str(row["item_id"]),
                    "snapshot_hash": str(row["snapshot_hash"]),
                    "kind": str(row["kind"]),
                    "metadata": metadata,
                    "last_seen_at": str(row["last_seen_at"]),
                    "in_latest_poll": bool(row["in_latest_poll"]),
                    "revision": int(row["revision"]),
                }
            )
            if len(results) >= effective_limit:
                break
        return results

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
