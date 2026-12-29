"""Stage 2 source ingestion, vanished-item reconciliation, and due-reminder evaluation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from waltz.kernel.lifecycle import is_item_inactive
from waltz.kernel.models import (
    DEFAULT_MAX_REFETCH_PER_POLL,
    DEFAULT_TRIAGE_MODE,
    MAX_REFETCH_PER_POLL_CAP,
    InboxItem,
    RefetchResult,
    RouteConfig,
    SourceError,
    TimerRecord,
    compute_snapshot_hash,
    format_duration_minutes,
    parse_triggered_reminders,
)
from waltz.kernel.ports import SourceAdapter
from waltz.kernel.schedule import (
    extract_item_schedule,
    extract_remind_before_target,
    is_schedule_elapsed,
    resolve_route_timezone,
)
from waltz.kernel.store import WaltzStore, parse_utc_timestamp
from waltz.kernel.wake_trace import build_initial_wake_trace

REMIND_BEFORE_GRACE_MINUTES = -5.0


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


@dataclass
class IngestStageResult:
    """Outputs of Stage 2 ingestion passed downstream to triage and delivery."""

    polled_items: list[InboxItem]
    poll_outcomes: list[SourcePollOutcome]
    changed_items: list[InboxItem]
    due_timers: list[TimerRecord]
    source_errors: list[SourceError]
    triggered_reminders: list[tuple[str, str, list[int]]]
    trace: dict[str, Any]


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


def poll_sources_with_meta(
    adapters: Sequence[SourceAdapter],
) -> tuple[list[InboxItem], list[SourceError], list[SourcePollOutcome]]:
    """Poll each configured SourceAdapter with error isolation and collect poll metadata."""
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


def _load_seed_timestamps(
    store: WaltzStore,
    route_id: str,
) -> tuple[datetime | None, dict[str, datetime | None] | None]:
    seeded_at_dt: datetime | None = None
    seeded_at_by_source: dict[str, datetime | None] | None = None
    route_meta = store.get_route_meta(route_id)
    raw_seeded_at = route_meta.get("seeded_at") if route_meta else None
    if isinstance(raw_seeded_at, str) and raw_seeded_at.strip():
        try:
            seeded_at_dt = parse_utc_timestamp(raw_seeded_at.strip())
        except ValueError:
            seeded_at_dt = None
    existing_source_states = store.get_source_states(route_id)
    if existing_source_states:
        seeded_at_by_source = {}
        for src_name, state in existing_source_states.items():
            raw_src_seeded = state.get("seeded_at")
            if isinstance(raw_src_seeded, str) and raw_src_seeded.strip():
                try:
                    seeded_at_by_source[src_name] = parse_utc_timestamp(raw_src_seeded.strip())
                except ValueError:
                    seeded_at_by_source[src_name] = None
            else:
                seeded_at_by_source[src_name] = None
    return seeded_at_dt, seeded_at_by_source


def _resolve_vanished_items(
    store: WaltzStore,
    route_id: str,
    *,
    route_timezone: str | None = None,
    started_dt: datetime,
    started_iso: str,
    poll_outcomes: list[SourcePollOutcome],
    adapters_by_name: dict[str, SourceAdapter],
    direct_polled_ids_by_source: dict[str, set[str]],
    polled_items: list[InboxItem],
    source_errors: list[SourceError],
) -> dict[str, dict[str, Any]]:
    route_tz = resolve_route_timezone(route_timezone)
    vanished_diagnostics: dict[str, dict[str, Any]] = {}
    for outcome in poll_outcomes:
        if not outcome.ok or outcome.truncated or not outcome.track_vanished:
            continue
        direct_ids = direct_polled_ids_by_source.get(outcome.source, set())
        prev_active = store.list_latest_poll_items(route_id, outcome.source)
        candidates: list[InboxItem] = []
        for stored in prev_active:
            if stored.item_id in direct_ids:
                continue
            if outcome.lookahead_hours is not None:
                schedule = extract_item_schedule(stored.metadata)
                if schedule is not None and is_schedule_elapsed(
                    schedule,
                    route_tz=route_tz,
                    now_utc=started_dt,
                ):
                    continue
            candidates.append(stored)
        if not candidates:
            continue

        adapter = adapters_by_name.get(outcome.source)
        refetch_fn = getattr(adapter, "refetch_items", None) if adapter is not None else None
        if len(candidates) > outcome.max_refetch_per_poll or not callable(refetch_fn):
            capped = len(candidates) > outcome.max_refetch_per_poll
            for stored in candidates:
                polled_items.append(synthesize_vanished_item(stored, started_iso))
            vanished_diagnostics[outcome.source] = {
                "candidates": len(candidates),
                "cap": outcome.max_refetch_per_poll,
                "vanished_refetch_capped": capped,
                "refetched": 0,
                "deleted": 0,
                "vanished": len(candidates),
            }
            continue

        fallback_err: str | None = None
        refetch_result: Any = None
        try:
            refetch_result = refetch_fn([stored.item_id for stored in candidates])
            if not isinstance(refetch_result, RefetchResult):
                fallback_err = "vanished refetch failed: invalid RefetchResult"
        except Exception as exc:
            fallback_err = f"vanished refetch failed: {type(exc).__name__}: {exc}"

        if fallback_err is not None:
            src_err, synth, diag = build_vanished_refetch_fallback(
                outcome.source,
                candidates,
                cap=outcome.max_refetch_per_poll,
                started_iso=started_iso,
                err_msg=fallback_err,
            )
            source_errors.append(src_err)
            polled_items.extend(synth)
            vanished_diagnostics[outcome.source] = diag
            continue

        vanished_diagnostics[outcome.source] = apply_refetch_result(
            outcome.source,
            candidates,
            refetch_result,
            cap=outcome.max_refetch_per_poll,
            started_iso=started_iso,
            polled_items=polled_items,
            source_errors=source_errors,
        )
    return vanished_diagnostics


def _evaluate_due_reminders(
    store: WaltzStore,
    route_id: str,
    *,
    started_dt: datetime,
    polled_items: list[InboxItem],
    item_statuses: dict[tuple[str, str], str],
    changed_items: list[InboxItem],
) -> tuple[list[tuple[str, str, list[int]]], dict[tuple[str, str], dict[str, Any]]]:
    triggered_reminders: list[tuple[str, str, list[int]]] = []
    remind_due_meta: dict[tuple[str, str], dict[str, Any]] = {}
    pending_reminder_offsets: dict[tuple[str, str], set[int]] = {}
    for pending_rec in store.list_outbox(route_id, status="pending"):
        for rem_src, rem_item_id, rem_offsets in parse_triggered_reminders(
            pending_rec.payload_data.get("triggered_reminders")
        ):
            pending_reminder_offsets.setdefault((rem_src, rem_item_id), set()).update(rem_offsets)
    deduped_polled = {(item.source, item.item_id): item for item in polled_items}
    for (item_source, item_id), item in deduped_polled.items():
        if item_statuses.get((item_source, item_id)) != "unchanged":
            continue
        if is_item_inactive(item.metadata):
            continue
        remind_before, reminded_offsets = store.get_item_reminder_state(
            route_id, item_source, item_id
        )
        if not remind_before:
            continue
        event_dt = extract_remind_before_target(item.metadata)
        if event_dt is None:
            continue
        minutes_until = (event_dt - started_dt).total_seconds() / 60.0
        reminded_set = set(reminded_offsets) | pending_reminder_offsets.get(
            (item_source, item_id), set()
        )
        due_offsets = [
            offset
            for offset in remind_before
            if offset not in reminded_set
            and REMIND_BEFORE_GRACE_MINUTES <= minutes_until <= float(offset)
        ]
        if not due_offsets:
            continue
        triggered_m = min(due_offsets)
        offsets_to_mark = [offset for offset in due_offsets if offset >= triggered_m]
        triggered_label = format_duration_minutes(triggered_m)
        minutes_remaining = max(0, int(round(minutes_until)))
        enriched_meta = dict(item.metadata)
        enriched_meta["remind_before_triggered"] = triggered_label
        enriched_meta["minutes_until_start"] = minutes_remaining
        item_revision = store.get_item_revision(route_id, item_source, item_id)
        changed_items.append(
            InboxItem(
                source=item.source,
                item_id=item.item_id,
                kind=item.kind,
                snapshot_hash=item.snapshot_hash,
                metadata=enriched_meta,
                revision=item_revision,
            )
        )
        item_statuses[(item_source, item_id)] = "remind_due"
        remind_due_meta[(item_source, item_id)] = {
            "remind_before_triggered": triggered_label,
            "minutes_until_start": minutes_remaining,
        }
        triggered_reminders.append((item_source, item_id, offsets_to_mark))
    return triggered_reminders, remind_due_meta


def run_ingest_stage(
    store: WaltzStore,
    route: RouteConfig,
    adapters: Sequence[SourceAdapter],
    *,
    started_dt: datetime,
    started_iso: str,
    seed: bool,
    due_timers: list[TimerRecord],
) -> IngestStageResult:
    """Execute Stage 2: poll sources, reconcile vanished items, diff events, evaluate reminders."""
    route_id = route.route_id
    adapters_by_name = {
        getattr(adapter, "name", type(adapter).__name__): adapter for adapter in adapters
    }
    sources_polled = list(adapters_by_name)
    polled_items, source_errors, poll_outcomes = poll_sources_with_meta(adapters)
    direct_polled_ids_by_source: dict[str, set[str]] = {}
    for item in polled_items:
        direct_polled_ids_by_source.setdefault(item.source, set()).add(item.item_id)

    seeded_at_dt, seeded_at_by_source = (
        (None, None) if seed else _load_seed_timestamps(store, route_id)
    )
    for outcome in poll_outcomes:
        store.record_source_poll_result(
            route_id,
            outcome.source,
            ok=outcome.ok,
            now_iso=started_iso,
            error=outcome.error,
            mark_seeded=outcome.ok and (seed or seeded_at_dt is not None),
        )

    vanished_diagnostics = (
        {}
        if seed
        else _resolve_vanished_items(
            store,
            route_id,
            route_timezone=route.timezone,
            started_dt=started_dt,
            started_iso=started_iso,
            poll_outcomes=poll_outcomes,
            adapters_by_name=adapters_by_name,
            direct_polled_ids_by_source=direct_polled_ids_by_source,
            polled_items=polled_items,
            source_errors=source_errors,
        )
    )
    item_statuses: dict[tuple[str, str], str] = {}
    changed_items = store.upsert_and_diff_events(
        route_id,
        polled_items,
        started_iso,
        seeded_at=seeded_at_dt,
        seeded_at_by_source=seeded_at_by_source,
        statuses_out=item_statuses,
    )
    for outcome in poll_outcomes:
        if outcome.ok and not outcome.truncated:
            store.set_items_in_latest_poll(
                route_id,
                outcome.source,
                direct_polled_ids_by_source.get(outcome.source, set()),
            )

    triggered_reminders, remind_due_meta = (
        ([], {})
        if seed
        else _evaluate_due_reminders(
            store,
            route_id,
            started_dt=started_dt,
            polled_items=polled_items,
            item_statuses=item_statuses,
            changed_items=changed_items,
        )
    )
    trace = build_initial_wake_trace(
        sources_polled=sources_polled,
        polled_items=polled_items,
        due_timers=due_timers,
        seed=seed,
        item_statuses=item_statuses,
        remind_due_meta=remind_due_meta,
        vanished_diagnostics=vanished_diagnostics,
        triage_mode=str(
            route.settings.get("triage_mode", DEFAULT_TRIAGE_MODE) or DEFAULT_TRIAGE_MODE
        ),
        workspace_dir=str(route.settings.get("workspace_dir") or "").strip(),
    )
    return IngestStageResult(
        polled_items=polled_items,
        poll_outcomes=poll_outcomes,
        changed_items=changed_items,
        due_timers=due_timers,
        source_errors=source_errors,
        triggered_reminders=triggered_reminders,
        trace=trace,
    )
