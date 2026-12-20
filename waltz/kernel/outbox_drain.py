"""Pending outbox drain loop, single-record retry/expiry handling, and trace assembly."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from waltz.kernel.briefing import _summarize_brief_context_counts
from waltz.kernel.ingestion import _SourcePollOutcome
from waltz.kernel.models import (
    DEFAULT_TRIAGE_MODE,
    OUTBOX_DEFAULT_TTL_SEC,
    OUTBOX_INITIAL_BACKOFF_SEC,
    OUTBOX_MAX_ATTEMPTS,
    OUTBOX_MAX_BACKOFF_SEC,
    InboxItem,
    OutboxRecord,
    RouteConfig,
    SourceError,
    TimerRecord,
    TriageDecision,
    WakeResult,
)
from waltz.kernel.payload import (
    PayloadSynthesisInput,
    _build_outbox_payload_data,
    _summarize_trace_timer,
    _unpack_outbox_payload_data,
)
from waltz.kernel.store import WaltzStore, format_utc_timestamp, parse_utc_timestamp

if TYPE_CHECKING:
    from waltz.kernel.wake_stages import _IngestStageResult

_MAX_PAYLOAD_PREVIEW_CHARS = 600


def _build_outbox_drain_trace(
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
        "delivery": delivery_fields,
    }


def _compute_outbox_retry_schedule(
    record: OutboxRecord,
    attempt_finished_dt: datetime,
) -> tuple[int, datetime, bool]:
    """Return (next_attempts, next_retry_dt, exhausted) for a failed delivery attempt."""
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
    return next_attempts, next_retry_dt, exhausted


class _OutboxDrainMixin:
    _store: WaltzStore

    if TYPE_CHECKING:

        def _now_utc(self) -> datetime: ...
        def _build_daily_brief_context(
            self,
            route: RouteConfig,
            started_dt: datetime,
            polled_items: list[InboxItem],
            source_errors: list[SourceError],
            poll_outcomes: list[_SourcePollOutcome] | None = None,
        ) -> dict[str, Any]: ...
        @staticmethod
        def _compute_digest_hash(
            *,
            route_id: str,
            trigger: str,
            effective_force_brief: bool,
            local_date: str,
            changed_items: list[InboxItem],
            due_timers: list[TimerRecord],
        ) -> str: ...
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
        ) -> WakeResult: ...
        def _synthesize_payload(
            self,
            spec: PayloadSynthesisInput,
            *,
            injected_auto_actions_out: list[dict[str, str]] | None = None,
            selection_counts_out: dict[str, int] | None = None,
        ) -> tuple[str, str]: ...
        @staticmethod
        def _build_compact_wake_trigger(
            *,
            route_id: str,
            trigger: str,
            outbox_id: int,
            urgency: str | None = None,
            is_retry: bool = False,
        ) -> str: ...
        def _deliver_with_error(self, session_key: str, payload: str) -> tuple[bool, str]: ...
        def _mark_triggered_reminders(
            self,
            route_id: str,
            triggered_reminders: list[tuple[str, str, list[int]]],
        ) -> None: ...

    def _record_outbox_drain_outcome(
        self,
        route_id: str,
        *,
        started_at: str,
        finished_at: str,
        decision: str,
        delivered: bool,
        digest_hash: str,
        changed_items: list[InboxItem],
        due_timers: list[TimerRecord],
        source_errors: list[SourceError],
        triage_decision: TriageDecision | None,
        trace: dict[str, Any],
    ) -> WakeResult:
        self._store.record_run(
            route_id,
            trigger="outbox_retry",
            started_at=started_at,
            finished_at=finished_at,
            changed_events=len(changed_items),
            due_timers=len(due_timers),
            decision=decision,
            source_errors=source_errors,
            trace=trace,
        )
        return WakeResult(
            route_id=route_id,
            trigger="outbox_retry",
            decision=decision,
            changed_events=len(changed_items),
            due_timers=len(due_timers),
            delivered=delivered,
            digest_hash=digest_hash,
            source_errors=tuple(source_errors),
            triage_decision=triage_decision,
        )

    def _record_expired_outbox_record(
        self,
        route: RouteConfig,
        expired: OutboxRecord,
        *,
        now_iso: str,
        triage_mode: str,
    ) -> WakeResult:
        changed_items, due_timers, source_errors, triage_decision, _ = _unpack_outbox_payload_data(
            expired.payload_data
        )
        expired_trace = _build_outbox_drain_trace(
            triage_mode=triage_mode,
            due_timers=due_timers,
            delivery_fields={
                "attempted": False,
                "delivered": False,
                "digest_hash": expired.digest_hash,
                "payload_preview": None,
                "injected_auto_actions": [],
                "outbox_id": expired.id,
                "outbox_status": "expired",
                "attempts": expired.attempts,
            },
        )
        return self._record_outbox_drain_outcome(
            route.route_id,
            started_at=now_iso,
            finished_at=now_iso,
            decision="OUTBOX_EXPIRED",
            delivered=False,
            digest_hash=expired.digest_hash,
            changed_items=changed_items,
            due_timers=due_timers,
            source_errors=source_errors,
            triage_decision=triage_decision,
            trace=expired_trace,
        )

    def _deliver_due_outbox_record(
        self,
        route: RouteConfig,
        record: OutboxRecord,
        *,
        now_iso: str,
        triage_mode: str,
    ) -> WakeResult:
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
        brief_counts_extra: dict[str, Any] = (
            {"brief_context_counts": _summarize_brief_context_counts(orig_brief_context)}
            if orig_brief_context is not None
            else {}
        )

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
            sent_trace = _build_outbox_drain_trace(
                triage_mode=triage_mode,
                due_timers=due_timers,
                delivery_fields={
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
                    **brief_counts_extra,
                },
            )
            return self._record_outbox_drain_outcome(
                route.route_id,
                started_at=attempt_started_iso,
                finished_at=attempt_finished_iso,
                decision="DELIVERED",
                delivered=True,
                digest_hash=record.digest_hash,
                changed_items=changed_items,
                due_timers=due_timers,
                source_errors=source_errors,
                triage_decision=triage_decision,
                trace=sent_trace,
            )

        return self._record_failed_outbox_delivery(
            route.route_id,
            record,
            attempt_started_iso=attempt_started_iso,
            attempt_finished_dt=attempt_finished_dt,
            attempt_finished_iso=attempt_finished_iso,
            last_error=last_error,
            payload=payload,
            triage_mode=triage_mode,
            changed_items=changed_items,
            due_timers=due_timers,
            timer_ids=timer_ids,
            source_errors=source_errors,
            triage_decision=triage_decision,
            injected_auto_actions=injected_auto_actions,
            brief_counts_extra=brief_counts_extra,
        )

    def _record_failed_outbox_delivery(
        self,
        route_id: str,
        record: OutboxRecord,
        *,
        attempt_started_iso: str,
        attempt_finished_dt: datetime,
        attempt_finished_iso: str,
        last_error: str,
        payload: str,
        triage_mode: str,
        changed_items: list[InboxItem],
        due_timers: list[TimerRecord],
        timer_ids: list[str],
        source_errors: list[SourceError],
        triage_decision: TriageDecision | None,
        injected_auto_actions: list[dict[str, str]],
        brief_counts_extra: dict[str, Any],
    ) -> WakeResult:
        next_attempts, next_retry_dt, exhausted = _compute_outbox_retry_schedule(
            record, attempt_finished_dt
        )
        next_retry_iso = format_utc_timestamp(next_retry_dt)
        final_status = self._store.mark_outbox_retry(
            route_id,
            record.id,
            next_retry_at=next_retry_iso,
            last_error=last_error,
            now_iso=attempt_finished_iso,
            exhausted=exhausted,
            timer_ids=timer_ids,
        )
        decision = "OUTBOX_EXPIRED" if final_status == "expired" else "DELIVERY_FAILED"
        retry_trace = _build_outbox_drain_trace(
            triage_mode=triage_mode,
            due_timers=due_timers,
            delivery_fields={
                "attempted": True,
                "delivered": False,
                "digest_hash": record.digest_hash,
                "payload_preview": payload[:_MAX_PAYLOAD_PREVIEW_CHARS],
                "injected_auto_actions": injected_auto_actions,
                "outbox_id": record.id,
                "outbox_status": final_status,
                "attempts": next_attempts,
                "last_error": last_error,
                "next_retry_at": None if exhausted else next_retry_iso,
                **brief_counts_extra,
            },
        )
        return self._record_outbox_drain_outcome(
            route_id,
            started_at=attempt_started_iso,
            finished_at=attempt_finished_iso,
            decision=decision,
            delivered=False,
            digest_hash=record.digest_hash,
            changed_items=changed_items,
            due_timers=due_timers,
            source_errors=source_errors,
            triage_decision=triage_decision,
            trace=retry_trace,
        )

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

        for expired in self._store.expire_stale_outbox(route.route_id, now_dt, now_iso):
            results.append(
                self._record_expired_outbox_record(
                    route, expired, now_iso=now_iso, triage_mode=triage_mode
                )
            )

        for record in self._store.get_due_pending_outbox(
            route.route_id,
            now_dt,
            ignore_backoff=ignore_backoff,
        ):
            results.append(
                self._deliver_due_outbox_record(
                    route, record, now_iso=now_iso, triage_mode=triage_mode
                )
            )

        return results

    def _handle_outbox_retry_only_wake(
        self,
        route: RouteConfig,
        started_dt: datetime,
        started_iso: str,
    ) -> WakeResult:
        drained = self._drain_pending_outbox_locked(route, started_dt)
        if drained:
            return drained[-1]
        finished_iso = format_utc_timestamp(self._now_utc())
        triage_mode = str(
            route.settings.get("triage_mode", DEFAULT_TRIAGE_MODE) or DEFAULT_TRIAGE_MODE
        )
        return self._record_wake_outcome(
            route.route_id,
            trigger="outbox_retry",
            started_iso=started_iso,
            finished_iso=finished_iso,
            decision="SILENT",
            changed_events=0,
            due_timers=0,
            delivered=False,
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

    def _deliver_enqueued_outbox_record(
        self,
        route: RouteConfig,
        outbox_record: OutboxRecord,
        ingest: _IngestStageResult,
        *,
        trigger: str,
        started_iso: str,
        expires_dt: datetime,
        daily_brief_date: str | None,
        digest_hash: str,
        payload: str,
        brief_context: dict[str, Any] | None,
        injected_auto_actions: list[dict[str, str]],
        selection_counts: dict[str, int],
        timer_ids: list[str],
        triage_decision: TriageDecision | None,
    ) -> WakeResult:
        route_id = route.route_id
        changed_items = ingest.changed_items
        due_timers = ingest.due_timers
        source_errors = ingest.source_errors
        triggered_reminders = ingest.triggered_reminders
        trace = ingest.trace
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
            return self._record_wake_outcome(
                route_id,
                trigger=trigger,
                started_iso=started_iso,
                finished_iso=finished_iso,
                decision="DELIVERED",
                changed_events=len(changed_items),
                due_timers=len(due_timers),
                delivered=True,
                source_errors=source_errors,
                trace=trace,
                digest_hash=digest_hash,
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
        return self._record_wake_outcome(
            route_id,
            trigger=trigger,
            started_iso=started_iso,
            finished_iso=finished_iso,
            decision=decision,
            changed_events=len(changed_items),
            due_timers=len(due_timers),
            delivered=False,
            source_errors=source_errors,
            trace=trace,
            digest_hash=digest_hash,
            triage_decision=triage_decision,
        )

    def _record_duplicate_digest(
        self,
        route_id: str,
        ingest: _IngestStageResult,
        *,
        trigger: str,
        started_iso: str,
        digest_hash: str,
        triage_decision: TriageDecision | None,
    ) -> WakeResult:
        ingest.trace["delivery"]["digest_hash"] = digest_hash
        return self._record_wake_outcome(
            route_id,
            trigger=trigger,
            started_iso=started_iso,
            finished_iso=format_utc_timestamp(self._now_utc()),
            decision="SILENT_DUPLICATE_DIGEST",
            changed_events=len(ingest.changed_items),
            due_timers=len(ingest.due_timers),
            delivered=False,
            source_errors=ingest.source_errors,
            trace=ingest.trace,
            digest_hash=digest_hash,
            triage_decision=triage_decision,
        )

    def _execute_delivery_stage(
        self,
        route: RouteConfig,
        ingest: _IngestStageResult,
        *,
        trigger: str,
        started_dt: datetime,
        started_iso: str,
        local_date: str,
        effective_force_brief: bool,
        triage_decision: TriageDecision | None,
    ) -> WakeResult:
        route_id = route.route_id
        changed_items, due_timers, source_errors, triggered_reminders = (
            ingest.changed_items,
            ingest.due_timers,
            ingest.source_errors,
            ingest.triggered_reminders,
        )
        digest_hash = self._compute_digest_hash(
            route_id=route_id,
            trigger=trigger,
            effective_force_brief=effective_force_brief,
            local_date=local_date,
            changed_items=changed_items,
            due_timers=due_timers,
        )
        if self._store.has_outbox_digest(route_id, digest_hash):
            if changed_items:
                self._store.mark_events_processed(route_id, changed_items)
            if (
                triggered_reminders
                and self._store.get_outbox_status(route_id, digest_hash) != "pending"
            ):
                self._mark_triggered_reminders(route_id, triggered_reminders)
            return self._record_duplicate_digest(
                route_id,
                ingest,
                trigger=trigger,
                started_iso=started_iso,
                digest_hash=digest_hash,
                triage_decision=triage_decision,
            )

        is_brief = effective_force_brief
        brief_context = (
            self._build_daily_brief_context(
                route,
                started_dt,
                ingest.polled_items,
                source_errors,
                poll_outcomes=ingest.poll_outcomes,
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
            return self._record_duplicate_digest(
                route_id,
                ingest,
                trigger=trigger,
                started_iso=started_iso,
                digest_hash=digest_hash,
                triage_decision=triage_decision,
            )

        return self._deliver_enqueued_outbox_record(
            route,
            outbox_record,
            ingest,
            trigger=trigger,
            started_iso=started_iso,
            expires_dt=expires_dt,
            daily_brief_date=daily_brief_date,
            digest_hash=digest_hash,
            payload=payload,
            brief_context=brief_context,
            injected_auto_actions=injected_auto_actions,
            selection_counts=selection_counts,
            timer_ids=timer_ids,
            triage_decision=triage_decision,
        )
