"""Pure run-trace assembly helpers for WaltzKernel wake stages."""

from __future__ import annotations

from typing import Any

from waltz.kernel.formatting import extract_item_title
from waltz.kernel.models import InboxItem, TimerRecord, format_duration_minutes
from waltz.kernel.payload import summarize_trace_timer

MAX_TRACE_ITEMS = 50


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
    for item in polled_items[:MAX_TRACE_ITEMS]:
        item_trace: dict[str, Any] = {
            "source": item.source,
            "item_id": item.item_id,
            "kind": item.kind,
            "title": extract_item_title(item),
            "status": (
                "seeded" if seed else item_statuses.get((item.source, item.item_id), "unchanged")
            ),
            "snapshot_hash": item.snapshot_hash,
            "timestamp": str(item.metadata.get("timestamp") or item.metadata.get("start") or ""),
            "unread": item.metadata.get("unread"),
        }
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
    if remind_before_map:
        entry["remind_before"] = {
            item_id: [format_duration_minutes(m) for m in offsets]
            for item_id, offsets in remind_before_map.items()
        }
    if workspace_dir:
        entry["workspace_dir"] = workspace_dir
    return entry
