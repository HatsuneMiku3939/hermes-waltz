"""Deterministic, read-only item-level 'Why' timeline assembler (`waltz_explain_item`)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from waltz.kernel.formatting import extract_item_title
from waltz.kernel.models import InboxItem, OutboxRecord, TimerRecord, format_duration_minutes
from waltz.kernel.payload import unpack_outbox_payload_data
from waltz.kernel.sandbox import wrap_untrusted_text
from waltz.kernel.store import WaltzStore

DEFAULT_MAX_RUNS_SCAN = 200
_TRIAGE_APPLICABLE_STATUSES: frozenset[str] = frozenset({"changed", "remind_due"})
_TRIAGE_SKIP_STATUSES: frozenset[str] = frozenset(
    {"changed", "remind_due", "seeded", "historical_absorbed"}
)
_DELIVERY_DECISIONS: frozenset[str] = frozenset(
    {"DELIVERED", "DELIVERY_FAILED", "OUTBOX_EXPIRED", "SILENT_DUPLICATE_DIGEST"}
)


def _extract_state_title(state: Mapping[str, Any]) -> str:
    metadata = state.get("metadata")
    meta_dict = metadata if isinstance(metadata, dict) else {}
    item = InboxItem(
        source=str(state.get("source", "")),
        item_id=str(state.get("item_id", "")),
        snapshot_hash=str(state.get("snapshot_hash", "")),
        kind=str(state.get("kind", "item")),
        metadata=meta_dict,
    )
    return extract_item_title(item)


def _format_candidate(state: Mapping[str, Any]) -> dict[str, Any]:
    raw_title = _extract_state_title(state)
    return {
        "source": str(state.get("source", "")),
        "item_id": str(state.get("item_id", "")),
        "kind": str(state.get("kind", "")),
        "title": wrap_untrusted_text(raw_title) if raw_title else "",
        "last_seen_at": str(state.get("last_seen_at", "")),
        "in_latest_poll": bool(state.get("in_latest_poll", False)),
    }


def _not_found_result(
    route_id: str,
    *,
    source: str = "",
    item_id: str = "",
    query: str = "",
    matches: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    candidates = [_format_candidate(row) for row in matches] if matches else []
    result: dict[str, Any] = {
        "found": False,
        "ambiguous": len(candidates) > 1,
        "route_id": route_id,
        "candidates": candidates,
        "runs_scanned": 0,
        "truncated": False,
    }
    if source:
        result["source"] = source
    if item_id:
        result["item_id"] = item_id
    if query:
        result["query"] = query
    return result


def _resolve_target_state(
    store: WaltzStore,
    route_id: str,
    *,
    item_id: str,
    source: str,
    query: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Resolve a single inbox_events state dict, or return an early not-found/ambiguous dict."""
    if item_id:
        if source:
            state = store.get_inbox_event_state(route_id, source, item_id)
            if state is None:
                return None, _not_found_result(route_id, source=source, item_id=item_id)
            return state, None

        matches = store.find_inbox_events_by_item_id(route_id, item_id)
        if not matches:
            return None, _not_found_result(route_id, item_id=item_id)
        if len(matches) > 1:
            return None, _not_found_result(route_id, item_id=item_id, matches=matches)
        return matches[0], None

    matches = store.list_recent_inbox_events(
        route_id,
        source=source or None,
        query=query,
        limit=5,
    )
    if not matches:
        return None, _not_found_result(route_id, query=query)
    if len(matches) > 1:
        return None, _not_found_result(route_id, query=query, matches=matches)
    full_state = store.get_inbox_event_state(
        route_id,
        str(matches[0]["source"]),
        str(matches[0]["item_id"]),
    )
    if full_state is None:
        return None, _not_found_result(route_id, query=query)
    return full_state, None


def _build_current_state_snapshot(state: Mapping[str, Any]) -> dict[str, Any]:
    metadata = state.get("metadata")
    meta_dict = metadata if isinstance(metadata, dict) else {}
    raw_title = _extract_state_title(state)
    raw_status = str(meta_dict.get("status", "") or "").strip()
    raw_remind = state.get("remind_before")
    raw_reminded = state.get("reminded_offsets")
    remind_before = (
        [format_duration_minutes(m) for m in raw_remind if isinstance(m, int)]
        if isinstance(raw_remind, list)
        else []
    )
    reminded_offsets = (
        [format_duration_minutes(m) for m in raw_reminded if isinstance(m, int)]
        if isinstance(raw_reminded, list)
        else []
    )
    return {
        "source": str(state["source"]),
        "item_id": str(state["item_id"]),
        "kind": str(state["kind"]),
        "title": wrap_untrusted_text(raw_title) if raw_title else "",
        "status": wrap_untrusted_text(raw_status) if raw_status else "",
        "first_seen_at": str(state["first_seen_at"]),
        "last_seen_at": str(state["last_seen_at"]),
        "snapshot_hash": str(state["snapshot_hash"]),
        "revision": int(state["revision"]),
        "processed_revision": int(state["processed_revision"]),
        "notified_revision": int(state["notified_revision"]),
        "reported_hash": state.get("reported_hash"),
        "triaged_silent_hash": state.get("triaged_silent_hash"),
        "in_latest_poll": bool(state["in_latest_poll"]),
        "remind_before": remind_before,
        "reminded_offsets": reminded_offsets,
    }


def _find_trace_item(
    trace: Mapping[str, Any],
    *,
    target_source_lower: str,
    target_item_id: str,
) -> dict[str, Any] | None:
    raw_items = trace.get("items")
    if not isinstance(raw_items, list):
        return None
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        src = str(entry.get("source", "") or "").strip().lower()
        iid = str(entry.get("item_id", "") or "").strip()
        if src == target_source_lower and iid == target_item_id:
            return entry
    return None


def _outbox_contains_item(
    record: OutboxRecord,
    *,
    target_source_lower: str,
    target_item_id: str,
) -> bool:
    payload_data = record.payload_data if isinstance(record.payload_data, dict) else {}
    is_brief = bool(payload_data.get("is_brief"))
    changed_items, due_timers, _, triage_decision, _ = unpack_outbox_payload_data(payload_data)
    selected_ids: set[str] | None = None
    if not is_brief and triage_decision is not None and triage_decision.selected_item_ids:
        selected_ids = set(triage_decision.selected_item_ids)
    for item in changed_items:
        if (
            item.source.strip().lower() == target_source_lower
            and item.item_id == target_item_id
            and (selected_ids is None or item.item_id in selected_ids)
        ):
            return True
    for timer in due_timers:
        if (
            isinstance(timer.item_source, str)
            and timer.item_source.strip().lower() == target_source_lower
            and timer.item_id == target_item_id
        ):
            return True
    return False


def _resolve_outbox_for_delivery(
    store: WaltzStore,
    route_id: str,
    delivery: Mapping[str, Any],
    *,
    outbox_by_id: dict[int, OutboxRecord | None],
    outbox_by_digest: dict[str, OutboxRecord | None],
) -> OutboxRecord | None:
    raw_outbox_id = delivery.get("outbox_id")
    if isinstance(raw_outbox_id, int) and not isinstance(raw_outbox_id, bool):
        if raw_outbox_id not in outbox_by_id:
            fetched = store.get_outbox_by_id(raw_outbox_id)
            outbox_by_id[raw_outbox_id] = (
                fetched if fetched is not None and fetched.route_id == route_id else None
            )
        if outbox_by_id[raw_outbox_id] is not None:
            return outbox_by_id[raw_outbox_id]

    raw_digest = delivery.get("digest_hash")
    if isinstance(raw_digest, str) and raw_digest.strip():
        digest = raw_digest.strip()
        if digest not in outbox_by_digest:
            outbox_by_digest[digest] = store.get_outbox_by_digest_hash(route_id, digest)
        return outbox_by_digest[digest]
    return None


def _build_triage_event(
    *,
    run_id: int,
    started_at: str,
    trigger: str,
    trace_item_status: str,
    target_item_id: str,
    triage: Mapping[str, Any],
) -> dict[str, Any] | None:
    raw_selected = triage.get("selected_item_ids")
    selected_ids = (
        [str(i) for i in raw_selected if isinstance(i, str)]
        if isinstance(raw_selected, list)
        else []
    )
    raw_remind_map = triage.get("remind_before")
    item_remind_before: list[str] = []
    if isinstance(raw_remind_map, dict):
        raw_offsets = raw_remind_map.get(target_item_id)
        if isinstance(raw_offsets, list):
            item_remind_before = [str(o) for o in raw_offsets if isinstance(o, str)]

    if triage.get("ran") is True:
        if (
            trace_item_status not in _TRIAGE_APPLICABLE_STATUSES
            and target_item_id not in selected_ids
            and not item_remind_before
        ):
            return None
        raw_matched = triage.get("matched_triage_rules")
        matched_rules: list[dict[str, str]] | None = None
        if isinstance(raw_matched, list):
            matched_rules = [
                {
                    "id": str(rule.get("id", "") or "").strip(),
                    "title": str(rule.get("title", "") or "").strip(),
                }
                for rule in raw_matched
                if isinstance(rule, dict)
            ]
        return {
            "type": "triage",
            "run_id": run_id,
            "timestamp": started_at,
            "trigger": trigger,
            "ran": True,
            "mode": triage.get("mode"),
            "skipped_reason": None,
            "matched_triage_rules": matched_rules,
            "notify": triage.get("notify"),
            "urgency": triage.get("urgency"),
            "reason": triage.get("reason"),
            "selected": target_item_id in selected_ids,
            "remind_before": item_remind_before,
        }

    skipped_reason = triage.get("skipped_reason")
    if skipped_reason and trace_item_status in _TRIAGE_SKIP_STATUSES:
        return {
            "type": "triage",
            "run_id": run_id,
            "timestamp": started_at,
            "trigger": trigger,
            "ran": False,
            "mode": triage.get("mode"),
            "skipped_reason": skipped_reason,
            "matched_triage_rules": None,
            "notify": None,
            "urgency": None,
            "reason": None,
            "selected": False,
            "remind_before": [],
        }
    return None


def _build_delivery_event(
    *,
    run_id: int,
    timestamp: str,
    trigger: str,
    decision: str,
    delivery: Mapping[str, Any],
    outbox_row: OutboxRecord | None,
) -> dict[str, Any]:
    raw_actions = delivery.get("injected_auto_actions")
    injected_actions = raw_actions if isinstance(raw_actions, list) else []
    outbox_id = outbox_row.id if outbox_row is not None else delivery.get("outbox_id")
    digest_hash = delivery.get("digest_hash") or (
        outbox_row.digest_hash if outbox_row is not None else None
    )
    outbox_status = delivery.get("outbox_status") or (
        outbox_row.status if outbox_row is not None else None
    )
    attempts = (
        delivery.get("attempts")
        if delivery.get("attempts") is not None
        else (outbox_row.attempts if outbox_row is not None else None)
    )
    last_error = delivery.get("last_error") or (
        outbox_row.last_error if outbox_row is not None and outbox_row.last_error else None
    )
    return {
        "type": "delivery",
        "run_id": run_id,
        "timestamp": timestamp,
        "trigger": trigger,
        "is_retry": trigger == "outbox_retry",
        "decision": decision,
        "attempted": bool(delivery.get("attempted")),
        "delivered": bool(delivery.get("delivered")),
        "outbox_id": outbox_id,
        "digest_hash": digest_hash,
        "outbox_status": outbox_status,
        "attempts": attempts,
        "last_error": last_error,
        "injected_auto_actions": injected_actions,
    }


def _delivery_matches_item(
    *,
    trace_item: Mapping[str, Any] | None,
    trace_item_status: str,
    triage: Mapping[str, Any],
    delivery: Mapping[str, Any],
    decision: str,
    outbox_row: OutboxRecord | None,
    known_outbox_ids: set[int],
    known_digest_hashes: set[str],
    target_source_lower: str,
    target_item_id: str,
) -> bool:
    delivery_outbox_id = delivery.get("outbox_id")
    delivery_digest = delivery.get("digest_hash")
    if (
        (isinstance(delivery_outbox_id, int) and delivery_outbox_id in known_outbox_ids)
        or (isinstance(delivery_digest, str) and delivery_digest in known_digest_hashes)
        or (
            outbox_row is not None
            and _outbox_contains_item(
                outbox_row,
                target_source_lower=target_source_lower,
                target_item_id=target_item_id,
            )
        )
    ):
        return True
    raw_selected = triage.get("selected_item_ids")
    selected_ids = (
        [str(i) for i in raw_selected if isinstance(i, str)]
        if isinstance(raw_selected, list)
        else []
    )
    return (
        trace_item is not None
        and (outbox_row is None or not outbox_row.payload_data)
        and (bool(delivery.get("attempted")) or decision in _DELIVERY_DECISIONS)
        and trace_item_status in _TRIAGE_APPLICABLE_STATUSES
        and (not selected_ids or target_item_id in selected_ids)
    )


def _build_ingest_and_reminder_events(
    trace_item: Mapping[str, Any],
    *,
    run_id: int,
    started_at: str,
    trigger: str,
    prior_snapshot_hash: str | None,
) -> tuple[list[dict[str, Any]], str, str | None]:
    trace_item_status = str(trace_item.get("status", "") or "")
    snap_hash = str(trace_item.get("snapshot_hash", "") or "")
    snapshot_changed = (
        trace_item_status in ("seeded", "changed")
        if prior_snapshot_hash is None
        else bool(snap_hash and snap_hash != prior_snapshot_hash)
    )
    updated_prior_hash = snap_hash or prior_snapshot_hash

    ingest_event: dict[str, Any] = {
        "type": "ingest",
        "run_id": run_id,
        "timestamp": started_at,
        "trigger": trigger,
        "status": trace_item_status,
        "snapshot_hash": snap_hash,
        "snapshot_changed": snapshot_changed,
    }
    raw_item_status = trace_item.get("item_status")
    if isinstance(raw_item_status, str) and raw_item_status.strip():
        ingest_event["item_status"] = wrap_untrusted_text(raw_item_status.strip())
    events: list[dict[str, Any]] = [ingest_event]

    if trace_item_status == "remind_due" or trace_item.get("remind_before_triggered"):
        events.append(
            {
                "type": "reminder",
                "run_id": run_id,
                "timestamp": started_at,
                "trigger": trigger,
                "remind_before_triggered": trace_item.get("remind_before_triggered"),
                "minutes_until_start": trace_item.get("minutes_until_start"),
            }
        )
    return events, trace_item_status, updated_prior_hash


def _record_known_outbox(
    outbox_row: OutboxRecord | None,
    delivery: Mapping[str, Any],
    *,
    known_outbox_ids: set[int],
    known_digest_hashes: set[str],
) -> None:
    if outbox_row is not None:
        known_outbox_ids.add(outbox_row.id)
        if outbox_row.digest_hash:
            known_digest_hashes.add(outbox_row.digest_hash)
    delivery_outbox_id = delivery.get("outbox_id")
    if isinstance(delivery_outbox_id, int) and not isinstance(delivery_outbox_id, bool):
        known_outbox_ids.add(delivery_outbox_id)
    delivery_digest = delivery.get("digest_hash")
    if isinstance(delivery_digest, str) and delivery_digest.strip():
        known_digest_hashes.add(delivery_digest.strip())


def _collect_single_run_events(
    detail: Mapping[str, Any],
    *,
    store: WaltzStore,
    route_id: str,
    target_source_lower: str,
    target_item_id: str,
    prior_snapshot_hash: str | None,
    known_outbox_ids: set[int],
    known_digest_hashes: set[str],
    outbox_by_id: dict[int, OutboxRecord | None],
    outbox_by_digest: dict[str, OutboxRecord | None],
) -> tuple[list[dict[str, Any]], str | None]:
    trace = detail["trace"]
    run_id = int(detail["id"])
    started_at = str(detail.get("started_at", "") or "")
    finished_at = str(detail.get("finished_at", "") or "")
    trigger = str(detail.get("trigger", "") or "")
    decision = str(detail.get("decision", "") or "")

    trace_item = _find_trace_item(
        trace,
        target_source_lower=target_source_lower,
        target_item_id=target_item_id,
    )
    triage = trace.get("triage") if isinstance(trace.get("triage"), dict) else {}
    delivery = trace.get("delivery") if isinstance(trace.get("delivery"), dict) else {}
    outbox_row = _resolve_outbox_for_delivery(
        store,
        route_id,
        delivery,
        outbox_by_id=outbox_by_id,
        outbox_by_digest=outbox_by_digest,
    )

    events: list[dict[str, Any]] = []
    trace_item_status = ""
    updated_prior_hash = prior_snapshot_hash
    if trace_item is not None:
        ingest_events, trace_item_status, updated_prior_hash = _build_ingest_and_reminder_events(
            trace_item,
            run_id=run_id,
            started_at=started_at,
            trigger=trigger,
            prior_snapshot_hash=prior_snapshot_hash,
        )
        events.extend(ingest_events)

    triage_event = _build_triage_event(
        run_id=run_id,
        started_at=started_at,
        trigger=trigger,
        trace_item_status=trace_item_status,
        target_item_id=target_item_id,
        triage=triage,
    )
    if triage_event is not None:
        events.append(triage_event)

    if _delivery_matches_item(
        trace_item=trace_item,
        trace_item_status=trace_item_status,
        triage=triage,
        delivery=delivery,
        decision=decision,
        outbox_row=outbox_row,
        known_outbox_ids=known_outbox_ids,
        known_digest_hashes=known_digest_hashes,
        target_source_lower=target_source_lower,
        target_item_id=target_item_id,
    ):
        _record_known_outbox(
            outbox_row,
            delivery,
            known_outbox_ids=known_outbox_ids,
            known_digest_hashes=known_digest_hashes,
        )
        events.append(
            _build_delivery_event(
                run_id=run_id,
                timestamp=finished_at or started_at,
                trigger=trigger,
                decision=decision,
                delivery=delivery,
                outbox_row=outbox_row,
            )
        )
    return events, updated_prior_hash


def _collect_run_events(
    store: WaltzStore,
    route_id: str,
    run_summaries_oldest_first: list[dict[str, Any]],
    *,
    target_source_lower: str,
    target_item_id: str,
) -> list[dict[str, Any]]:
    timeline: list[dict[str, Any]] = []
    prior_snapshot_hash: str | None = None
    known_outbox_ids: set[int] = set()
    known_digest_hashes: set[str] = set()
    outbox_by_id: dict[int, OutboxRecord | None] = {}
    outbox_by_digest: dict[str, OutboxRecord | None] = {}

    for run_summary in run_summaries_oldest_first:
        run_id = int(run_summary["id"])
        detail = store.get_run_detail(route_id, run_id)
        if detail is None or not isinstance(detail.get("trace"), dict):
            continue
        run_events, prior_snapshot_hash = _collect_single_run_events(
            detail,
            store=store,
            route_id=route_id,
            target_source_lower=target_source_lower,
            target_item_id=target_item_id,
            prior_snapshot_hash=prior_snapshot_hash,
            known_outbox_ids=known_outbox_ids,
            known_digest_hashes=known_digest_hashes,
            outbox_by_id=outbox_by_id,
            outbox_by_digest=outbox_by_digest,
        )
        timeline.extend(run_events)

    return timeline


def _format_timer_entry(timer: TimerRecord) -> dict[str, Any]:
    return {
        "id": timer.id,
        "title": wrap_untrusted_text(timer.title) if timer.title else "",
        "due_at": timer.due_at,
        "status": timer.status,
        "created_at": timer.created_at,
        "completed_at": timer.completed_at,
    }


def _is_collapsible_unchanged_ingest(event: Mapping[str, Any]) -> bool:
    return (
        event.get("type") == "ingest"
        and event.get("status") == "unchanged"
        and event.get("snapshot_changed") is False
    )


def _collapse_unchanged_ingest_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge consecutive identical `unchanged` ingest events (>= 2) into summary entries."""
    collapsed_timeline: list[dict[str, Any]] = []
    run: list[dict[str, Any]] = []
    run_key: tuple[Any, Any] | None = None

    def _flush_run() -> None:
        if not run:
            return
        if len(run) == 1:
            collapsed_timeline.append(run[0])
            run.clear()
            return
        first_ev = run[0]
        last_ev = run[-1]
        entry: dict[str, Any] = {
            "type": "ingest",
            "status": "unchanged",
            "snapshot_changed": False,
            "snapshot_hash": last_ev.get("snapshot_hash", ""),
            "collapsed": True,
            "count": len(run),
            "first_run_id": first_ev.get("run_id"),
            "last_run_id": last_ev.get("run_id"),
            "run_id": last_ev.get("run_id"),
            "first_timestamp": first_ev.get("timestamp", ""),
            "last_timestamp": last_ev.get("timestamp", ""),
            "timestamp": last_ev.get("timestamp", ""),
            "trigger": last_ev.get("trigger", ""),
        }
        if "item_status" in last_ev:
            entry["item_status"] = last_ev["item_status"]
        collapsed_timeline.append(entry)
        run.clear()

    for event in events:
        if _is_collapsible_unchanged_ingest(event):
            key = (event.get("snapshot_hash"), event.get("item_status"))
            if run and key != run_key:
                _flush_run()
            run.append(event)
            run_key = key
        else:
            _flush_run()
            run_key = None
            collapsed_timeline.append(event)

    _flush_run()
    return collapsed_timeline


def explain_item(
    store: WaltzStore,
    route_id: str,
    *,
    item_id: str | None = None,
    source: str | None = None,
    query: str | None = None,
    max_runs_scan: int = DEFAULT_MAX_RUNS_SCAN,
    collapse_unchanged: bool = True,
) -> dict[str, Any]:
    """Assemble a deterministic, read-only chronological 'Why' timeline for a tracked item."""
    clean_item_id = item_id.strip() if isinstance(item_id, str) else ""
    clean_source = source.strip() if isinstance(source, str) else ""
    clean_query = query.strip() if isinstance(query, str) else ""

    if not clean_item_id and not clean_query:
        raise ValueError("Provide at least one of 'item_id' or 'query'.")

    effective_max_runs = max(1, int(max_runs_scan))
    state, early_result = _resolve_target_state(
        store,
        route_id,
        item_id=clean_item_id,
        source=clean_source,
        query=clean_query,
    )
    if early_result is not None or state is None:
        return early_result or {
            "found": False,
            "ambiguous": False,
            "route_id": route_id,
            "candidates": [],
            "runs_scanned": 0,
            "truncated": False,
        }

    target_source = str(state["source"])
    target_item_id = str(state["item_id"])
    current_state = _build_current_state_snapshot(state)

    run_summaries, total_runs = store.list_runs(route_id, limit=effective_max_runs, offset=0)
    runs_scanned = len(run_summaries)
    truncated = total_runs > runs_scanned

    run_events = _collect_run_events(
        store,
        route_id,
        list(reversed(run_summaries)),
        target_source_lower=target_source.lower(),
        target_item_id=target_item_id,
    )

    timers = store.list_timers_for_item(route_id, target_source, target_item_id)
    linked_timers = [_format_timer_entry(timer) for timer in timers]
    timer_events = [
        {
            "type": "timer",
            "timestamp": timer.created_at,
            "timer_id": timer.id,
            "title": wrap_untrusted_text(timer.title) if timer.title else "",
            "due_at": timer.due_at,
            "status": timer.status,
            "completed_at": timer.completed_at,
        }
        for timer in timers
    ]

    combined: list[tuple[str, int, dict[str, Any]]] = [
        (str(event.get("timestamp", "")), idx, event)
        for idx, event in enumerate([*run_events, *timer_events])
    ]
    combined.sort(key=lambda entry: (entry[0], entry[1]))
    timeline = [entry[2] for entry in combined]
    if collapse_unchanged:
        timeline = _collapse_unchanged_ingest_events(timeline)

    return {
        "found": True,
        "ambiguous": False,
        "route_id": route_id,
        "item": current_state,
        "timeline": timeline,
        "linked_timers": linked_timers,
        "runs_scanned": runs_scanned,
        "truncated": truncated,
    }
