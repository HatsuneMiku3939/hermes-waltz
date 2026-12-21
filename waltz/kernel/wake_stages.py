"""Stage helpers for WaltzKernel._run_wake (ingest, vanished refetch, reminders, triage)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from waltz.kernel.formatting import _extract_item_title
from waltz.kernel.ingestion import (
    _REMIND_BEFORE_GRACE_MINUTES,
    _SourcePollOutcome,
    _synthesize_deleted_item,
    _synthesize_vanished_item,
)
from waltz.kernel.lifecycle import is_item_inactive
from waltz.kernel.models import (
    DEFAULT_TRIAGE_MODE,
    DEFAULT_TRIAGE_TIMEOUT_SEC,
    InboxItem,
    RefetchResult,
    RouteConfig,
    SourceError,
    TimerRecord,
    TriageDecision,
    WakeResult,
    format_duration_minutes,
    normalize_remind_before_map,
)
from waltz.kernel.payload import _deserialize_triggered_reminders, _summarize_trace_timer
from waltz.kernel.ports import FilterPort, SourceAdapter
from waltz.kernel.schedule import (
    extract_item_schedule,
    extract_remind_before_target,
    is_schedule_elapsed,
    resolve_route_timezone,
)
from waltz.kernel.scheduler import _parse_hhmm
from waltz.kernel.store import WaltzStore, format_utc_timestamp, parse_utc_timestamp
from waltz.kernel.triage import _call_filter_triage

_MAX_TRACE_ITEMS = 50


@dataclass
class _IngestStageResult:
    polled_items: list[InboxItem]
    poll_outcomes: list[_SourcePollOutcome]
    changed_items: list[InboxItem]
    due_timers: list[TimerRecord]
    source_errors: list[SourceError]
    triggered_reminders: list[tuple[str, str, list[int]]]
    trace: dict[str, Any]


def _build_vanished_refetch_fallback(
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
        _synthesize_vanished_item(stored, started_iso, refetch_error=err_msg)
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


def _build_initial_wake_trace(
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
    for item in polled_items[:_MAX_TRACE_ITEMS]:
        item_trace: dict[str, Any] = {
            "source": item.source,
            "item_id": item.item_id,
            "kind": item.kind,
            "title": _extract_item_title(item),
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
        "due_timers": [_summarize_trace_timer(timer) for timer in due_timers],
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


def _apply_refetch_result(
    source: str,
    candidates: list[InboxItem],
    refetch_result: RefetchResult,
    *,
    cap: int,
    started_iso: str,
    polled_items: list[InboxItem],
    source_errors: list[SourceError],
) -> dict[str, Any]:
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
            polled_items.append(_synthesize_deleted_item(deleted_item, started_iso))
            accounted_ids.add(del_id)
            deleted_count += 1

    missing_ids = [stored.item_id for stored in candidates if stored.item_id not in accounted_ids]
    vanished_count = 0
    refetch_err = (refetch_result.error or "").strip() or None
    for item_id in missing_ids:
        stored = candidates_by_id[item_id]
        polled_items.append(
            _synthesize_vanished_item(stored, started_iso, refetch_error=refetch_err)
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


def _build_triage_ran_trace(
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


class _WakeStageMixin:
    _store: WaltzStore
    _sources_by_route: dict[str, list[SourceAdapter]]
    _filter_port: FilterPort | None

    if TYPE_CHECKING:

        def _now_utc(self) -> datetime: ...
        def _poll_sources_with_meta(
            self,
            route_id: str,
        ) -> tuple[list[InboxItem], list[SourceError], list[_SourcePollOutcome]]: ...
        @staticmethod
        def _build_triage_context(
            route: RouteConfig,
            trigger: str,
            changed_items: list[InboxItem],
            reference_context: dict[str, Any] | None = None,
        ) -> str: ...
        def _mark_triggered_reminders(
            self,
            route_id: str,
            triggered_reminders: list[tuple[str, str, list[int]]],
        ) -> None: ...

    def _record_wake_outcome(
        self,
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
        self._store.record_run(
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

    def _load_seed_timestamps(
        self,
        route_id: str,
    ) -> tuple[datetime | None, dict[str, datetime | None] | None]:
        seeded_at_dt: datetime | None = None
        seeded_at_by_source: dict[str, datetime | None] | None = None
        route_meta = self._store.get_route_meta(route_id)
        raw_seeded_at = route_meta.get("seeded_at") if route_meta else None
        if isinstance(raw_seeded_at, str) and raw_seeded_at.strip():
            try:
                seeded_at_dt = parse_utc_timestamp(raw_seeded_at.strip())
            except ValueError:
                seeded_at_dt = None
        existing_source_states = self._store.get_source_states(route_id)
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
        self,
        route_id: str,
        *,
        route_timezone: str | None = None,
        started_dt: datetime,
        started_iso: str,
        poll_outcomes: list[_SourcePollOutcome],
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
            prev_active = self._store.list_latest_poll_items(route_id, outcome.source)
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
                    polled_items.append(_synthesize_vanished_item(stored, started_iso))
                vanished_diagnostics[outcome.source] = {
                    "candidates": len(candidates),
                    "cap": outcome.max_refetch_per_poll,
                    "vanished_refetch_capped": capped,
                    "refetched": 0,
                    "deleted": 0,
                    "vanished": len(candidates),
                }
                continue

            try:
                refetch_result = refetch_fn([stored.item_id for stored in candidates])
            except Exception as exc:
                src_err, synth, diag = _build_vanished_refetch_fallback(
                    outcome.source,
                    candidates,
                    cap=outcome.max_refetch_per_poll,
                    started_iso=started_iso,
                    err_msg=f"vanished refetch failed: {type(exc).__name__}: {exc}",
                )
                source_errors.append(src_err)
                polled_items.extend(synth)
                vanished_diagnostics[outcome.source] = diag
                continue

            if not isinstance(refetch_result, RefetchResult):
                src_err, synth, diag = _build_vanished_refetch_fallback(
                    outcome.source,
                    candidates,
                    cap=outcome.max_refetch_per_poll,
                    started_iso=started_iso,
                    err_msg="vanished refetch failed: invalid RefetchResult",
                )
                source_errors.append(src_err)
                polled_items.extend(synth)
                vanished_diagnostics[outcome.source] = diag
                continue

            vanished_diagnostics[outcome.source] = _apply_refetch_result(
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
        self,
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
        for pending_rec in self._store.list_outbox(route_id, status="pending"):
            for rem_src, rem_item_id, rem_offsets in _deserialize_triggered_reminders(
                pending_rec.payload_data.get("triggered_reminders")
            ):
                pending_reminder_offsets.setdefault((rem_src, rem_item_id), set()).update(
                    rem_offsets
                )
        deduped_polled = {(item.source, item.item_id): item for item in polled_items}
        for (item_source, item_id), item in deduped_polled.items():
            if item_statuses.get((item_source, item_id)) != "unchanged":
                continue
            if is_item_inactive(item.metadata):
                continue
            remind_before, reminded_offsets = self._store.get_item_reminder_state(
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
                and _REMIND_BEFORE_GRACE_MINUTES <= minutes_until <= float(offset)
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
            item_revision = self._store.get_item_revision(route_id, item_source, item_id)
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

    def _run_ingest_stage(
        self,
        route: RouteConfig,
        *,
        started_dt: datetime,
        started_iso: str,
        seed: bool,
    ) -> _IngestStageResult:
        route_id = route.route_id
        adapters = self._sources_by_route.get(route_id, [])
        adapters_by_name = {
            getattr(adapter, "name", type(adapter).__name__): adapter for adapter in adapters
        }
        sources_polled = list(adapters_by_name)
        polled_items, source_errors, poll_outcomes = self._poll_sources_with_meta(route_id)
        direct_polled_ids_by_source: dict[str, set[str]] = {}
        for item in polled_items:
            direct_polled_ids_by_source.setdefault(item.source, set()).add(item.item_id)

        seeded_at_dt, seeded_at_by_source = (
            (None, None) if seed else self._load_seed_timestamps(route_id)
        )
        for outcome in poll_outcomes:
            self._store.record_source_poll_result(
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
            else self._resolve_vanished_items(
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
        changed_items = self._store.upsert_and_diff_events(
            route_id,
            polled_items,
            started_iso,
            seeded_at=seeded_at_dt,
            seeded_at_by_source=seeded_at_by_source,
            statuses_out=item_statuses,
        )
        for outcome in poll_outcomes:
            if outcome.ok and not outcome.truncated:
                self._store.set_items_in_latest_poll(
                    route_id,
                    outcome.source,
                    direct_polled_ids_by_source.get(outcome.source, set()),
                )

        triggered_reminders, remind_due_meta = (
            ([], {})
            if seed
            else self._evaluate_due_reminders(
                route_id,
                started_dt=started_dt,
                polled_items=polled_items,
                item_statuses=item_statuses,
                changed_items=changed_items,
            )
        )
        due_timers = [] if seed else self._store.get_due_timers(route_id, started_dt)
        trace = _build_initial_wake_trace(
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
        return _IngestStageResult(
            polled_items=polled_items,
            poll_outcomes=poll_outcomes,
            changed_items=changed_items,
            due_timers=due_timers,
            source_errors=source_errors,
            triggered_reminders=triggered_reminders,
            trace=trace,
        )

    def _finalize_silent_wake(
        self,
        route_id: str,
        *,
        trigger: str,
        started_iso: str,
        drained_outbox: list[WakeResult],
        source_errors: list[SourceError],
        trace: dict[str, Any],
    ) -> WakeResult:
        if drained_outbox:
            return drained_outbox[-1]
        trace["triage"]["skipped_reason"] = "no_changes"
        return self._record_wake_outcome(
            route_id,
            trigger=trigger,
            started_iso=started_iso,
            finished_iso=format_utc_timestamp(self._now_utc()),
            decision="SILENT",
            changed_events=0,
            due_timers=0,
            delivered=False,
            source_errors=source_errors,
            trace=trace,
        )

    def _finalize_seed_wake(
        self,
        route: RouteConfig,
        ingest: _IngestStageResult,
        *,
        trigger: str,
        started_dt: datetime,
        started_iso: str,
    ) -> WakeResult:
        route_id = route.route_id
        finished_iso = format_utc_timestamp(self._now_utc())
        self._store.mark_events_reported(route_id, ingest.polled_items)
        self._store.mark_seeded(route_id, finished_iso)
        if route.daily_brief_time:
            try:
                target_hour, target_minute = _parse_hhmm(route.daily_brief_time)
            except ValueError:
                target_hour, target_minute = -1, -1
            if target_hour >= 0:
                local_now = started_dt.astimezone(ZoneInfo(route.timezone or "UTC"))
                if (local_now.hour, local_now.minute) >= (target_hour, target_minute):
                    self._store.update_last_daily_brief_date(
                        route_id,
                        local_now.date().isoformat(),
                        finished_iso,
                    )
        ingest.trace["triage"]["skipped_reason"] = "seed"
        return self._record_wake_outcome(
            route_id,
            trigger=trigger,
            started_iso=started_iso,
            finished_iso=finished_iso,
            decision="SEEDED",
            changed_events=len(ingest.changed_items),
            due_timers=0,
            delivered=False,
            source_errors=ingest.source_errors,
            trace=ingest.trace,
        )

    def _persist_triage_remind_before(
        self,
        route_id: str,
        polled_items: list[InboxItem],
        remind_before_map: dict[str, list[int]],
    ) -> dict[str, list[int]]:
        items_by_id: dict[str, list[InboxItem]] = {}
        for polled in polled_items:
            items_by_id.setdefault(polled.item_id, []).append(polled)
        persisted: dict[str, list[int]] = {}
        for target_item_id, offsets in remind_before_map.items():
            seen_sources: set[str] = set()
            for matched in items_by_id.get(target_item_id, ()):
                if matched.source in seen_sources:
                    continue
                if is_item_inactive(matched.metadata):
                    continue
                if extract_remind_before_target(matched.metadata) is None:
                    continue
                seen_sources.add(matched.source)
                self._store.set_item_remind_before(
                    route_id, matched.source, matched.item_id, offsets
                )
                persisted[target_item_id] = offsets
        return persisted

    def _run_triage_stage(
        self,
        route: RouteConfig,
        ingest: _IngestStageResult,
        *,
        trigger: str,
        started_dt: datetime,
        started_iso: str,
        effective_force_brief: bool,
    ) -> tuple[TriageDecision | None, WakeResult | None]:
        route_id = route.route_id
        changed_items, due_timers, source_errors, trace = (
            ingest.changed_items,
            ingest.due_timers,
            ingest.source_errors,
            ingest.trace,
        )
        triage_enabled = bool(route.settings.get("triage_enabled", True))
        bypass_filter = effective_force_brief or bool(due_timers) or not triage_enabled
        if bypass_filter or self._filter_port is None:
            trace["triage"]["skipped_reason"] = (
                "bypass_trigger"
                if (effective_force_brief or bool(due_timers))
                else ("triage_disabled" if not triage_enabled else "no_filter")
            )
            return None, None

        settings = route.settings
        triage_mode = str(settings.get("triage_mode", DEFAULT_TRIAGE_MODE) or DEFAULT_TRIAGE_MODE)
        triage_timeout_sec = int(settings.get("triage_timeout_sec", DEFAULT_TRIAGE_TIMEOUT_SEC))
        triage_model = str(settings.get("triage_model") or "").strip()
        triage_provider = str(settings.get("triage_provider") or "").strip()
        workspace_dir = str(settings.get("workspace_dir") or "").strip()

        ref_ctx = self._store.build_reference_context(
            route_id,
            changed_items=changed_items,
            now_utc=started_dt,
            route_timezone=route.timezone,
        )
        ref_ctx_counts = {
            k: len(ref_ctx.get(src_k, []))
            for k, src_k in (
                ("upcoming", "upcoming_items"),
                ("related", "related_items"),
                ("pending_timers", "pending_timers"),
            )
        }
        context_summary = self._build_triage_context(
            route, trigger, changed_items, reference_context=ref_ctx
        )
        try:
            triage_decision = _call_filter_triage(
                self._filter_port,
                route_id,
                changed_items,
                context_summary,
                triage_mode=triage_mode,
                workspace_dir=workspace_dir,
                triage_timeout_sec=triage_timeout_sec,
                model=triage_model,
                provider=triage_provider,
            )
        except Exception as exc:
            exc_detail = " ".join(str(exc).split()).strip()[:300]
            reason = f"{type(exc).__name__}: {exc_detail}" if exc_detail else type(exc).__name__
            trace["triage"] = _build_triage_ran_trace(
                mode=triage_mode,
                model=triage_model,
                provider=triage_provider,
                notify=None,
                urgency=None,
                reason=reason,
                selected_item_ids=[],
                ref_ctx_counts=ref_ctx_counts,
                workspace_dir=workspace_dir,
            )
            return None, self._record_wake_outcome(
                route_id,
                trigger=trigger,
                started_iso=started_iso,
                finished_iso=format_utc_timestamp(self._now_utc()),
                decision="TRIAGE_ERROR",
                changed_events=len(changed_items),
                due_timers=len(due_timers),
                delivered=False,
                source_errors=source_errors,
                trace=trace,
            )

        remind_before_map = normalize_remind_before_map(
            getattr(triage_decision, "remind_before", None)
        )
        persisted_remind_before_map: dict[str, list[int]] = {}
        if remind_before_map:
            persisted_remind_before_map = self._persist_triage_remind_before(
                route_id, ingest.polled_items, remind_before_map
            )

        selected_item_ids = list(
            getattr(triage_decision, "selected_item_ids", None)
            or ([item.item_id for item in changed_items] if triage_decision.should_notify else [])
        )
        trace["triage"] = _build_triage_ran_trace(
            mode=triage_mode,
            model=triage_model,
            provider=triage_provider,
            notify=triage_decision.should_notify,
            urgency=triage_decision.urgency,
            reason=triage_decision.reason,
            selected_item_ids=selected_item_ids,
            ref_ctx_counts=ref_ctx_counts,
            workspace_dir=workspace_dir,
            remind_before_map=persisted_remind_before_map,
        )
        if not triage_decision.should_notify:
            self._store.mark_events_triaged_silent(route_id, changed_items)
            self._mark_triggered_reminders(route_id, ingest.triggered_reminders)
            return triage_decision, self._record_wake_outcome(
                route_id,
                trigger=trigger,
                started_iso=started_iso,
                finished_iso=format_utc_timestamp(self._now_utc()),
                decision="TRIAGED_SILENT",
                changed_events=len(changed_items),
                due_timers=len(due_timers),
                delivered=False,
                source_errors=source_errors,
                trace=trace,
                triage_decision=triage_decision,
            )
        return triage_decision, None
