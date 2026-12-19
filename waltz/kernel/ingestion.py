"""Stage 2 source ingestion, vanished item synthesis, and event time parsing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from waltz.kernel.models import (
    DEFAULT_MAX_REFETCH_PER_POLL,
    MAX_REFETCH_PER_POLL_CAP,
    InboxItem,
    SourceError,
    compute_snapshot_hash,
)
from waltz.kernel.ports import SourceAdapter

_REMIND_BEFORE_GRACE_MINUTES = -5.0

_INACTIVE_ITEM_STATUSES = frozenset({"removed", "cancelled", "canceled", "deleted", "vanished"})


@dataclass(frozen=True)
class _SourcePollOutcome:
    """Per-source poll result metadata used for source_state and vanished-item checks."""

    source: str
    ok: bool
    truncated: bool
    lookahead_hours: float | None
    track_vanished: bool = False
    max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL
    error: str = ""


def _synthesize_deleted_item(stored: InboxItem, deleted_at_iso: str) -> InboxItem:
    """Synthesize a deleted InboxItem snapshot from a previously stored item."""
    meta = dict(stored.metadata)
    meta["status"] = "deleted"
    meta["deleted_at"] = deleted_at_iso
    return InboxItem(
        source=stored.source,
        item_id=stored.item_id,
        kind=stored.kind,
        snapshot_hash=compute_snapshot_hash({"id": stored.item_id, "status": "deleted"}),
        metadata=meta,
    )


def _synthesize_vanished_item(
    stored: InboxItem,
    vanished_at_iso: str,
    *,
    refetch_error: str | None = None,
) -> InboxItem:
    """Synthesize a vanished InboxItem snapshot from a previously stored item."""
    meta = dict(stored.metadata)
    meta["status"] = "vanished"
    meta["vanished_at"] = vanished_at_iso
    if refetch_error:
        meta["refetch_error"] = refetch_error[:200]
    return InboxItem(
        source=stored.source,
        item_id=stored.item_id,
        kind=stored.kind,
        snapshot_hash=compute_snapshot_hash({"id": stored.item_id, "status": "vanished"}),
        metadata=meta,
    )


def _parse_aware_utc_iso(value: Any) -> datetime | None:
    """Parse a timezone-aware ISO-8601 datetime string into UTC, or return None."""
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


def _extract_future_event_time(item: InboxItem) -> datetime | None:
    """Return a UTC datetime for an item's start/due_at/timestamp if timezone-aware."""
    meta = item.metadata or {}
    for key in ("start", "due_at", "timestamp"):
        dt = _parse_aware_utc_iso(meta.get(key))
        if dt is not None:
            return dt
    return None


def _parse_date_only_iso(value: Any) -> date | None:
    """Parse a strict YYYY-MM-DD ISO date string, or return None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _resolve_route_timezone(timezone_name: str | None) -> ZoneInfo | timezone:
    """Resolve a route's IANA timezone name, falling back to UTC."""
    raw = (timezone_name or "").strip() or "UTC"
    try:
        return ZoneInfo(raw)
    except Exception:
        return UTC


def _extract_scheduled_time(item: InboxItem) -> datetime | None:
    """Return a UTC datetime for an item's start or due_at if timezone-aware."""
    meta = item.metadata or {}
    for key in ("start", "due_at"):
        dt = _parse_aware_utc_iso(meta.get(key))
        if dt is not None:
            return dt
    return None


def _is_inactive_item_metadata(metadata: dict[str, Any] | None) -> bool:
    """Return True when item metadata marks an event as removed or cancelled."""
    if not isinstance(metadata, dict):
        return False
    raw_status = metadata.get("status")
    if not isinstance(raw_status, str):
        return False
    return raw_status.strip().lower() in _INACTIVE_ITEM_STATUSES


class _IngestionStageMixin:
    _sources_by_route: dict[str, list[SourceAdapter]]

    def _poll_sources_with_meta(
        self,
        route_id: str,
    ) -> tuple[list[InboxItem], list[SourceError], list[_SourcePollOutcome]]:
        adapters = self._sources_by_route.get(route_id, [])
        collected: list[InboxItem] = []
        errors: list[SourceError] = []
        outcomes: list[_SourcePollOutcome] = []

        for adapter in adapters:
            source_name = getattr(adapter, "name", type(adapter).__name__)
            raw_lookahead = getattr(adapter, "lookahead_hours", None)
            lookahead_hours: float | None = (
                float(raw_lookahead)
                if isinstance(raw_lookahead, (int, float))
                and not isinstance(raw_lookahead, bool)
                and raw_lookahead > 0
                else None
            )
            track_vanished = bool(getattr(adapter, "track_vanished", False))
            raw_max_refetch = getattr(adapter, "max_refetch_per_poll", DEFAULT_MAX_REFETCH_PER_POLL)
            max_refetch_per_poll = (
                max(1, min(MAX_REFETCH_PER_POLL_CAP, raw_max_refetch))
                if isinstance(raw_max_refetch, int) and not isinstance(raw_max_refetch, bool)
                else DEFAULT_MAX_REFETCH_PER_POLL
            )
            try:
                items, err = adapter.poll()
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {exc}"
                errors.append(SourceError(source=source_name, error=err_msg))
                outcomes.append(
                    _SourcePollOutcome(
                        source=source_name,
                        ok=False,
                        truncated=False,
                        lookahead_hours=lookahead_hours,
                        track_vanished=track_vanished,
                        max_refetch_per_poll=max_refetch_per_poll,
                        error=err_msg,
                    )
                )
                continue

            truncated = bool(getattr(adapter, "last_poll_truncated", False))
            if err:
                errors.append(SourceError(source=source_name, error=err))
            if items:
                collected.extend(items)
            outcomes.append(
                _SourcePollOutcome(
                    source=source_name,
                    ok=not bool(err),
                    truncated=truncated,
                    lookahead_hours=lookahead_hours,
                    track_vanished=track_vanished,
                    max_refetch_per_poll=max_refetch_per_poll,
                    error=err or "",
                )
            )

        return collected, errors, outcomes

    def _poll_sources(self, route_id: str) -> tuple[list[InboxItem], list[SourceError]]:
        collected, errors, _ = self._poll_sources_with_meta(route_id)
        return collected, errors
