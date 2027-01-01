"""Daily brief context collection, lookahead sorting, sanitization, and coverage notes."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from waltz.kernel.formatting import (
    MAX_BRIEF_ERROR_CHARS,
    MAX_BRIEF_ID_CHARS,
    MAX_BRIEF_SOURCE_CHARS,
    extract_item_title,
    extract_linked_item_summary,
    sanitize_single_line,
)
from waltz.kernel.ingestion import SourcePollOutcome
from waltz.kernel.lifecycle import is_item_inactive
from waltz.kernel.models import (
    DEFAULT_TRIAGE_CONTEXT_DETAIL,
    TRIAGE_CONTEXT_PRESETS,
    InboxItem,
    RouteConfig,
    SourceError,
    resolve_triage_context_preset,
)
from waltz.kernel.ports import SourceAdapter
from waltz.kernel.schedule import (
    AllDaySchedule,
    extract_item_schedule,
    resolve_route_timezone,
    resolve_upcoming_sort_time,
    upcoming_sort_key,
)
from waltz.kernel.store import WaltzStore, format_utc_timestamp

_DAILY_BRIEF_UPCOMING_HOURS = 48
_DAILY_BRIEF_PAST_GRACE_MINUTES = 30
_DAILY_BRIEF_MAX_UPCOMING = 15
_DAILY_BRIEF_MAX_INBOX = 15
_DAILY_BRIEF_MAX_TIMERS = 10
_DAILY_BRIEF_MAX_SOURCES = 30
_DAILY_BRIEF_MAX_COVERAGE_NOTES = 20
_DEFAULT_BRIEF_SNIPPET_CHARS = TRIAGE_CONTEXT_PRESETS[
    DEFAULT_TRIAGE_CONTEXT_DETAIL
].max_snippet_length

_VALID_BRIEF_SOURCE_STATUSES = frozenset({"ok", "error", "not_polled", "unknown"})


def _normalize_lookahead_hours(value: Any) -> int | float | None:
    """Return a positive int/float lookahead window (int when whole), or None."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return int(value) if float(value).is_integer() else float(value)
    return None


def _sanitize_brief_upcoming_entry(
    raw: dict[str, Any],
    *,
    stale: bool | None = None,
    last_ok_at: str | None = None,
) -> dict[str, Any]:
    """Return a strictly bounded upcoming event dict for Daily Brief context."""
    entry: dict[str, Any] = {
        "source": sanitize_single_line(raw.get("source"), max_chars=MAX_BRIEF_SOURCE_CHARS),
        "item_id": sanitize_single_line(raw.get("item_id"), max_chars=MAX_BRIEF_ID_CHARS),
        "kind": sanitize_single_line(raw.get("kind"), max_chars=MAX_BRIEF_SOURCE_CHARS),
        "title": sanitize_single_line(raw.get("title"), max_chars=160),
    }
    for key in ("start", "end", "due_at", "status"):
        val = sanitize_single_line(raw.get(key), max_chars=80)
        if val:
            entry[key] = val
    location = sanitize_single_line(raw.get("location"), max_chars=120)
    if location:
        entry["location"] = location
    if raw.get("all_day") is True:
        entry["all_day"] = True
    is_stale = bool(raw.get("stale")) if stale is None else bool(stale)
    if is_stale:
        entry["stale"] = True
        entry["freshness"] = "last_known_cached"
        effective_last_ok = sanitize_single_line(
            last_ok_at if last_ok_at is not None else raw.get("last_ok_at"),
            max_chars=64,
        )
        if effective_last_ok:
            entry["last_ok_at"] = effective_last_ok
    return entry


def _compact_brief_upcoming_item(
    item: InboxItem,
    *,
    stale: bool = False,
    last_ok_at: str | None = None,
) -> dict[str, Any]:
    """Build a bounded upcoming event summary for Daily Brief context."""
    meta = item.metadata or {}
    is_all_day = isinstance(extract_item_schedule(meta), AllDaySchedule)
    return _sanitize_brief_upcoming_entry(
        {
            "source": item.source,
            "item_id": item.item_id,
            "kind": item.kind,
            "title": extract_item_title(item),
            "start": meta.get("start"),
            "end": meta.get("end"),
            "due_at": meta.get("due_at"),
            "status": meta.get("status"),
            "location": meta.get("location"),
            **({"all_day": True} if is_all_day else {}),
        },
        stale=stale,
        last_ok_at=last_ok_at,
    )


def _sanitize_brief_inbox_entry(
    raw: dict[str, Any],
    *,
    max_snippet_chars: int = _DEFAULT_BRIEF_SNIPPET_CHARS,
) -> dict[str, Any]:
    """Return a strictly bounded active inbox dict for Daily Brief context."""
    return {
        "source": sanitize_single_line(raw.get("source"), max_chars=MAX_BRIEF_SOURCE_CHARS),
        "item_id": sanitize_single_line(raw.get("item_id"), max_chars=MAX_BRIEF_ID_CHARS),
        "kind": sanitize_single_line(raw.get("kind"), max_chars=MAX_BRIEF_SOURCE_CHARS),
        "title": sanitize_single_line(raw.get("title"), max_chars=160),
        "sender": sanitize_single_line(raw.get("sender"), max_chars=120),
        "timestamp": sanitize_single_line(raw.get("timestamp"), max_chars=80),
        "snippet": sanitize_single_line(
            raw.get("snippet"), max_chars=max(0, int(max_snippet_chars))
        ),
    }


def _compact_brief_inbox_item(
    item: InboxItem,
    *,
    max_snippet_chars: int = _DEFAULT_BRIEF_SNIPPET_CHARS,
) -> dict[str, Any]:
    """Build a bounded active inbox summary for Daily Brief context."""
    meta = item.metadata or {}
    return _sanitize_brief_inbox_entry(
        {
            "source": item.source,
            "item_id": item.item_id,
            "kind": item.kind,
            "title": extract_item_title(item),
            "sender": meta.get("sender") or meta.get("organizer"),
            "timestamp": meta.get("timestamp") or meta.get("start") or meta.get("due_at"),
            "snippet": meta.get("snippet") or meta.get("summary"),
        },
        max_snippet_chars=max_snippet_chars,
    )


def _sanitize_brief_timer_entry(raw: dict[str, Any]) -> dict[str, Any]:
    """Return a strictly bounded pending timer dict for Daily Brief context."""
    entry: dict[str, Any] = {
        "id": sanitize_single_line(raw.get("id"), max_chars=MAX_BRIEF_ID_CHARS),
        "title": sanitize_single_line(raw.get("title"), max_chars=160),
        "due_at": sanitize_single_line(raw.get("due_at"), max_chars=64),
    }
    raw_linked = raw.get("linked_item")
    if isinstance(raw_linked, dict):
        src = sanitize_single_line(raw_linked.get("source"), max_chars=MAX_BRIEF_SOURCE_CHARS)
        iid = sanitize_single_line(raw_linked.get("item_id"), max_chars=MAX_BRIEF_ID_CHARS)
        if src and iid:
            linked: dict[str, Any] = {
                "source": src,
                "item_id": iid,
                "found": bool(raw_linked.get("found")),
            }
            linked_title = sanitize_single_line(raw_linked.get("title"), max_chars=160)
            if linked_title:
                linked["title"] = linked_title
            entry["linked_item"] = linked
    return entry


def _sanitize_brief_source_health_entry(raw: dict[str, Any]) -> dict[str, Any]:
    """Return a strictly bounded source health dict for Daily Brief context."""
    raw_status = sanitize_single_line(raw.get("status"), max_chars=32).lower()
    status = raw_status if raw_status in _VALID_BRIEF_SOURCE_STATUSES else "unknown"
    last_ok = sanitize_single_line(raw.get("last_ok_at"), max_chars=64)
    entry: dict[str, Any] = {
        "source": sanitize_single_line(raw.get("source"), max_chars=MAX_BRIEF_SOURCE_CHARS)
        or "unknown",
        "status": status,
        "last_ok_at": last_ok or None,
    }
    if raw.get("truncated"):
        entry["truncated"] = True
    if raw.get("partial"):
        entry["partial"] = True
    lh = _normalize_lookahead_hours(raw.get("lookahead_hours"))
    if lh is not None:
        entry["lookahead_hours"] = lh
    err = sanitize_single_line(raw.get("error"), max_chars=MAX_BRIEF_ERROR_CHARS)
    if err:
        entry["error"] = err
    return entry


def _sanitize_brief_coverage_note(raw: Any) -> dict[str, Any] | None:
    """Return a strictly bounded structured coverage note dict, or None if empty."""
    if isinstance(raw, str):
        detail = sanitize_single_line(raw, max_chars=240)
        return {"detail": detail} if detail else None
    if not isinstance(raw, dict):
        return None
    note: dict[str, Any] = {}
    for key, limit in (
        ("code", 48),
        ("source", MAX_BRIEF_SOURCE_CHARS),
        ("section", 48),
        ("detail", 240),
    ):
        val = sanitize_single_line(raw.get(key), max_chars=limit)
        if val:
            note[key] = val
    for num_key in ("shown", "total", "brief_window_hours"):
        num_val = raw.get(num_key)
        if isinstance(num_val, int) and not isinstance(num_val, bool):
            note[num_key] = num_val
    lh = _normalize_lookahead_hours(raw.get("lookahead_hours"))
    if lh is not None:
        note["lookahead_hours"] = lh
    return note or None


def summarize_brief_context_counts(brief_context: dict[str, Any]) -> dict[str, int]:
    """Return compact observability counts for a Daily Brief context snapshot."""
    source_health = brief_context.get("source_health")
    degraded = (
        sum(
            1
            for entry in source_health
            if isinstance(entry, dict)
            and (entry.get("status") != "ok" or bool(entry.get("truncated")))
        )
        if isinstance(source_health, list)
        else 0
    )
    upcoming = brief_context.get("upcoming_events")
    inbox = brief_context.get("active_inbox_items")
    timers = brief_context.get("pending_timers")
    return {
        "upcoming_events": len(upcoming) if isinstance(upcoming, list) else 0,
        "active_inbox_items": len(inbox) if isinstance(inbox, list) else 0,
        "pending_timers": len(timers) if isinstance(timers, list) else 0,
        "degraded_sources": degraded,
    }


def _collect_polled_upcoming_candidates(
    deduped_polled: dict[tuple[str, str], InboxItem],
    *,
    route_tz: ZoneInfo | timezone,
    started_utc: datetime,
    window_start: datetime,
    window_end: datetime,
) -> tuple[
    list[tuple[tuple[date, int, datetime, str, str], str, str, dict[str, Any]]],
    set[tuple[str, str]],
]:
    """Filter active polled items falling into the Daily Brief upcoming window."""
    candidates: list[tuple[tuple[date, int, datetime, str, str], str, str, dict[str, Any]]] = []
    seen_keys: set[tuple[str, str]] = set()
    for (src, item_id), item in deduped_polled.items():
        if is_item_inactive(item.metadata):
            continue
        schedule = extract_item_schedule(item.metadata)
        if schedule is None:
            continue
        sched_dt = resolve_upcoming_sort_time(
            schedule,
            route_tz=route_tz,
            now_utc=started_utc,
            window_start=window_start,
            window_end=window_end,
        )
        if sched_dt is None:
            continue
        seen_keys.add((src, item_id))
        candidates.append(
            (
                upcoming_sort_key(
                    schedule,
                    sched_dt,
                    route_tz=route_tz,
                    source=src,
                    item_id=item_id,
                ),
                src,
                item_id,
                _compact_brief_upcoming_item(item, stale=False),
            )
        )
    return candidates, seen_keys


def _collect_brief_inbox_items(
    deduped_polled: dict[tuple[str, str], InboxItem],
    upcoming_seen_keys: set[tuple[str, str]],
    *,
    max_snippet_chars: int = _DEFAULT_BRIEF_SNIPPET_CHARS,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Build bounded active non-calendar inbox items not already listed in upcoming_events."""
    candidates: list[dict[str, Any]] = []
    for (src, item_id), item in deduped_polled.items():
        if is_item_inactive(item.metadata):
            continue
        if (src, item_id) in upcoming_seen_keys:
            continue
        if item.kind == "calendar_event":
            continue
        candidates.append(_compact_brief_inbox_item(item, max_snippet_chars=max_snippet_chars))

    total = len(candidates)
    return candidates[:_DAILY_BRIEF_MAX_INBOX], total, total > _DAILY_BRIEF_MAX_INBOX


def _build_brief_source_health(
    ordered_sources: list[str],
    *,
    source_states: dict[str, dict[str, Any]],
    outcomes_by_source: dict[str, SourcePollOutcome],
    errors_by_source: dict[str, str],
    failed_sources: set[str],
    polled_sources_with_items: set[str],
) -> list[dict[str, Any]]:
    """Assemble sanitized per-source health entries for the Daily Brief snapshot."""
    source_health: list[dict[str, Any]] = []
    for src in ordered_sources[:_DAILY_BRIEF_MAX_SOURCES]:
        state = source_states.get(src, {})
        src_outcome = outcomes_by_source.get(src)
        err_text = errors_by_source.get(src, "")
        is_error = src in failed_sources or bool(err_text)
        if is_error:
            status = "error"
        elif src_outcome is not None:
            status = "ok"
        else:
            status = "not_polled"
        raw_entry: dict[str, Any] = {
            "source": src,
            "status": status,
            "last_ok_at": state.get("last_ok_at"),
        }
        if src_outcome is not None and src_outcome.truncated:
            raw_entry["truncated"] = True
        if is_error and src in polled_sources_with_items:
            raw_entry["partial"] = True
        if src_outcome is not None and src_outcome.lookahead_hours is not None:
            raw_entry["lookahead_hours"] = src_outcome.lookahead_hours
        if is_error:
            raw_entry["error"] = err_text or sanitize_single_line(
                state.get("last_error"), max_chars=MAX_BRIEF_ERROR_CHARS
            )
        source_health.append(_sanitize_brief_source_health_entry(raw_entry))
    return source_health


def _build_brief_coverage_notes(
    source_health: list[dict[str, Any]],
    *,
    section_caps: tuple[tuple[str, int, int, bool], ...],
) -> list[dict[str, Any]]:
    """Build bounded coverage notes describing section caps and degraded/narrow sources."""
    notes: list[dict[str, Any]] = []
    for section, shown, total, is_truncated in section_caps:
        if is_truncated:
            notes.append(
                {
                    "code": "section_capped",
                    "section": section,
                    "shown": shown,
                    "total": total,
                }
            )
    for health_entry in source_health:
        src_name = health_entry["source"]
        if health_entry.get("truncated"):
            notes.append(
                {
                    "code": "source_truncated",
                    "source": src_name,
                    "detail": "poll truncated (collection incomplete)",
                }
            )
        lh = health_entry.get("lookahead_hours")
        if (
            isinstance(lh, (int, float))
            and not isinstance(lh, bool)
            and lh < _DAILY_BRIEF_UPCOMING_HOURS
        ):
            notes.append(
                {
                    "code": "narrow_lookahead",
                    "source": src_name,
                    "lookahead_hours": lh,
                    "brief_window_hours": _DAILY_BRIEF_UPCOMING_HOURS,
                }
            )
        if health_entry["status"] == "error":
            detail = (
                "poll errored after partial results; fresh items kept, "
                "coverage degraded, and any cached-only items marked stale/last-known"
                if health_entry.get("partial")
                else "poll failed; any cached items from this source are marked stale/last-known"
            )
            notes.append(
                {
                    "code": "source_error",
                    "source": src_name,
                    "detail": detail,
                }
            )
        elif health_entry["status"] == "not_polled":
            notes.append(
                {
                    "code": "source_not_polled",
                    "source": src_name,
                    "detail": "configured source was not polled in this wake",
                }
            )
    return notes[:_DAILY_BRIEF_MAX_COVERAGE_NOTES]


def sanitize_brief_sections_for_payload(
    brief_context: dict[str, Any],
    *,
    max_snippet_chars: int = _DEFAULT_BRIEF_SNIPPET_CHARS,
) -> dict[str, list[Any]]:
    """Return bounded, sanitized Daily Brief sections ready for payload rendering."""
    sections: dict[str, list[Any]] = {}
    coverage_notes = brief_context.get("coverage_notes")
    if isinstance(coverage_notes, list) and coverage_notes:
        sanitized_notes = [
            note
            for raw_note in coverage_notes[:_DAILY_BRIEF_MAX_COVERAGE_NOTES]
            if (note := _sanitize_brief_coverage_note(raw_note)) is not None
        ]
        if sanitized_notes:
            sections["coverage_notes"] = sanitized_notes

    dict_sections: tuple[tuple[str, int, Callable[[dict[str, Any]], dict[str, Any]]], ...] = (
        ("source_health", _DAILY_BRIEF_MAX_SOURCES, _sanitize_brief_source_health_entry),
        ("upcoming_events", _DAILY_BRIEF_MAX_UPCOMING, _sanitize_brief_upcoming_entry),
        (
            "active_inbox_items",
            _DAILY_BRIEF_MAX_INBOX,
            lambda entry: _sanitize_brief_inbox_entry(entry, max_snippet_chars=max_snippet_chars),
        ),
        ("pending_timers", _DAILY_BRIEF_MAX_TIMERS, _sanitize_brief_timer_entry),
    )
    for section_key, max_items, sanitizer in dict_sections:
        raw_entries = brief_context.get(section_key)
        if isinstance(raw_entries, list) and raw_entries:
            sanitized = [
                sanitizer(entry) for entry in raw_entries[:max_items] if isinstance(entry, dict)
            ]
            if sanitized:
                sections[section_key] = sanitized
    return sections


def _resolve_brief_source_inputs(
    route: RouteConfig,
    source_errors: list[SourceError],
    poll_outcomes: list[SourcePollOutcome] | None,
    registered_adapters: Sequence[SourceAdapter],
) -> tuple[list[str], dict[str, SourcePollOutcome], dict[str, str], set[str]]:
    """Resolve ordered source names, poll outcomes, sanitized errors, and failed sources."""
    outcomes_by_source: dict[str, SourcePollOutcome] = {
        outcome.source: outcome for outcome in (poll_outcomes or [])
    }
    errors_by_source: dict[str, str] = {}
    for err in source_errors:
        errors_by_source[err.source] = sanitize_single_line(
            err.error, max_chars=MAX_BRIEF_ERROR_CHARS
        )
    for src_name, outcome in outcomes_by_source.items():
        if not outcome.ok and src_name not in errors_by_source:
            errors_by_source[src_name] = sanitize_single_line(
                outcome.error, max_chars=MAX_BRIEF_ERROR_CHARS
            )

    raw_source_order = (
        [outcome.source for outcome in poll_outcomes]
        if poll_outcomes is not None
        else [getattr(adapter, "name", type(adapter).__name__) for adapter in registered_adapters]
    )
    ordered_sources: list[str] = []
    seen_sources: set[str] = set()
    for src in [*raw_source_order, *route.sources, *errors_by_source]:
        if isinstance(src, str) and src and src not in seen_sources:
            seen_sources.add(src)
            ordered_sources.append(src)

    failed_sources = {
        src
        for src in ordered_sources
        if src in errors_by_source or (src in outcomes_by_source and not outcomes_by_source[src].ok)
    }
    return ordered_sources, outcomes_by_source, errors_by_source, failed_sources


def _collect_cached_fallback_upcoming(
    store: WaltzStore,
    route_id: str,
    *,
    route_timezone: str | None,
    route_tz: ZoneInfo | timezone,
    failed_sources: set[str],
    source_states: dict[str, dict[str, Any]],
    deduped_polled: dict[tuple[str, str], InboxItem],
    upcoming_seen_keys: set[tuple[str, str]],
    started_utc: datetime,
    window_start: datetime,
    window_end: datetime,
) -> list[tuple[tuple[date, int, datetime, str, str], str, str, dict[str, Any]]]:
    """Collect stale cached upcoming items for sources whose poll failed."""
    if not failed_sources:
        return []
    cached_ref = store.build_reference_context(
        route_id,
        changed_items=[],
        now_utc=started_utc,
        lookahead_hours=_DAILY_BRIEF_UPCOMING_HOURS,
        max_upcoming=_DAILY_BRIEF_MAX_UPCOMING,
        max_related=0,
        max_timers=0,
        sources=failed_sources,
        route_timezone=route_timezone,
    )
    fallback: list[tuple[tuple[date, int, datetime, str, str], str, str, dict[str, Any]]] = []
    for cached_entry in cached_ref.get("upcoming_items", []):
        if not isinstance(cached_entry, dict):
            continue
        src = str(cached_entry.get("source") or "")
        item_id = str(cached_entry.get("item_id") or "")
        if (
            src not in failed_sources
            or not item_id
            or (src, item_id) in upcoming_seen_keys
            or (src, item_id) in deduped_polled
        ):
            continue
        if is_item_inactive(cached_entry):
            continue
        schedule = extract_item_schedule(cached_entry)
        if schedule is None:
            continue
        sched_dt = resolve_upcoming_sort_time(
            schedule,
            route_tz=route_tz,
            now_utc=started_utc,
            window_start=window_start,
            window_end=window_end,
        )
        if sched_dt is None:
            continue
        src_last_ok = (source_states.get(src) or {}).get("last_ok_at")
        entry_payload = (
            {**cached_entry, "all_day": True}
            if isinstance(schedule, AllDaySchedule)
            else cached_entry
        )
        stale_entry = _sanitize_brief_upcoming_entry(
            entry_payload,
            stale=True,
            last_ok_at=src_last_ok if isinstance(src_last_ok, str) else None,
        )
        upcoming_seen_keys.add((src, item_id))
        fallback.append(
            (
                upcoming_sort_key(
                    schedule,
                    sched_dt,
                    route_tz=route_tz,
                    source=src,
                    item_id=item_id,
                ),
                src,
                item_id,
                stale_entry,
            )
        )
    return fallback


def _collect_brief_pending_timers(
    store: WaltzStore,
    route_id: str,
) -> tuple[list[dict[str, Any]], int, bool]:
    """Load and sanitize bounded pending timers for the Daily Brief snapshot."""
    all_pending_timers = store.list_timers(route_id, status="pending")
    total = len(all_pending_timers)
    timers = [
        _sanitize_brief_timer_entry(
            {
                "id": timer.id,
                "title": timer.title,
                "due_at": timer.due_at,
                **(
                    {"linked_item": linked}
                    if (linked := extract_linked_item_summary(timer)) is not None
                    else {}
                ),
            }
        )
        for timer in all_pending_timers[:_DAILY_BRIEF_MAX_TIMERS]
    ]
    return timers, total, total > _DAILY_BRIEF_MAX_TIMERS


def build_daily_brief_context(
    store: WaltzStore,
    route: RouteConfig,
    now_utc: datetime,
    *,
    polled_items: list[InboxItem],
    source_errors: list[SourceError],
    poll_outcomes: list[SourcePollOutcome] | None = None,
    configured_sources: Sequence[SourceAdapter] | None = None,
) -> dict[str, Any]:
    """Build a bounded, freshness-aware context snapshot for daily_brief / force_brief wakes."""
    started_utc = now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
    started_iso = format_utc_timestamp(started_utc)
    route_tz = resolve_route_timezone(route.timezone)
    window_start = started_utc - timedelta(minutes=_DAILY_BRIEF_PAST_GRACE_MINUTES)
    window_end = started_utc + timedelta(hours=_DAILY_BRIEF_UPCOMING_HOURS)

    ordered_sources, outcomes_by_source, errors_by_source, failed_sources = (
        _resolve_brief_source_inputs(
            route,
            source_errors,
            poll_outcomes,
            configured_sources or (),
        )
    )
    source_states = store.get_source_states(route.route_id)
    deduped_polled = {(item.source, item.item_id): item for item in polled_items}
    polled_sources_with_items = {src for (src, _item_id) in deduped_polled}

    upcoming_candidates, candidate_seen_keys = _collect_polled_upcoming_candidates(
        deduped_polled,
        route_tz=route_tz,
        started_utc=started_utc,
        window_start=window_start,
        window_end=window_end,
    )
    upcoming_candidates.extend(
        _collect_cached_fallback_upcoming(
            store,
            route.route_id,
            route_timezone=route.timezone,
            route_tz=route_tz,
            failed_sources=failed_sources,
            source_states=source_states,
            deduped_polled=deduped_polled,
            upcoming_seen_keys=candidate_seen_keys,
            started_utc=started_utc,
            window_start=window_start,
            window_end=window_end,
        )
    )
    upcoming_candidates.sort(key=lambda entry: entry[0])
    upcoming_total = len(upcoming_candidates)
    upcoming_truncated = upcoming_total > _DAILY_BRIEF_MAX_UPCOMING
    selected_upcoming = upcoming_candidates[:_DAILY_BRIEF_MAX_UPCOMING]
    upcoming_events = [entry[3] for entry in selected_upcoming]
    upcoming_seen_keys = {(entry[1], entry[2]) for entry in selected_upcoming}

    preset = resolve_triage_context_preset(route.settings.get("triage_context_detail"))
    active_inbox_items, active_inbox_total, active_inbox_truncated = _collect_brief_inbox_items(
        deduped_polled,
        upcoming_seen_keys,
        max_snippet_chars=preset.max_snippet_length,
    )
    pending_timers, pending_timers_total, pending_timers_truncated = _collect_brief_pending_timers(
        store, route.route_id
    )
    source_health = _build_brief_source_health(
        ordered_sources,
        source_states=source_states,
        outcomes_by_source=outcomes_by_source,
        errors_by_source=errors_by_source,
        failed_sources=failed_sources,
        polled_sources_with_items=polled_sources_with_items,
    )
    coverage_notes = _build_brief_coverage_notes(
        source_health,
        section_caps=(
            ("upcoming_events", _DAILY_BRIEF_MAX_UPCOMING, upcoming_total, upcoming_truncated),
            (
                "active_inbox_items",
                _DAILY_BRIEF_MAX_INBOX,
                active_inbox_total,
                active_inbox_truncated,
            ),
            (
                "pending_timers",
                _DAILY_BRIEF_MAX_TIMERS,
                pending_timers_total,
                pending_timers_truncated,
            ),
        ),
    )

    return {
        "snapshot_at": started_iso,
        "upcoming_window_hours": _DAILY_BRIEF_UPCOMING_HOURS,
        "upcoming_events": upcoming_events,
        "active_inbox_items": active_inbox_items,
        "pending_timers": pending_timers,
        "source_health": source_health,
        "coverage_notes": coverage_notes,
        "truncated": {
            "upcoming_events": upcoming_truncated,
            "active_inbox_items": active_inbox_truncated,
            "pending_timers": pending_timers_truncated,
        },
    }
