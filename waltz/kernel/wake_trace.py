"""Run-trace assembly and wake-outcome recording helpers for WaltzKernel."""

from __future__ import annotations

from typing import Any

from waltz.kernel.formatting import extract_item_title, extract_linked_item_summary
from waltz.kernel.models import (
    InboxItem,
    SourceError,
    TimerRecord,
    TriageDecision,
    WakeResult,
    format_duration_minutes,
)
from waltz.kernel.store import WaltzStore

MAX_TRACE_ITEMS = 50


def summarize_trace_timer(timer: TimerRecord) -> dict[str, Any]:
    """Return a compact run-trace dict for a due timer."""
    entry: dict[str, Any] = {
        "id": timer.id,
        "title": timer.title,
        "due_at": timer.due_at,
    }
    linked = extract_linked_item_summary(timer)
    if linked is not None:
        entry["linked_item"] = linked
    return entry


def build_outbox_drain_trace(
    *,
    triage_mode: str,
    due_timers: list[TimerRecord],
    delivery_fields: dict[str, Any],
) -> dict[str, Any]:
    """Assemble the standard outbox_retry run trace envelope."""
    return {
        "sources_polled": [],
        "fetched_count": 0,
        "items": [],
        "due_timers": [summarize_trace_timer(timer) for timer in due_timers],
        "triage": {
            "ran": False,
            "mode": triage_mode,
            "skipped_reason": "outbox_retry",
            "notify": None,
            "urgency": None,
            "reason": None,
            "selected_item_ids": [],
        },
        "delivery": delivery_fields,
    }


def record_wake_outcome(
    store: WaltzStore,
    route_id: str,
    *,
    trigger: str,
    started_iso: str,
    finished_iso: str,
    decision: str,
    changed_events: int,
    due_timers: int,
    delivered: bool,
    source_errors: list[SourceError],
    trace: dict[str, Any],
    digest_hash: str | None = None,
    triage_decision: TriageDecision | None = None,
) -> WakeResult:
    """Persist a run record to SQLite and return the corresponding WakeResult."""
    store.record_run(
        route_id,
        trigger=trigger,
        started_at=started_iso,
        finished_at=finished_iso,
        changed_events=changed_events,
        due_timers=due_timers,
        decision=decision,
        source_errors=source_errors,
        trace=trace,
    )
    return WakeResult(
        route_id=route_id,
        trigger=trigger,
        decision=decision,
        changed_events=changed_events,
        due_timers=due_timers,
        delivered=delivered,
        digest_hash=digest_hash,
        source_errors=tuple(source_errors),
        triage_decision=triage_decision,
    )


def mark_triggered_reminders(
    store: WaltzStore,
    route_id: str,
    triggered_reminders: list[tuple[str, str, list[int]]],
) -> None:
    """Record fired remind_before offsets for each triggered inbox item."""
    for source, item_id, offsets in triggered_reminders:
        for offset in offsets:
            store.mark_item_reminded_offset(route_id, source, item_id, offset)


def build_initial_wake_trace(
    *,
    sources_polled: list[str],
    polled_items: list[InboxItem],
    due_timers: list[TimerRecord],
    seed: bool,
    item_statuses: dict[tuple[str, str], str],
    remind_due_meta: dict[tuple[str, str], dict[str, Any]],
    vanished_diagnostics: dict[str, dict[str, Any]],
    triage_mode: str,
    workspace_dir: str,
) -> dict[str, Any]:
    """Assemble the initial wake run trace dict before triage and delivery stages."""
    triage_trace: dict[str, Any] = {
        "ran": False,
        "mode": triage_mode,
        "skipped_reason": None,
        "notify": None,
        "urgency": None,
        "reason": None,
        "selected_item_ids": [],
    }
    if workspace_dir:
        triage_trace["workspace_dir"] = workspace_dir

    trace_items: list[dict[str, Any]] = []
    priority_items: list[tuple[InboxItem, str]] = []
    unchanged_items: list[tuple[InboxItem, str]] = []
    for item in polled_items:
        resolved_status = (
            "seeded" if seed else item_statuses.get((item.source, item.item_id), "unchanged")
        )
        if resolved_status == "unchanged":
            unchanged_items.append((item, resolved_status))
        else:
            priority_items.append((item, resolved_status))

    for item, resolved_status in (priority_items + unchanged_items)[:MAX_TRACE_ITEMS]:
        item_trace: dict[str, Any] = {
            "source": item.source,
            "item_id": item.item_id,
            "kind": item.kind,
            "title": extract_item_title(item),
            "status": resolved_status,
            "snapshot_hash": item.snapshot_hash,
            "timestamp": str(item.metadata.get("timestamp") or item.metadata.get("start") or ""),
            "unread": item.metadata.get("unread"),
        }
        raw_item_status = item.metadata.get("status")
        if isinstance(raw_item_status, str) and raw_item_status.strip():
            item_trace["item_status"] = raw_item_status.strip()
        due_extra = remind_due_meta.get((item.source, item.item_id))
        if due_extra:
            item_trace.update(due_extra)
        trace_items.append(item_trace)

    return {
        "sources_polled": sources_polled,
        "fetched_count": len(polled_items),
        "items": trace_items,
        "due_timers": [summarize_trace_timer(timer) for timer in due_timers],
        "triage": triage_trace,
        **({"vanished_refetch": vanished_diagnostics} if vanished_diagnostics else {}),
        "delivery": {
            "attempted": False,
            "delivered": False,
            "digest_hash": None,
            "payload_preview": None,
            "injected_auto_actions": [],
        },
    }


def build_triage_ran_trace(
    *,
    mode: str,
    model: str,
    provider: str,
    notify: bool | None,
    urgency: str | None,
    reason: str,
    selected_item_ids: list[str],
    ref_ctx_counts: dict[str, int],
    workspace_dir: str,
    remind_before_map: dict[str, list[int]] | None = None,
    matched_triage_rules: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Assemble the triage sub-trace dict after a FilterPort decision or error."""
    entry: dict[str, Any] = {
        "ran": True,
        "mode": mode,
        "model": model or None,
        "provider": provider or None,
        "skipped_reason": None,
        "notify": notify,
        "urgency": urgency,
        "reason": reason,
        "selected_item_ids": selected_item_ids,
        "reference_context_counts": ref_ctx_counts,
    }
    if matched_triage_rules is not None:
        entry["matched_triage_rules"] = matched_triage_rules
    if remind_before_map:
        entry["remind_before"] = {
            item_id: [format_duration_minutes(m) for m in offsets]
            for item_id, offsets in remind_before_map.items()
        }
    if workspace_dir:
        entry["workspace_dir"] = workspace_dir
    return entry
