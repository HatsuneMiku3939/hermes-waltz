"""Five-stage deterministic wake pipeline orchestrator for the Waltz Kernel."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from waltz.kernel.briefing import _BriefingStageMixin, _summarize_brief_context_counts
from waltz.kernel.formatting import _extract_item_title
from waltz.kernel.ingestion import (
    _REMIND_BEFORE_GRACE_MINUTES,
    _extract_future_event_time,
    _IngestionStageMixin,
    _is_inactive_item_metadata,
    _synthesize_deleted_item,
    _synthesize_vanished_item,
)
from waltz.kernel.models import (
    DEFAULT_TRIAGE_MODE,
    DEFAULT_TRIAGE_TIMEOUT_SEC,
    OUTBOX_DEFAULT_TTL_SEC,
    OUTBOX_INITIAL_BACKOFF_SEC,
    OUTBOX_MAX_ATTEMPTS,
    OUTBOX_MAX_BACKOFF_SEC,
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
from waltz.kernel.payload import (
    PayloadSynthesisInput,
    _build_outbox_payload_data,
    _deserialize_triggered_reminders,
    _PayloadStageMixin,
    _summarize_trace_timer,
    _unpack_outbox_payload_data,
)
from waltz.kernel.ports import (
    Clock,
    DeliveryAdapter,
    FilterPort,
    SourceAdapter,
    SystemClock,
)
from waltz.kernel.scheduler import _parse_hhmm
from waltz.kernel.store import (
    WaltzStore,
    format_utc_timestamp,
    parse_utc_timestamp,
    resolve_followup_item_link,
)
from waltz.kernel.triage import (
    _call_filter_triage,
    _TriageStageMixin,
)

logger = logging.getLogger(__name__)

_MAX_TRACE_ITEMS = 50
_MAX_PAYLOAD_PREVIEW_CHARS = 600


class WaltzKernel(
    _IngestionStageMixin,
    _TriageStageMixin,
    _BriefingStageMixin,
    _PayloadStageMixin,
):
    """Deterministic workflow engine executing the five-stage route wake pipeline."""

    def __init__(
        self,
        store: WaltzStore,
        *,
        sources_by_route: dict[str, list[SourceAdapter]] | None = None,
        filter_port: FilterPort | None = None,
        delivery_adapter: DeliveryAdapter | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._store = store
        self._sources_by_route: dict[str, list[SourceAdapter]] = {
            route_id: list(adapters) for route_id, adapters in (sources_by_route or {}).items()
        }
        self._filter_port = filter_port
        self._delivery_adapter = delivery_adapter
        self._clock: Clock = clock or SystemClock()
        self._locks_guard = threading.Lock()
        self._route_locks: dict[str, threading.Lock] = {}

    def register_sources(self, route_id: str, sources: list[SourceAdapter]) -> None:
        """Attach or replace the ordered SourceAdapter list for a route."""
        self._sources_by_route[route_id] = list(sources)

    def _get_route_lock(self, route_id: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._route_locks.get(route_id)
            if lock is None:
                lock = threading.Lock()
                self._route_locks[route_id] = lock
            return lock

    def _now_utc(self) -> datetime:
        current = self._clock.now_utc()
        if current.tzinfo is None:
            return current.replace(tzinfo=UTC)
        return current.astimezone(UTC)

    def bind_route(self, config: RouteConfig, *, seed: bool = True) -> WakeResult:
        """Persist a route binding, optionally drain pending outbox, or run a baseline seed."""
        lock = self._get_route_lock(config.route_id)
        acquired = lock.acquire(timeout=10.0)
        try:
            now_dt = self._now_utc()
            now_iso = format_utc_timestamp(now_dt)
            existing = self._store.get_route(config.route_id)
            if acquired and existing is not None and seed:
                self._store.expire_stale_outbox(config.route_id, now_dt, now_iso)
            self._store.upsert_route(config, now_iso)
            if existing is not None:
                if config.session_key != existing.session_key:
                    self._store.mark_route_rebound(config.route_id, now_iso)
                self._store.reset_pending_outbox_backoff(config.route_id, now_iso)
                if not seed and acquired:
                    self._drain_pending_outbox_locked(config, now_dt, ignore_backoff=True)
        finally:
            if acquired:
                lock.release()

        if not seed:
            return WakeResult(
                route_id=config.route_id,
                trigger="bind",
                decision="BOUND",
                delivered=False,
            )
        return self._run_wake(
            config.route_id,
            trigger="seed",
            force_brief=False,
            seed=True,
        )

    def wake_route(
        self,
        route_id: str,
        *,
        trigger: str = "poll",
        force_brief: bool = False,
    ) -> WakeResult:
        """Execute the five-stage wake pipeline for a single route."""
        return self._run_wake(
            route_id,
            trigger=trigger,
            force_brief=force_brief,
            seed=False,
        )

    def add_followup_with_details(
        self,
        route_id: str,
        title: str,
        due_at: str,
        payload: dict[str, Any] | None = None,
        *,
        source: str | None = None,
        item_id: str | None = None,
    ) -> tuple[TimerRecord, str | None]:
        """Schedule a one-shot follow-up timer, optionally linking an inbox item snapshot."""
        if self._store.get_route(route_id) is None:
            raise KeyError(f"Unknown route: {route_id}")
        now_iso = format_utc_timestamp(self._now_utc())
        linked_source, linked_item_id, item_snapshot, warning = resolve_followup_item_link(
            self._store,
            route_id,
            source=source,
            item_id=item_id,
            captured_at=now_iso,
        )
        record = self._store.add_timer(
            route_id=route_id,
            kind="followup",
            due_at=due_at,
            title=title,
            payload=payload,
            created_at=now_iso,
            item_source=linked_source,
            item_id=linked_item_id,
            item_snapshot=item_snapshot,
        )
        return record, warning

    def add_followup(
        self,
        route_id: str,
        title: str,
        due_at: str,
        payload: dict[str, Any] | None = None,
        *,
        source: str | None = None,
        item_id: str | None = None,
    ) -> str:
        """Schedule a one-shot follow-up timer for route_id and return its timer ID."""
        record, _ = self.add_followup_with_details(
            route_id,
            title,
            due_at,
            payload=payload,
            source=source,
            item_id=item_id,
        )
        return record.id

    def route_status(self, route_id: str) -> dict[str, Any]:
        """Return durable status for route_id from SQLite."""
        return self._store.route_status(route_id)

    def render_outbox_payload(
        self,
        outbox_id: int,
        *,
        route_id: str | None = None,
        session_key: str | None = None,
    ) -> dict[str, Any]:
        """Validate bound session ownership and dynamically re-synthesize an outbox wake payload."""
        if isinstance(outbox_id, bool) or not isinstance(outbox_id, int) or outbox_id <= 0:
            return {
                "ok": False,
                "error": "invalid_outbox_id",
                "message": "outbox_id must be a positive integer.",
            }
        if not isinstance(session_key, str) or not session_key.strip():
            return {
                "ok": False,
                "error": "session_key_required",
                "message": "waltz_get_wake_payload requires a bound session context.",
            }
        record = self._store.get_outbox_by_id(outbox_id)
        if record is None:
            return {
                "ok": False,
                "error": "not_found",
                "message": f"Outbox record {outbox_id} not found.",
            }
        if route_id is not None:
            if not isinstance(route_id, str):
                return {
                    "ok": False,
                    "error": "route_mismatch",
                    "message": f"Outbox record {outbox_id} does not match the requested route.",
                }
            stripped_route_id = route_id.strip()
            if stripped_route_id and stripped_route_id != record.route_id:
                return {
                    "ok": False,
                    "error": "route_mismatch",
                    "message": (
                        f"Outbox record {outbox_id} does not belong to route '{stripped_route_id}'."
                    ),
                }
        route = self._store.get_route(record.route_id)
        if route is None:
            return {
                "ok": False,
                "error": "route_not_found",
                "message": f"Route '{record.route_id}' is not registered.",
            }
        if session_key.strip() != route.session_key.strip():
            return {
                "ok": False,
                "error": "session_mismatch",
                "message": "Current session is not bound to this wake payload's route.",
            }
        if record.status == "expired":
            return {
                "ok": False,
                "error": "expired",
                "message": f"Outbox record {outbox_id} has expired.",
            }

        data = record.payload_data
        orig_trigger = str(data.get("trigger") or "poll")
        orig_started_iso = str(data.get("started_iso") or record.created_at or "")
        raw_is_brief = data.get("is_brief")
        orig_is_brief = (
            raw_is_brief if isinstance(raw_is_brief, bool) else (orig_trigger == "daily_brief")
        )
        raw_brief_context = data.get("brief_context")
        orig_brief_context = raw_brief_context if isinstance(raw_brief_context, dict) else None
        changed_items, due_timers, source_errors, triage_decision, _triggered_reminders = (
            _unpack_outbox_payload_data(data)
        )

        injected_auto_actions: list[dict[str, str]] = []
        payload, _summary = self._synthesize_payload(
            PayloadSynthesisInput(
                route=route,
                trigger=orig_trigger,
                started_iso=orig_started_iso,
                changed_items=changed_items,
                due_timers=due_timers,
                source_errors=source_errors,
                triage_decision=triage_decision,
                digest_hash=record.digest_hash,
                is_brief=orig_is_brief,
                brief_context=orig_brief_context,
                is_retry=(record.attempts > 1),
            ),
            injected_auto_actions_out=injected_auto_actions,
        )
        return {
            "ok": True,
            "outbox_id": record.id,
            "route_id": record.route_id,
            "trigger": orig_trigger,
            "digest_hash": record.digest_hash,
            "status": record.status,
            "created_at": record.created_at,
            "sent_at": record.updated_at if record.status == "sent" else None,
            "injected_auto_actions": injected_auto_actions,
            "payload": payload,
        }

    def drain_pending_outbox(self, route_id: str) -> list[WakeResult]:
        """Expire stale outbox rows and retry due pending deliveries under the per-route lock."""
        lock = self._get_route_lock(route_id)
        if not lock.acquire(blocking=False):
            return [
                WakeResult(
                    route_id=route_id,
                    trigger="outbox_retry",
                    decision="SKIPPED_LOCKED",
                    delivered=False,
                )
            ]
        try:
            route = self._store.get_route(route_id)
            if route is None:
                raise KeyError(f"Unknown route: {route_id}")
            return self._drain_pending_outbox_locked(route, self._now_utc())
        finally:
            lock.release()

    def _drain_pending_outbox_locked(
        self,
        route: RouteConfig,
        now_dt: datetime,
        *,
        ignore_backoff: bool = False,
    ) -> list[WakeResult]:
        now_iso = format_utc_timestamp(now_dt)
        triage_mode = str(
            route.settings.get("triage_mode", DEFAULT_TRIAGE_MODE) or DEFAULT_TRIAGE_MODE
        )
        results: list[WakeResult] = []

        expired_records = self._store.expire_stale_outbox(route.route_id, now_dt, now_iso)
        for expired in expired_records:
            changed_items, due_timers, source_errors, triage_decision, _ = (
                _unpack_outbox_payload_data(expired.payload_data)
            )
            expired_trace = {
                "sources_polled": [],
                "fetched_count": 0,
                "items": [],
                "due_timers": [_summarize_trace_timer(timer) for timer in due_timers],
                "triage": {
                    "ran": False,
                    "mode": triage_mode,
                    "skipped_reason": "outbox_retry",
                    "notify": None,
                    "urgency": None,
                    "reason": None,
                    "selected_item_ids": [],
                },
                "delivery": {
                    "attempted": False,
                    "delivered": False,
                    "digest_hash": expired.digest_hash,
                    "payload_preview": None,
                    "injected_auto_actions": [],
                    "outbox_id": expired.id,
                    "outbox_status": "expired",
                    "attempts": expired.attempts,
                },
            }
            self._store.record_run(
                route.route_id,
                trigger="outbox_retry",
                started_at=now_iso,
                finished_at=now_iso,
                changed_events=len(changed_items),
                due_timers=len(due_timers),
                decision="OUTBOX_EXPIRED",
                source_errors=source_errors,
                trace=expired_trace,
            )
            results.append(
                WakeResult(
                    route_id=route.route_id,
                    trigger="outbox_retry",
                    decision="OUTBOX_EXPIRED",
                    changed_events=len(changed_items),
                    due_timers=len(due_timers),
                    delivered=False,
                    digest_hash=expired.digest_hash,
                    source_errors=tuple(source_errors),
                    triage_decision=triage_decision,
                )
            )

        due_records = self._store.get_due_pending_outbox(
            route.route_id,
            now_dt,
            ignore_backoff=ignore_backoff,
        )
        for record in due_records:
            data = record.payload_data
            orig_trigger = str(data.get("trigger") or "poll")
            orig_started_iso = str(data.get("started_iso") or record.created_at or now_iso)
            raw_brief_date = data.get("daily_brief_date")
            daily_brief_date = raw_brief_date if isinstance(raw_brief_date, str) else None
            raw_is_brief = data.get("is_brief")
            orig_is_brief = (
                raw_is_brief if isinstance(raw_is_brief, bool) else (orig_trigger == "daily_brief")
            )
            raw_brief_context = data.get("brief_context")
            orig_brief_context = raw_brief_context if isinstance(raw_brief_context, dict) else None
            changed_items, due_timers, source_errors, triage_decision, triggered_reminders = (
                _unpack_outbox_payload_data(data)
            )
            injected_auto_actions: list[dict[str, str]] = []
            selection_counts: dict[str, int] = {}
            payload, _summary = self._synthesize_payload(
                PayloadSynthesisInput(
                    route=route,
                    trigger=orig_trigger,
                    started_iso=orig_started_iso,
                    changed_items=changed_items,
                    due_timers=due_timers,
                    source_errors=source_errors,
                    triage_decision=triage_decision,
                    digest_hash=record.digest_hash,
                    is_brief=orig_is_brief,
                    brief_context=orig_brief_context,
                    is_retry=True,
                ),
                injected_auto_actions_out=injected_auto_actions,
                selection_counts_out=selection_counts,
            )
            trigger_text = self._build_compact_wake_trigger(
                route_id=route.route_id,
                trigger=orig_trigger,
                outbox_id=record.id,
                urgency=triage_decision.urgency if triage_decision is not None else None,
                is_retry=True,
            )
            attempt_started_iso = format_utc_timestamp(self._now_utc())
            delivered, last_error = self._deliver_with_error(route.session_key, trigger_text)
            attempt_finished_dt = self._now_utc()
            attempt_finished_iso = format_utc_timestamp(attempt_finished_dt)
            timer_ids = [timer.id for timer in due_timers]

            if delivered:
                self._store.mark_outbox_sent(
                    route.route_id,
                    record.id,
                    items=changed_items,
                    timer_ids=timer_ids,
                    now_iso=attempt_finished_iso,
                    daily_brief_date=daily_brief_date,
                )
                self._mark_triggered_reminders(route.route_id, triggered_reminders)
                sent_trace = {
                    "sources_polled": [],
                    "fetched_count": 0,
                    "items": [],
                    "due_timers": [_summarize_trace_timer(timer) for timer in due_timers],
                    "triage": {
                        "ran": False,
                        "mode": triage_mode,
                        "skipped_reason": "outbox_retry",
                        "notify": None,
                        "urgency": None,
                        "reason": None,
                        "selected_item_ids": [],
                    },
                    "delivery": {
                        "attempted": True,
                        "delivered": True,
                        "digest_hash": record.digest_hash,
                        "payload_preview": payload[:_MAX_PAYLOAD_PREVIEW_CHARS],
                        "injected_auto_actions": injected_auto_actions,
                        "selected_event_count": selection_counts.get(
                            "selected_event_count", len(changed_items)
                        ),
                        "unselected_event_count": selection_counts.get("unselected_event_count", 0),
                        "outbox_id": record.id,
                        "outbox_status": "sent",
                        "attempts": record.attempts + 1,
                        **(
                            {
                                "brief_context_counts": _summarize_brief_context_counts(
                                    orig_brief_context
                                )
                            }
                            if orig_brief_context is not None
                            else {}
                        ),
                    },
                }
                self._store.record_run(
                    route.route_id,
                    trigger="outbox_retry",
                    started_at=attempt_started_iso,
                    finished_at=attempt_finished_iso,
                    changed_events=len(changed_items),
                    due_timers=len(due_timers),
                    decision="DELIVERED",
                    source_errors=source_errors,
                    trace=sent_trace,
                )
                results.append(
                    WakeResult(
                        route_id=route.route_id,
                        trigger="outbox_retry",
                        decision="DELIVERED",
                        changed_events=len(changed_items),
                        due_timers=len(due_timers),
                        delivered=True,
                        digest_hash=record.digest_hash,
                        source_errors=tuple(source_errors),
                        triage_decision=triage_decision,
                    )
                )
                continue

            next_attempts = record.attempts + 1
            backoff_sec = min(
                OUTBOX_INITIAL_BACKOFF_SEC * (2**record.attempts),
                OUTBOX_MAX_BACKOFF_SEC,
            )
            next_retry_dt = attempt_finished_dt + timedelta(seconds=backoff_sec)
            expires_dt = (
                parse_utc_timestamp(record.expires_at)
                if isinstance(record.expires_at, str) and record.expires_at.strip()
                else None
            )
            exhausted = next_attempts >= OUTBOX_MAX_ATTEMPTS or (
                expires_dt is not None and next_retry_dt >= expires_dt
            )
            final_status = self._store.mark_outbox_retry(
                route.route_id,
                record.id,
                next_retry_at=format_utc_timestamp(next_retry_dt),
                last_error=last_error,
                now_iso=attempt_finished_iso,
                exhausted=exhausted,
                timer_ids=timer_ids,
            )
            decision = "OUTBOX_EXPIRED" if final_status == "expired" else "DELIVERY_FAILED"
            retry_trace = {
                "sources_polled": [],
                "fetched_count": 0,
                "items": [],
                "due_timers": [_summarize_trace_timer(timer) for timer in due_timers],
                "triage": {
                    "ran": False,
                    "mode": triage_mode,
                    "skipped_reason": "outbox_retry",
                    "notify": None,
                    "urgency": None,
                    "reason": None,
                    "selected_item_ids": [],
                },
                "delivery": {
                    "attempted": True,
                    "delivered": False,
                    "digest_hash": record.digest_hash,
                    "payload_preview": payload[:_MAX_PAYLOAD_PREVIEW_CHARS],
                    "injected_auto_actions": injected_auto_actions,
                    "outbox_id": record.id,
                    "outbox_status": final_status,
                    "attempts": next_attempts,
                    "last_error": last_error,
                    "next_retry_at": None if exhausted else format_utc_timestamp(next_retry_dt),
                    **(
                        {
                            "brief_context_counts": _summarize_brief_context_counts(
                                orig_brief_context
                            )
                        }
                        if orig_brief_context is not None
                        else {}
                    ),
                },
            }
            self._store.record_run(
                route.route_id,
                trigger="outbox_retry",
                started_at=attempt_started_iso,
                finished_at=attempt_finished_iso,
                changed_events=len(changed_items),
                due_timers=len(due_timers),
                decision=decision,
                source_errors=source_errors,
                trace=retry_trace,
            )
            results.append(
                WakeResult(
                    route_id=route.route_id,
                    trigger="outbox_retry",
                    decision=decision,
                    changed_events=len(changed_items),
                    due_timers=len(due_timers),
                    delivered=False,
                    digest_hash=record.digest_hash,
                    source_errors=tuple(source_errors),
                    triage_decision=triage_decision,
                )
            )

        return results

    def _run_wake(
        self,
        route_id: str,
        *,
        trigger: str,
        force_brief: bool,
        seed: bool,
    ) -> WakeResult:
        # Stage 1: Claim (per-route single-flight lock)
        lock = self._get_route_lock(route_id)
        if not lock.acquire(blocking=False):
            return WakeResult(
                route_id=route_id,
                trigger=trigger,
                decision="SKIPPED_LOCKED",
                delivered=False,
            )

        try:
            route = self._store.get_route(route_id)
            if route is None:
                raise KeyError(f"Unknown route: {route_id}")

            started_dt = self._now_utc()
            started_iso = format_utc_timestamp(started_dt)

            if not seed and trigger == "outbox_retry":
                drained = self._drain_pending_outbox_locked(route, started_dt)
                if drained:
                    return drained[-1]
                finished_iso = format_utc_timestamp(self._now_utc())
                triage_mode = str(
                    route.settings.get("triage_mode", DEFAULT_TRIAGE_MODE) or DEFAULT_TRIAGE_MODE
                )
                self._store.record_run(
                    route_id,
                    trigger="outbox_retry",
                    started_at=started_iso,
                    finished_at=finished_iso,
                    changed_events=0,
                    due_timers=0,
                    decision="SILENT",
                    source_errors=[],
                    trace={
                        "sources_polled": [],
                        "fetched_count": 0,
                        "items": [],
                        "due_timers": [],
                        "triage": {
                            "ran": False,
                            "mode": triage_mode,
                            "skipped_reason": "no_due_outbox",
                            "notify": None,
                            "urgency": None,
                            "reason": None,
                            "selected_item_ids": [],
                        },
                        "delivery": {
                            "attempted": False,
                            "delivered": False,
                            "digest_hash": None,
                            "payload_preview": None,
                            "injected_auto_actions": [],
                        },
                    },
                )
                return WakeResult(
                    route_id=route_id,
                    trigger="outbox_retry",
                    decision="SILENT",
                    changed_events=0,
                    due_timers=0,
                    delivered=False,
                )

            drained_outbox: list[WakeResult] = []
            if not seed:
                drained_outbox = self._drain_pending_outbox_locked(
                    route,
                    started_dt,
                    ignore_backoff=(trigger == "manual"),
                )

            # Stage 2: Ingest & Diff (error-isolated sources)
            adapters = self._sources_by_route.get(route_id, [])
            adapters_by_name: dict[str, SourceAdapter] = {
                getattr(adapter, "name", type(adapter).__name__): adapter for adapter in adapters
            }
            sources_polled = [
                getattr(adapter, "name", type(adapter).__name__) for adapter in adapters
            ]
            polled_items, source_errors, poll_outcomes = self._poll_sources_with_meta(route_id)
            direct_polled_ids_by_source: dict[str, set[str]] = {}
            for item in polled_items:
                direct_polled_ids_by_source.setdefault(item.source, set()).add(item.item_id)
            seeded_at_dt: datetime | None = None
            seeded_at_by_source: dict[str, datetime | None] | None = None
            if not seed:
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
                                seeded_at_by_source[src_name] = parse_utc_timestamp(
                                    raw_src_seeded.strip()
                                )
                            except ValueError:
                                seeded_at_by_source[src_name] = None
                        else:
                            seeded_at_by_source[src_name] = None

            for outcome in poll_outcomes:
                self._store.record_source_poll_result(
                    route_id,
                    outcome.source,
                    ok=outcome.ok,
                    now_iso=started_iso,
                    error=outcome.error,
                    mark_seeded=outcome.ok and (seed or seeded_at_dt is not None),
                )

            vanished_diagnostics: dict[str, dict[str, Any]] = {}
            if not seed:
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
                            raw_start = stored.metadata.get("start")
                            if isinstance(raw_start, str) and raw_start.strip():
                                try:
                                    start_utc = parse_utc_timestamp(raw_start.strip())
                                except ValueError:
                                    start_utc = None
                                if start_utc is not None and start_utc <= started_dt:
                                    continue
                        candidates.append(stored)

                    if not candidates:
                        continue

                    adapter = adapters_by_name.get(outcome.source)
                    refetch_fn = (
                        getattr(adapter, "refetch_items", None) if adapter is not None else None
                    )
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

                    candidates_by_id = {stored.item_id: stored for stored in candidates}
                    try:
                        refetch_result = refetch_fn([stored.item_id for stored in candidates])
                    except Exception as exc:
                        err_msg = f"vanished refetch failed: {type(exc).__name__}: {exc}"
                        source_errors.append(SourceError(source=outcome.source, error=err_msg))
                        for stored in candidates:
                            polled_items.append(
                                _synthesize_vanished_item(
                                    stored, started_iso, refetch_error=err_msg
                                )
                            )
                        vanished_diagnostics[outcome.source] = {
                            "candidates": len(candidates),
                            "cap": outcome.max_refetch_per_poll,
                            "vanished_refetch_capped": False,
                            "refetched": 0,
                            "deleted": 0,
                            "vanished": len(candidates),
                            "error": err_msg[:200],
                        }
                        continue

                    if not isinstance(refetch_result, RefetchResult):
                        err_msg = "vanished refetch failed: invalid RefetchResult"
                        source_errors.append(SourceError(source=outcome.source, error=err_msg))
                        for stored in candidates:
                            polled_items.append(
                                _synthesize_vanished_item(
                                    stored, started_iso, refetch_error=err_msg
                                )
                            )
                        vanished_diagnostics[outcome.source] = {
                            "candidates": len(candidates),
                            "cap": outcome.max_refetch_per_poll,
                            "vanished_refetch_capped": False,
                            "refetched": 0,
                            "deleted": 0,
                            "vanished": len(candidates),
                            "error": err_msg,
                        }
                        continue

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

                    missing_ids = [
                        stored.item_id
                        for stored in candidates
                        if stored.item_id not in accounted_ids
                    ]
                    vanished_count = 0
                    refetch_err = (refetch_result.error or "").strip() or None
                    for item_id in missing_ids:
                        stored = candidates_by_id[item_id]
                        polled_items.append(
                            _synthesize_vanished_item(
                                stored, started_iso, refetch_error=refetch_err
                            )
                        )
                        vanished_count += 1

                    if vanished_count > 0:
                        warn_msg = (
                            f"vanished refetch fallback ({vanished_count} item(s)): {refetch_err}"
                            if refetch_err
                            else f"vanished refetch fallback ({vanished_count} item(s))"
                        )
                        source_errors.append(SourceError(source=outcome.source, error=warn_msg))

                    diag: dict[str, Any] = {
                        "candidates": len(candidates),
                        "cap": outcome.max_refetch_per_poll,
                        "vanished_refetch_capped": False,
                        "refetched": refetched_count,
                        "deleted": deleted_count,
                        "vanished": vanished_count,
                    }
                    if refetch_err:
                        diag["error"] = refetch_err[:200]
                    vanished_diagnostics[outcome.source] = diag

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
                    direct_ids = direct_polled_ids_by_source.get(outcome.source, set())
                    self._store.set_items_in_latest_poll(route_id, outcome.source, direct_ids)

            triggered_reminders: list[tuple[str, str, list[int]]] = []
            remind_due_meta: dict[tuple[str, str], dict[str, Any]] = {}
            if not seed:
                pending_reminder_offsets: dict[tuple[str, str], set[int]] = {}
                for pending_rec in self._store.list_outbox(route_id, status="pending"):
                    for rem_src, rem_item_id, rem_offsets in _deserialize_triggered_reminders(
                        pending_rec.payload_data.get("triggered_reminders")
                    ):
                        pending_reminder_offsets.setdefault((rem_src, rem_item_id), set()).update(
                            rem_offsets
                        )
                deduped_polled: dict[tuple[str, str], InboxItem] = {}
                for item in polled_items:
                    deduped_polled[(item.source, item.item_id)] = item
                for (item_source, item_id), item in deduped_polled.items():
                    if item_statuses.get((item_source, item_id)) != "unchanged":
                        continue
                    if _is_inactive_item_metadata(item.metadata):
                        continue
                    remind_before, reminded_offsets = self._store.get_item_reminder_state(
                        route_id, item_source, item_id
                    )
                    if not remind_before:
                        continue
                    event_dt = _extract_future_event_time(item)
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

            due_timers = [] if seed else self._store.get_due_timers(route_id, started_dt)

            triage_mode = str(
                route.settings.get("triage_mode", DEFAULT_TRIAGE_MODE) or DEFAULT_TRIAGE_MODE
            )
            triage_timeout_sec = int(
                route.settings.get("triage_timeout_sec", DEFAULT_TRIAGE_TIMEOUT_SEC)
            )
            triage_model = str(route.settings.get("triage_model") or "").strip()
            triage_provider = str(route.settings.get("triage_provider") or "").strip()
            workspace_dir = str(route.settings.get("workspace_dir") or "").strip()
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
                        "seeded"
                        if seed
                        else item_statuses.get((item.source, item.item_id), "unchanged")
                    ),
                    "snapshot_hash": item.snapshot_hash,
                    "timestamp": str(
                        item.metadata.get("timestamp") or item.metadata.get("start") or ""
                    ),
                    "unread": item.metadata.get("unread"),
                }
                due_extra = remind_due_meta.get((item.source, item.item_id))
                if due_extra:
                    item_trace.update(due_extra)
                trace_items.append(item_trace)

            trace: dict[str, Any] = {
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

            # Stage 3: Quiet Gate & Two-Stage Triage Filter
            if seed:
                finished_iso = format_utc_timestamp(self._now_utc())
                self._store.mark_events_reported(route_id, polled_items)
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
                trace["triage"]["skipped_reason"] = "seed"
                self._store.record_run(
                    route_id,
                    trigger=trigger,
                    started_at=started_iso,
                    finished_at=finished_iso,
                    changed_events=len(changed_items),
                    due_timers=0,
                    decision="SEEDED",
                    source_errors=source_errors,
                    trace=trace,
                )
                return WakeResult(
                    route_id=route_id,
                    trigger=trigger,
                    decision="SEEDED",
                    changed_events=len(changed_items),
                    due_timers=0,
                    delivered=False,
                    source_errors=tuple(source_errors),
                )

            local_date = started_dt.astimezone(ZoneInfo(route.timezone or "UTC")).date().isoformat()
            just_delivered_daily_brief = (
                trigger == "daily_brief"
                and any(res.delivered for res in drained_outbox)
                and (self._store.get_route_meta(route_id) or {}).get("last_daily_brief_date")
                == local_date
            )
            effective_force_brief = (
                force_brief or trigger == "daily_brief"
            ) and not just_delivered_daily_brief
            if not changed_items and not due_timers and not effective_force_brief:
                if drained_outbox:
                    return drained_outbox[-1]
                finished_iso = format_utc_timestamp(self._now_utc())
                trace["triage"]["skipped_reason"] = "no_changes"
                self._store.record_run(
                    route_id,
                    trigger=trigger,
                    started_at=started_iso,
                    finished_at=finished_iso,
                    changed_events=0,
                    due_timers=0,
                    decision="SILENT",
                    source_errors=source_errors,
                    trace=trace,
                )
                return WakeResult(
                    route_id=route_id,
                    trigger=trigger,
                    decision="SILENT",
                    changed_events=0,
                    due_timers=0,
                    delivered=False,
                    source_errors=tuple(source_errors),
                )

            triage_enabled = bool(route.settings.get("triage_enabled", True))
            triage_decision: TriageDecision | None = None
            bypass_filter = effective_force_brief or bool(due_timers) or not triage_enabled
            if not bypass_filter and self._filter_port is not None:
                ref_ctx = self._store.build_reference_context(
                    route_id,
                    changed_items=changed_items,
                    now_utc=started_dt,
                )
                ref_ctx_counts = {
                    "upcoming": len(ref_ctx.get("upcoming_items", [])),
                    "related": len(ref_ctx.get("related_items", [])),
                    "pending_timers": len(ref_ctx.get("pending_timers", [])),
                }
                context_summary = self._build_triage_context(
                    route,
                    trigger,
                    changed_items,
                    reference_context=ref_ctx,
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
                    finished_iso = format_utc_timestamp(self._now_utc())
                    exc_detail = " ".join(str(exc).split()).strip()[:300]
                    trace["triage"] = {
                        "ran": True,
                        "mode": triage_mode,
                        "model": triage_model or None,
                        "provider": triage_provider or None,
                        "skipped_reason": None,
                        "notify": None,
                        "urgency": None,
                        "reason": (
                            f"{type(exc).__name__}: {exc_detail}"
                            if exc_detail
                            else type(exc).__name__
                        ),
                        "selected_item_ids": [],
                        "reference_context_counts": ref_ctx_counts,
                    }
                    if workspace_dir:
                        trace["triage"]["workspace_dir"] = workspace_dir
                    self._store.record_run(
                        route_id,
                        trigger=trigger,
                        started_at=started_iso,
                        finished_at=finished_iso,
                        changed_events=len(changed_items),
                        due_timers=len(due_timers),
                        decision="TRIAGE_ERROR",
                        source_errors=source_errors,
                        trace=trace,
                    )
                    return WakeResult(
                        route_id=route_id,
                        trigger=trigger,
                        decision="TRIAGE_ERROR",
                        changed_events=len(changed_items),
                        due_timers=len(due_timers),
                        delivered=False,
                        source_errors=tuple(source_errors),
                    )
                remind_before_map = normalize_remind_before_map(
                    getattr(triage_decision, "remind_before", None)
                )
                if remind_before_map:
                    items_by_id: dict[str, list[InboxItem]] = {}
                    for polled in polled_items:
                        items_by_id.setdefault(polled.item_id, []).append(polled)
                    for target_item_id, offsets in remind_before_map.items():
                        seen_sources: set[str] = set()
                        for matched in items_by_id.get(target_item_id, ()):
                            if matched.source in seen_sources:
                                continue
                            seen_sources.add(matched.source)
                            self._store.set_item_remind_before(
                                route_id,
                                matched.source,
                                matched.item_id,
                                offsets,
                            )

                selected_item_ids = list(
                    getattr(triage_decision, "selected_item_ids", None)
                    or (
                        [item.item_id for item in changed_items]
                        if triage_decision.should_notify
                        else []
                    )
                )
                trace["triage"] = {
                    "ran": True,
                    "mode": triage_mode,
                    "model": triage_model or None,
                    "provider": triage_provider or None,
                    "skipped_reason": None,
                    "notify": triage_decision.should_notify,
                    "urgency": triage_decision.urgency,
                    "reason": triage_decision.reason,
                    "selected_item_ids": selected_item_ids,
                    "reference_context_counts": ref_ctx_counts,
                }
                if remind_before_map:
                    trace["triage"]["remind_before"] = {
                        item_id: [format_duration_minutes(m) for m in offsets]
                        for item_id, offsets in remind_before_map.items()
                    }
                if workspace_dir:
                    trace["triage"]["workspace_dir"] = workspace_dir
                if not triage_decision.should_notify:
                    finished_iso = format_utc_timestamp(self._now_utc())
                    self._store.mark_events_triaged_silent(route_id, changed_items)
                    self._mark_triggered_reminders(route_id, triggered_reminders)
                    self._store.record_run(
                        route_id,
                        trigger=trigger,
                        started_at=started_iso,
                        finished_at=finished_iso,
                        changed_events=len(changed_items),
                        due_timers=len(due_timers),
                        decision="TRIAGED_SILENT",
                        source_errors=source_errors,
                        trace=trace,
                    )
                    return WakeResult(
                        route_id=route_id,
                        trigger=trigger,
                        decision="TRIAGED_SILENT",
                        changed_events=len(changed_items),
                        due_timers=len(due_timers),
                        delivered=False,
                        source_errors=tuple(source_errors),
                        triage_decision=triage_decision,
                    )
            elif effective_force_brief or bool(due_timers):
                trace["triage"]["skipped_reason"] = "bypass_trigger"
            elif not triage_enabled:
                trace["triage"]["skipped_reason"] = "triage_disabled"
            else:
                trace["triage"]["skipped_reason"] = "no_filter"

            # Re-fetch route before Stage 4/5 in case a concurrent re-bind or delete occurred
            # during long polling or triage execution.
            latest_route = self._store.get_route(route_id)
            if latest_route is None:
                return WakeResult(
                    route_id=route_id,
                    trigger=trigger,
                    decision="ROUTE_DELETED",
                    changed_events=len(changed_items),
                    due_timers=len(due_timers),
                    delivered=False,
                    source_errors=tuple(source_errors),
                    triage_decision=triage_decision,
                )
            route = latest_route

            # Stage 4: Synthesize (untrusted envelope + idempotent digest)
            digest_hash = self._compute_digest_hash(
                route_id=route_id,
                trigger=trigger,
                effective_force_brief=effective_force_brief,
                local_date=local_date,
                changed_items=changed_items,
                due_timers=due_timers,
            )

            if self._store.has_outbox_digest(route_id, digest_hash):
                finished_iso = format_utc_timestamp(self._now_utc())
                if changed_items:
                    self._store.mark_events_processed(route_id, changed_items)
                if (
                    triggered_reminders
                    and self._store.get_outbox_status(route_id, digest_hash) != "pending"
                ):
                    self._mark_triggered_reminders(route_id, triggered_reminders)
                trace["delivery"]["digest_hash"] = digest_hash
                self._store.record_run(
                    route_id,
                    trigger=trigger,
                    started_at=started_iso,
                    finished_at=finished_iso,
                    changed_events=len(changed_items),
                    due_timers=len(due_timers),
                    decision="SILENT_DUPLICATE_DIGEST",
                    source_errors=source_errors,
                    trace=trace,
                )
                return WakeResult(
                    route_id=route_id,
                    trigger=trigger,
                    decision="SILENT_DUPLICATE_DIGEST",
                    changed_events=len(changed_items),
                    due_timers=len(due_timers),
                    delivered=False,
                    digest_hash=digest_hash,
                    source_errors=tuple(source_errors),
                    triage_decision=triage_decision,
                )

            is_brief = effective_force_brief
            brief_context: dict[str, Any] | None = (
                self._build_daily_brief_context(
                    route,
                    started_dt,
                    polled_items,
                    source_errors,
                    poll_outcomes=poll_outcomes,
                )
                if is_brief
                else None
            )
            injected_auto_actions: list[dict[str, str]] = []
            selection_counts: dict[str, int] = {}
            payload, summary = self._synthesize_payload(
                PayloadSynthesisInput(
                    route=route,
                    trigger=trigger,
                    started_iso=started_iso,
                    changed_items=changed_items,
                    due_timers=due_timers,
                    source_errors=source_errors,
                    triage_decision=triage_decision,
                    digest_hash=digest_hash,
                    is_brief=is_brief,
                    brief_context=brief_context,
                ),
                injected_auto_actions_out=injected_auto_actions,
                selection_counts_out=selection_counts,
            )

            # Stage 5: Durable Outbox Enqueue -> Emit -> Commit / Schedule Retry
            daily_brief_date = local_date if trigger == "daily_brief" else None
            timer_ids = [timer.id for timer in due_timers]
            payload_data = _build_outbox_payload_data(
                trigger=trigger,
                started_iso=started_iso,
                local_date=local_date,
                daily_brief_date=daily_brief_date,
                changed_items=changed_items,
                due_timers=due_timers,
                source_errors=source_errors,
                triage_decision=triage_decision,
                triggered_reminders=triggered_reminders,
                is_brief=is_brief,
                brief_context=brief_context,
            )
            expires_dt = started_dt + timedelta(seconds=OUTBOX_DEFAULT_TTL_SEC)
            outbox_record = self._store.enqueue_outbox(
                route_id,
                digest_hash=digest_hash,
                summary=summary,
                payload_data=payload_data,
                now_iso=started_iso,
                expires_at=format_utc_timestamp(expires_dt),
                items=changed_items,
                timer_ids=timer_ids,
            )
            if outbox_record is None:
                finished_iso = format_utc_timestamp(self._now_utc())
                trace["delivery"]["digest_hash"] = digest_hash
                self._store.record_run(
                    route_id,
                    trigger=trigger,
                    started_at=started_iso,
                    finished_at=finished_iso,
                    changed_events=len(changed_items),
                    due_timers=len(due_timers),
                    decision="SILENT_DUPLICATE_DIGEST",
                    source_errors=source_errors,
                    trace=trace,
                )
                return WakeResult(
                    route_id=route_id,
                    trigger=trigger,
                    decision="SILENT_DUPLICATE_DIGEST",
                    changed_events=len(changed_items),
                    due_timers=len(due_timers),
                    delivered=False,
                    digest_hash=digest_hash,
                    source_errors=tuple(source_errors),
                    triage_decision=triage_decision,
                )

            trigger_text = self._build_compact_wake_trigger(
                route_id=route_id,
                trigger=trigger,
                outbox_id=outbox_record.id,
                urgency=triage_decision.urgency if triage_decision is not None else None,
                is_retry=False,
            )
            delivered, last_error = self._deliver_with_error(route.session_key, trigger_text)
            finished_dt = self._now_utc()
            finished_iso = format_utc_timestamp(finished_dt)
            trace["delivery"] = {
                "attempted": True,
                "delivered": delivered,
                "digest_hash": digest_hash,
                "payload_preview": payload[:_MAX_PAYLOAD_PREVIEW_CHARS],
                "injected_auto_actions": injected_auto_actions,
                "selected_event_count": selection_counts.get(
                    "selected_event_count", len(changed_items)
                ),
                "unselected_event_count": selection_counts.get("unselected_event_count", 0),
                "outbox_id": outbox_record.id,
            }
            if brief_context is not None:
                trace["delivery"]["brief_context_counts"] = _summarize_brief_context_counts(
                    brief_context
                )

            if delivered:
                self._store.mark_outbox_sent(
                    route_id,
                    outbox_record.id,
                    items=changed_items,
                    timer_ids=timer_ids,
                    now_iso=finished_iso,
                    daily_brief_date=daily_brief_date,
                )
                self._mark_triggered_reminders(route_id, triggered_reminders)
                trace["delivery"]["outbox_status"] = "sent"
                trace["delivery"]["attempts"] = 1
                self._store.record_run(
                    route_id,
                    trigger=trigger,
                    started_at=started_iso,
                    finished_at=finished_iso,
                    changed_events=len(changed_items),
                    due_timers=len(due_timers),
                    decision="DELIVERED",
                    source_errors=source_errors,
                    trace=trace,
                )
                return WakeResult(
                    route_id=route_id,
                    trigger=trigger,
                    decision="DELIVERED",
                    changed_events=len(changed_items),
                    due_timers=len(due_timers),
                    delivered=True,
                    digest_hash=digest_hash,
                    source_errors=tuple(source_errors),
                    triage_decision=triage_decision,
                )

            next_retry_dt = finished_dt + timedelta(seconds=OUTBOX_INITIAL_BACKOFF_SEC)
            exhausted = OUTBOX_MAX_ATTEMPTS <= 1 or next_retry_dt >= expires_dt
            final_status = self._store.mark_outbox_retry(
                route_id,
                outbox_record.id,
                next_retry_at=format_utc_timestamp(next_retry_dt),
                last_error=last_error,
                now_iso=finished_iso,
                exhausted=exhausted,
                timer_ids=timer_ids,
            )
            decision = "OUTBOX_EXPIRED" if final_status == "expired" else "DELIVERY_FAILED"
            trace["delivery"]["outbox_status"] = final_status
            trace["delivery"]["attempts"] = 1
            trace["delivery"]["last_error"] = last_error
            trace["delivery"]["next_retry_at"] = (
                None if exhausted else format_utc_timestamp(next_retry_dt)
            )
            self._store.record_run(
                route_id,
                trigger=trigger,
                started_at=started_iso,
                finished_at=finished_iso,
                changed_events=len(changed_items),
                due_timers=len(due_timers),
                decision=decision,
                source_errors=source_errors,
                trace=trace,
            )
            return WakeResult(
                route_id=route_id,
                trigger=trigger,
                decision=decision,
                changed_events=len(changed_items),
                due_timers=len(due_timers),
                delivered=False,
                digest_hash=digest_hash,
                source_errors=tuple(source_errors),
                triage_decision=triage_decision,
            )
        finally:
            lock.release()

    def _mark_triggered_reminders(
        self,
        route_id: str,
        triggered_reminders: list[tuple[str, str, list[int]]],
    ) -> None:
        for source, item_id, offsets in triggered_reminders:
            for offset in offsets:
                self._store.mark_item_reminded_offset(route_id, source, item_id, offset)

    def _deliver_with_error(self, session_key: str, payload: str) -> tuple[bool, str]:
        if self._delivery_adapter is None:
            return False, "No delivery adapter configured"
        try:
            ok = bool(self._delivery_adapter.deliver(session_key, payload))
        except Exception as exc:
            detail = " ".join(str(exc).split()).strip()[:300]
            return False, f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
        return (True, "") if ok else (False, "Delivery adapter returned False")

    def _deliver(self, session_key: str, payload: str) -> bool:
        delivered, _ = self._deliver_with_error(session_key, payload)
        return delivered
