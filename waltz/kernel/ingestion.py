"""Stage 2 source ingestion, vanished item synthesis, and event time parsing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from waltz.kernel.models import (
    DEFAULT_MAX_REFETCH_PER_POLL,
    MAX_REFETCH_PER_POLL_CAP,
    InboxItem,
    RefetchResult,
    SourceError,
    compute_snapshot_hash,
)
from waltz.kernel.ports import SourceAdapter
from waltz.kernel.schedule import extract_remind_before_target

_REMIND_BEFORE_GRACE_MINUTES = -5.0


@dataclass(frozen=True)
class SourcePollOutcome:
    """Per-source poll result metadata used for source_state and vanished-item checks."""

    source: str
    ok: bool
    truncated: bool
    lookahead_hours: float | None
    track_vanished: bool = False
    max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL
    error: str = ""


def synthesize_deleted_item(stored: InboxItem, deleted_at_iso: str) -> InboxItem:
    """Synthesize a deleted InboxItem snapshot from a previously stored item."""
    meta = dict(stored.metadata)
    meta["status"] = "deleted"
    meta["lifecycle"] = "deleted"
    meta["deleted_at"] = deleted_at_iso
    return InboxItem(
        source=stored.source,
        item_id=stored.item_id,
        kind=stored.kind,
        snapshot_hash=compute_snapshot_hash({"id": stored.item_id, "status": "deleted"}),
        metadata=meta,
    )


def synthesize_vanished_item(
    stored: InboxItem,
    vanished_at_iso: str,
    *,
    refetch_error: str | None = None,
) -> InboxItem:
    """Synthesize a vanished InboxItem snapshot from a previously stored item."""
    meta = dict(stored.metadata)
    meta["status"] = "vanished"
    meta["lifecycle"] = "deleted"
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


def build_vanished_refetch_fallback(
    source: str,
    candidates: list[InboxItem],
    *,
    cap: int,
    started_iso: str,
    err_msg: str,
) -> tuple[SourceError, list[InboxItem], dict[str, Any]]:
    """Build unified SourceError, synthesized vanished items, and diagnostic entry on refetch failure."""
    source_error = SourceError(source=source, error=err_msg)
    synthesized = [
        synthesize_vanished_item(stored, started_iso, refetch_error=err_msg)
        for stored in candidates
    ]
    diagnostic: dict[str, Any] = {
        "candidates": len(candidates),
        "cap": cap,
        "vanished_refetch_capped": False,
        "refetched": 0,
        "deleted": 0,
        "vanished": len(candidates),
        "error": err_msg[:200],
    }
    return source_error, synthesized, diagnostic


def apply_refetch_result(
    source: str,
    candidates: list[InboxItem],
    refetch_result: RefetchResult,
    *,
    cap: int,
    started_iso: str,
    polled_items: list[InboxItem],
    source_errors: list[SourceError],
) -> dict[str, Any]:
    """Reconcile vanished-item refetch results into polled_items, source_errors, and diagnostics."""
    candidates_by_id = {stored.item_id: stored for stored in candidates}
    accounted_ids: set[str] = set()
    refetched_count = 0
    for refetched_item in refetch_result.items:
        polled_items.append(refetched_item)
        accounted_ids.add(refetched_item.item_id)
        refetched_count += 1

    deleted_count = 0
    for del_id in refetch_result.deleted_ids:
        deleted_item = candidates_by_id.get(del_id)
        if deleted_item is not None and del_id not in accounted_ids:
            polled_items.append(synthesize_deleted_item(deleted_item, started_iso))
            accounted_ids.add(del_id)
            deleted_count += 1

    missing_ids = [stored.item_id for stored in candidates if stored.item_id not in accounted_ids]
    vanished_count = 0
    refetch_err = (refetch_result.error or "").strip() or None
    for item_id in missing_ids:
        stored = candidates_by_id[item_id]
        polled_items.append(
            synthesize_vanished_item(stored, started_iso, refetch_error=refetch_err)
        )
        vanished_count += 1

    if vanished_count > 0:
        warn_msg = (
            f"vanished refetch fallback ({vanished_count} item(s)): {refetch_err}"
            if refetch_err
            else f"vanished refetch fallback ({vanished_count} item(s))"
        )
        source_errors.append(SourceError(source=source, error=warn_msg))

    diag_entry: dict[str, Any] = {
        "candidates": len(candidates),
        "cap": cap,
        "vanished_refetch_capped": False,
        "refetched": refetched_count,
        "deleted": deleted_count,
        "vanished": vanished_count,
    }
    if refetch_err:
        diag_entry["error"] = refetch_err[:200]
    return diag_entry


def _extract_future_event_time(item: InboxItem) -> datetime | None:
    """Return a UTC datetime eligible for remind_before alerts, or None."""
    return extract_remind_before_target(item.metadata)


class _IngestionStageMixin:
    _sources_by_route: dict[str, list[SourceAdapter]]

    def _poll_sources_with_meta(
        self,
        route_id: str,
    ) -> tuple[list[InboxItem], list[SourceError], list[SourcePollOutcome]]:
        adapters = self._sources_by_route.get(route_id, [])
        collected: list[InboxItem] = []
        errors: list[SourceError] = []
        outcomes: list[SourcePollOutcome] = []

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
                    SourcePollOutcome(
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
                SourcePollOutcome(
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
