"""Read-only cross-source reference context snapshot loading and per-item assembly."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, NamedTuple

from waltz.kernel.lifecycle import is_item_inactive, normalize_item_lifecycle
from waltz.kernel.models import InboxItem
from waltz.kernel.schedule import (
    AllDaySchedule,
    extract_item_schedule,
    resolve_route_timezone,
    resolve_upcoming_sort_time,
    upcoming_sort_key,
)

_ANGLE_EMAIL_RE = re.compile(r"<([^<>\s]+@[^<>\s]+)>")
_MAX_UPCOMING_SCAN_ROWS = 500
_MAX_RECENT_SCAN_ROWS = 500

_UPCOMING_EVENTS_SQL = """
SELECT source, item_id, kind, metadata_json
FROM inbox_events
WHERE route_id = ?
  AND CASE
      WHEN json_valid(metadata_json) THEN (
          json_extract(metadata_json, '$.start') IS NOT NULL
          OR json_extract(metadata_json, '$.due_at') IS NOT NULL
      )
      ELSE 0
  END
  AND (? IS NULL OR source IN (SELECT value FROM json_each(?)))
ORDER BY in_latest_poll DESC, last_seen_at DESC, source ASC, item_id ASC
LIMIT ?
"""

_RECENT_EVENTS_SQL = """
SELECT source, item_id, kind, metadata_json
FROM inbox_events
WHERE route_id = ?
  AND (? IS NULL OR source IN (SELECT value FROM json_each(?)))
ORDER BY last_seen_at DESC, source ASC, item_id ASC
LIMIT ?
"""

_PENDING_TIMERS_SQL = """
SELECT id, kind, due_at, title
FROM timers
WHERE route_id = ? AND status = 'pending'
ORDER BY due_at ASC
LIMIT ?
"""


def normalize_participant_token(raw: Any) -> str:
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


def extract_participant_tokens(metadata: dict[str, Any]) -> set[str]:
    """Extract normalized participant tokens from item metadata."""
    tokens: set[str] = set()
    raw_participants = metadata.get("participants")
    if isinstance(raw_participants, list):
        for entry in raw_participants:
            token = normalize_participant_token(entry)
            if token:
                tokens.add(token)
    for key in ("sender", "organizer"):
        token = normalize_participant_token(metadata.get(key))
        if token:
            tokens.add(token)
    return tokens


def compact_reference_item(
    source: str,
    item_id: str,
    kind: str,
    metadata: dict[str, Any],
    *,
    max_snippet_chars: int = 160,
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
    for key in ("start", "end", "due_at", "timestamp", "thread_id"):
        val = metadata.get(key)
        if isinstance(val, str) and val.strip():
            compact[key] = val.strip()
    raw_status = metadata.get("status")
    if isinstance(raw_status, str) and raw_status.strip():
        compact["status"] = raw_status.strip()[:80]
    explicit_lifecycle = normalize_item_lifecycle(metadata.get("lifecycle"))
    if explicit_lifecycle is not None:
        compact["lifecycle"] = explicit_lifecycle
    raw_location = metadata.get("location")
    if isinstance(raw_location, str) and raw_location.strip():
        compact["location"] = raw_location.strip()[:120]
    if isinstance(extract_item_schedule(metadata), AllDaySchedule):
        compact["all_day"] = True
    raw_participants = metadata.get("participants")
    if isinstance(raw_participants, list):
        participants = [str(p).strip()[:120] for p in raw_participants[:15] if str(p).strip()]
        if participants:
            compact["participants"] = participants
    snippet_cap = max(0, int(max_snippet_chars))
    raw_snippet = metadata.get("snippet")
    if snippet_cap > 0 and isinstance(raw_snippet, str) and raw_snippet.strip():
        compact["snippet"] = raw_snippet.strip()[:snippet_cap]
    return compact


def _clone_compact_item(compact: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of a compact reference dict with its own participants list."""
    cloned = dict(compact)
    if "participants" in cloned and isinstance(cloned["participants"], list):
        cloned["participants"] = list(cloned["participants"])
    return cloned


class _UpcomingSnapshotEntry(NamedTuple):
    source: str
    item_id: str
    compact: dict[str, Any]


class _RecentSnapshotEntry(NamedTuple):
    source: str
    item_id: str
    thread_id: str
    participants: frozenset[str]
    compact: dict[str, Any]


@dataclass(frozen=True)
class ReferenceContextSnapshot:
    """Pre-loaded route reference data reusable across multiple changed-item assemblies."""

    upcoming_entries: tuple[_UpcomingSnapshotEntry, ...]
    recent_entries: tuple[_RecentSnapshotEntry, ...]
    pending_timers: tuple[dict[str, Any], ...]

    def assemble(
        self,
        *,
        changed_items: list[InboxItem],
        max_upcoming: int = 10,
        max_related: int = 5,
        max_timers: int | None = None,
    ) -> dict[str, Any]:
        """Assemble a bounded reference_context dict for the given changed_items."""
        upcoming_cap = max(0, int(max_upcoming))
        related_cap = max(0, int(max_related))

        changed_keys: set[tuple[str, str]] = {(item.source, item.item_id) for item in changed_items}
        changed_threads: set[str] = set()
        changed_participants: set[str] = set()
        for item in changed_items:
            meta = item.metadata or {}
            raw_tid = meta.get("thread_id")
            if isinstance(raw_tid, str) and raw_tid.strip():
                changed_threads.add(raw_tid.strip())
            changed_participants.update(extract_participant_tokens(meta))

        upcoming_items: list[dict[str, Any]] = []
        upcoming_keys: set[tuple[str, str]] = set()
        if upcoming_cap > 0:
            for upcoming in self.upcoming_entries:
                if (upcoming.source, upcoming.item_id) in changed_keys:
                    continue
                upcoming_items.append(_clone_compact_item(upcoming.compact))
                upcoming_keys.add((upcoming.source, upcoming.item_id))
                if len(upcoming_items) >= upcoming_cap:
                    break

        related_items: list[dict[str, Any]] = []
        if related_cap > 0 and (changed_threads or changed_participants):
            for recent in self.recent_entries:
                key = (recent.source, recent.item_id)
                if key in changed_keys or key in upcoming_keys:
                    continue
                tid_match = bool(recent.thread_id) and recent.thread_id in changed_threads
                participant_match = bool(
                    changed_participants and recent.participants.intersection(changed_participants)
                )
                if tid_match or participant_match:
                    related_items.append(_clone_compact_item(recent.compact))
                    if len(related_items) >= related_cap:
                        break

        if max_timers is None:
            timers = [dict(timer) for timer in self.pending_timers]
        else:
            timers_cap = max(0, int(max_timers))
            timers = [dict(timer) for timer in self.pending_timers[:timers_cap]]

        return {
            "upcoming_items": upcoming_items,
            "related_items": related_items,
            "pending_timers": timers,
        }


def _parse_active_event_row(row: sqlite3.Row) -> tuple[str, str, str, dict[str, Any]] | None:
    """Parse an inbox_events row into (source, item_id, kind, metadata) or None if inactive/bad."""
    try:
        metadata = json.loads(row["metadata_json"])
    except (ValueError, TypeError):
        return None
    if not isinstance(metadata, dict) or is_item_inactive(metadata):
        return None
    return str(row["source"]), str(row["item_id"]), str(row["kind"]), metadata


def _has_related_lookup_keys(changed_items: list[InboxItem]) -> bool:
    """Return True if any changed item carries a thread_id or participant token."""
    for item in changed_items:
        meta = item.metadata or {}
        raw_tid = meta.get("thread_id")
        if isinstance(raw_tid, str) and raw_tid.strip():
            return True
        if extract_participant_tokens(meta):
            return True
    return False


def _build_upcoming_entries(
    rows: list[sqlite3.Row],
    *,
    route_tz: Any,
    now_dt: datetime,
    window_start: datetime,
    window_end: datetime,
    max_snippet_chars: int = 160,
) -> tuple[_UpcomingSnapshotEntry, ...]:
    """Filter, sort, and compact active scheduled rows into upcoming snapshot entries."""
    candidates: list[tuple[tuple[date, int, datetime, str, str], _UpcomingSnapshotEntry]] = []
    for row in rows:
        parsed = _parse_active_event_row(row)
        if parsed is None:
            continue
        source, item_id, kind, metadata = parsed
        schedule = extract_item_schedule(metadata)
        if schedule is None:
            continue
        sort_dt = resolve_upcoming_sort_time(
            schedule,
            route_tz=route_tz,
            now_utc=now_dt,
            window_start=window_start,
            window_end=window_end,
        )
        if sort_dt is None:
            continue
        candidates.append(
            (
                upcoming_sort_key(
                    schedule,
                    sort_dt,
                    route_tz=route_tz,
                    source=source,
                    item_id=item_id,
                ),
                _UpcomingSnapshotEntry(
                    source=source,
                    item_id=item_id,
                    compact=compact_reference_item(
                        source,
                        item_id,
                        kind,
                        metadata,
                        max_snippet_chars=max_snippet_chars,
                    ),
                ),
            )
        )
    candidates.sort(key=lambda entry: entry[0])
    return tuple(entry[1] for entry in candidates)


def _build_recent_entries(
    rows: list[sqlite3.Row],
    *,
    max_snippet_chars: int = 160,
) -> tuple[_RecentSnapshotEntry, ...]:
    """Parse active recent rows into indexed entries for thread/participant matching."""
    entries: list[_RecentSnapshotEntry] = []
    for row in rows:
        parsed = _parse_active_event_row(row)
        if parsed is None:
            continue
        source, item_id, kind, metadata = parsed
        raw_tid = metadata.get("thread_id")
        thread_id = raw_tid.strip() if isinstance(raw_tid, str) else ""
        entries.append(
            _RecentSnapshotEntry(
                source=source,
                item_id=item_id,
                thread_id=thread_id,
                participants=frozenset(extract_participant_tokens(metadata)),
                compact=compact_reference_item(
                    source,
                    item_id,
                    kind,
                    metadata,
                    max_snippet_chars=max_snippet_chars,
                ),
            )
        )
    return tuple(entries)


class ReferenceContextMixin:
    """SQLite store mixin providing reference context snapshot loading and assembly."""

    _conn: sqlite3.Connection
    _lock: threading.RLock

    def load_reference_context_snapshot(
        self,
        route_id: str,
        *,
        now_utc: datetime,
        lookahead_hours: int = 12,
        max_timers: int = 5,
        sources: set[str] | None = None,
        route_timezone: str | None = None,
        include_upcoming: bool = True,
        include_related: bool = True,
        upcoming_scan_limit: int = _MAX_UPCOMING_SCAN_ROWS,
        recent_scan_limit: int = _MAX_RECENT_SCAN_ROWS,
        max_snippet_chars: int = 160,
    ) -> ReferenceContextSnapshot:
        """Load bounded active reference candidates and pending timers in one locked read."""
        now_dt = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
        route_tz = resolve_route_timezone(route_timezone)
        window_start = now_dt - timedelta(minutes=30)
        window_end = now_dt + timedelta(hours=max(1, int(lookahead_hours)))
        timers_cap = max(0, int(max_timers))
        upcoming_limit = max(0, int(upcoming_scan_limit))
        recent_limit = max(0, int(recent_scan_limit))

        sources_empty = sources is not None and len(sources) == 0
        sources_json = json.dumps(sorted(sources)) if sources else None

        with self._lock:
            upcoming_rows = (
                self._conn.execute(
                    _UPCOMING_EVENTS_SQL,
                    (route_id, sources_json, sources_json, upcoming_limit),
                ).fetchall()
                if not sources_empty and include_upcoming and upcoming_limit > 0
                else []
            )
            recent_rows = (
                self._conn.execute(
                    _RECENT_EVENTS_SQL,
                    (route_id, sources_json, sources_json, recent_limit),
                ).fetchall()
                if not sources_empty and include_related and recent_limit > 0
                else []
            )
            timer_rows = (
                self._conn.execute(_PENDING_TIMERS_SQL, (route_id, timers_cap)).fetchall()
                if timers_cap > 0
                else []
            )

        upcoming_entries = _build_upcoming_entries(
            upcoming_rows,
            route_tz=route_tz,
            now_dt=now_dt,
            window_start=window_start,
            window_end=window_end,
            max_snippet_chars=max_snippet_chars,
        )
        recent_entries = _build_recent_entries(
            recent_rows,
            max_snippet_chars=max_snippet_chars,
        )
        pending_timers = tuple(
            {
                "id": str(row["id"]),
                "kind": str(row["kind"]),
                "due_at": str(row["due_at"]),
                "title": str(row["title"])[:160],
            }
            for row in timer_rows
        )
        return ReferenceContextSnapshot(
            upcoming_entries=upcoming_entries,
            recent_entries=recent_entries,
            pending_timers=pending_timers,
        )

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
        route_timezone: str | None = None,
        max_snippet_chars: int = 160,
    ) -> dict[str, Any]:
        """Query local SQLite for read-only cross-source context related to changed_items."""
        upcoming_cap = max(0, int(max_upcoming))
        related_cap = max(0, int(max_related))
        timers_cap = max(0, int(max_timers))
        snapshot = self.load_reference_context_snapshot(
            route_id,
            now_utc=now_utc,
            lookahead_hours=lookahead_hours,
            max_timers=timers_cap,
            sources=sources,
            route_timezone=route_timezone,
            include_upcoming=upcoming_cap > 0,
            include_related=related_cap > 0 and _has_related_lookup_keys(changed_items),
            max_snippet_chars=max_snippet_chars,
        )
        return snapshot.assemble(
            changed_items=changed_items,
            max_upcoming=upcoming_cap,
            max_related=related_cap,
            max_timers=timers_cap,
        )
