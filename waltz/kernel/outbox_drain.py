"""Stateful outbox delivery collaborator, retry scheduling, and dynamic payload rendering."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from waltz.kernel.briefing import (
    build_daily_brief_context,
    summarize_brief_context_counts,
)
from waltz.kernel.ingestion import IngestStageResult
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
    build_compact_wake_trigger,
    build_outbox_payload_data,
    compute_digest_hash,
    synthesize_payload,
    unpack_outbox_payload_data,
)
from waltz.kernel.ports import Clock, DeliveryAdapter, SourceAdapter
from waltz.kernel.store import WaltzStore, format_utc_timestamp, parse_utc_timestamp
from waltz.kernel.wake_trace import (
    build_outbox_drain_trace,
    mark_triggered_reminders,
    record_wake_outcome,
)

_MAX_PAYLOAD_PREVIEW_CHARS = 600


def compute_outbox_retry_schedule(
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


@dataclass(frozen=True)
class _StoredOutboxEnvelope:
    orig_trigger: str
    orig_started_iso: str
    daily_brief_date: str | None
    orig_is_brief: bool
    orig_brief_context: dict[str, Any] | None
    changed_items: list[InboxItem]
    due_timers: list[TimerRecord]
    source_errors: list[SourceError]
    triage_decision: TriageDecision | None
    triggered_reminders: list[tuple[str, str, list[int]]]


def _unpack_stored_outbox_envelope(
    record: OutboxRecord,
    *,
    fallback_started_iso: str = "",
) -> _StoredOutboxEnvelope:
    data = record.payload_data
    orig_trigger = str(data.get("trigger") or "poll")
    orig_started_iso = str(data.get("started_iso") or record.created_at or fallback_started_iso)
    raw_brief_date = data.get("daily_brief_date")
    daily_brief_date = raw_brief_date if isinstance(raw_brief_date, str) else None
    raw_is_brief = data.get("is_brief")
    orig_is_brief = (
        raw_is_brief if isinstance(raw_is_brief, bool) else (orig_trigger == "daily_brief")
    )
    raw_brief_context = data.get("brief_context")
    orig_brief_context = raw_brief_context if isinstance(raw_brief_context, dict) else None
    changed_items, due_timers, source_errors, triage_decision, triggered_reminders = (
        unpack_outbox_payload_data(data)
    )
    return _StoredOutboxEnvelope(
        orig_trigger=orig_trigger,
        orig_started_iso=orig_started_iso,
        daily_brief_date=daily_brief_date,
        orig_is_brief=orig_is_brief,
        orig_brief_context=orig_brief_context,
        changed_items=changed_items,
        due_timers=due_timers,
        source_errors=source_errors,
        triage_decision=triage_decision,
        triggered_reminders=triggered_reminders,
    )


@dataclass(frozen=True)
class _DeliveryAttemptContext:
    run_trigger: str
    pointer_trigger: str
    started_iso: str
    is_retry: bool
    daily_brief_date: str | None
    payload: str
    brief_context: dict[str, Any] | None
    changed_items: list[InboxItem]
    due_timers: list[TimerRecord]
    source_errors: list[SourceError]
    triggered_reminders: list[tuple[str, str, list[int]]]
    triage_decision: TriageDecision | None
    injected_auto_actions: list[dict[str, str]]
    selection_counts: dict[str, int]
    triage_mode: str
    base_trace: dict[str, Any] | None = None


class OutboxDeliverer:
    """Encapsulates durable outbox emission, backoff retries, expiry, and lazy payload rendering."""

    def __init__(
        self,
        store: WaltzStore,
        *,
        delivery_adapter: DeliveryAdapter | None,
        clock: Clock,
    ) -> None:
        self._store = store
        self._delivery_adapter = delivery_adapter
        self._clock = clock

    def _now_utc(self) -> datetime:
        current = self._clock.now_utc()
        if current.tzinfo is None:
            return current.replace(tzinfo=UTC)
        return current.astimezone(UTC)

    def _deliver_with_error(self, session_key: str, payload: str) -> tuple[bool, str]:
        if self._delivery_adapter is None:
            return False, "No delivery adapter configured"
        try:
            ok = bool(self._delivery_adapter.deliver(session_key, payload))
        except Exception as exc:
            detail = " ".join(str(exc).split()).strip()[:300]
            return False, f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
        return (True, "") if ok else (False, "Delivery adapter returned False")

    def _attempt_outbox_delivery(
        self,
        route: RouteConfig,
        record: OutboxRecord,
        ctx: _DeliveryAttemptContext,
    ) -> WakeResult:
        route_id = route.route_id
        trigger_text = build_compact_wake_trigger(
            route_id=route_id,
            trigger=ctx.pointer_trigger,
            outbox_id=record.id,
            urgency=ctx.triage_decision.urgency if ctx.triage_decision is not None else None,
            is_retry=ctx.is_retry,
        )
        delivered, last_error = self._deliver_with_error(route.session_key, trigger_text)
        finished_dt = self._now_utc()
        finished_iso = format_utc_timestamp(finished_dt)
        timer_ids = [timer.id for timer in ctx.due_timers]

        delivery_fields: dict[str, Any] = {
            "attempted": True,
            "delivered": delivered,
            "digest_hash": record.digest_hash,
            "payload_preview": ctx.payload[:_MAX_PAYLOAD_PREVIEW_CHARS],
            "injected_auto_actions": ctx.injected_auto_actions,
            "selected_event_count": ctx.selection_counts.get(
                "selected_event_count", len(ctx.changed_items)
            ),
            "unselected_event_count": ctx.selection_counts.get("unselected_event_count", 0),
            "outbox_id": record.id,
        }
        if ctx.brief_context is not None:
            delivery_fields["brief_context_counts"] = summarize_brief_context_counts(
                ctx.brief_context
            )

        if delivered:
            self._store.mark_outbox_sent(
                route_id,
                record.id,
                items=ctx.changed_items,
                timer_ids=timer_ids,
                now_iso=finished_iso,
                daily_brief_date=ctx.daily_brief_date,
            )
            mark_triggered_reminders(self._store, route_id, ctx.triggered_reminders)
            delivery_fields["outbox_status"] = "sent"
            delivery_fields["attempts"] = record.attempts + 1
            decision = "DELIVERED"
        else:
            next_attempts, next_retry_dt, exhausted = compute_outbox_retry_schedule(
                record, finished_dt
            )
            next_retry_iso = format_utc_timestamp(next_retry_dt)
            final_status = self._store.mark_outbox_retry(
                route_id,
                record.id,
                next_retry_at=next_retry_iso,
                last_error=last_error,
                now_iso=finished_iso,
                exhausted=exhausted,
                timer_ids=timer_ids,
            )
            decision = "OUTBOX_EXPIRED" if final_status == "expired" else "DELIVERY_FAILED"
            delivery_fields["outbox_status"] = final_status
            delivery_fields["attempts"] = next_attempts
            delivery_fields["last_error"] = last_error
            delivery_fields["next_retry_at"] = None if exhausted else next_retry_iso

        if ctx.base_trace is not None:
            ctx.base_trace["delivery"] = delivery_fields
            trace = ctx.base_trace
        else:
            trace = build_outbox_drain_trace(
                triage_mode=ctx.triage_mode,
                due_timers=ctx.due_timers,
                delivery_fields=delivery_fields,
            )

        return record_wake_outcome(
            self._store,
            route_id,
            trigger=ctx.run_trigger,
            started_iso=ctx.started_iso,
            finished_iso=finished_iso,
            decision=decision,
            changed_events=len(ctx.changed_items),
            due_timers=len(ctx.due_timers),
            delivered=delivered,
            source_errors=ctx.source_errors,
            trace=trace,
            digest_hash=record.digest_hash,
            triage_decision=ctx.triage_decision,
        )

    def _record_expired_outbox_record(
        self,
        route: RouteConfig,
        expired: OutboxRecord,
        *,
        now_iso: str,
        triage_mode: str,
    ) -> WakeResult:
        changed_items, due_timers, source_errors, triage_decision, _ = unpack_outbox_payload_data(
            expired.payload_data
        )
        expired_trace = build_outbox_drain_trace(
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
        return record_wake_outcome(
            self._store,
            route.route_id,
            trigger="outbox_retry",
            started_iso=now_iso,
            finished_iso=now_iso,
            decision="OUTBOX_EXPIRED",
            changed_events=len(changed_items),
            due_timers=len(due_timers),
            delivered=False,
            source_errors=source_errors,
            trace=expired_trace,
            digest_hash=expired.digest_hash,
            triage_decision=triage_decision,
        )

    def _deliver_due_outbox_record(
        self,
        route: RouteConfig,
        record: OutboxRecord,
        *,
        now_iso: str,
        triage_mode: str,
    ) -> WakeResult:
        env = _unpack_stored_outbox_envelope(record, fallback_started_iso=now_iso)
        injected_auto_actions: list[dict[str, str]] = []
        selection_counts: dict[str, int] = {}
        payload, _summary = synthesize_payload(
            PayloadSynthesisInput(
                route=route,
                trigger=env.orig_trigger,
                started_iso=env.orig_started_iso,
                changed_items=env.changed_items,
                due_timers=env.due_timers,
                source_errors=env.source_errors,
                triage_decision=env.triage_decision,
                digest_hash=record.digest_hash,
                is_brief=env.orig_is_brief,
                brief_context=env.orig_brief_context,
                is_retry=True,
            ),
            store=self._store,
            injected_auto_actions_out=injected_auto_actions,
            selection_counts_out=selection_counts,
        )
        attempt_started_iso = format_utc_timestamp(self._now_utc())
        return self._attempt_outbox_delivery(
            route,
            record,
            _DeliveryAttemptContext(
                run_trigger="outbox_retry",
                pointer_trigger=env.orig_trigger,
                started_iso=attempt_started_iso,
                is_retry=True,
                daily_brief_date=env.daily_brief_date,
                payload=payload,
                brief_context=env.orig_brief_context,
                changed_items=env.changed_items,
                due_timers=env.due_timers,
                source_errors=env.source_errors,
                triggered_reminders=env.triggered_reminders,
                triage_decision=env.triage_decision,
                injected_auto_actions=injected_auto_actions,
                selection_counts=selection_counts,
                triage_mode=triage_mode,
            ),
        )

    def drain_pending_locked(
        self,
        route: RouteConfig,
        now_dt: datetime,
        *,
        ignore_backoff: bool = False,
    ) -> list[WakeResult]:
        """Expire stale outbox rows and retry due pending deliveries (caller holds route lock)."""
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

    def handle_retry_only_wake(
        self,
        route: RouteConfig,
        *,
        started_dt: datetime,
        started_iso: str,
    ) -> WakeResult:
        """Execute an outbox_retry-only wake, returning the last drained outcome or SILENT."""
        drained = self.drain_pending_locked(route, started_dt)
        if drained:
            return drained[-1]
        finished_iso = format_utc_timestamp(self._now_utc())
        triage_mode = str(
            route.settings.get("triage_mode", DEFAULT_TRIAGE_MODE) or DEFAULT_TRIAGE_MODE
        )
        return record_wake_outcome(
            self._store,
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

    def _record_duplicate_digest(
        self,
        route_id: str,
        ingest: IngestStageResult,
        *,
        trigger: str,
        started_iso: str,
        digest_hash: str,
        triage_decision: TriageDecision | None,
    ) -> WakeResult:
        ingest.trace["delivery"]["digest_hash"] = digest_hash
        return record_wake_outcome(
            self._store,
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

    def _check_duplicate_digest(
        self,
        route_id: str,
        ingest: IngestStageResult,
        *,
        trigger: str,
        started_iso: str,
        digest_hash: str,
        triage_decision: TriageDecision | None,
    ) -> WakeResult | None:
        if not self._store.has_outbox_digest(route_id, digest_hash):
            return None
        if ingest.changed_items:
            self._store.mark_events_processed(route_id, ingest.changed_items)
        if (
            ingest.triggered_reminders
            and self._store.get_outbox_status(route_id, digest_hash) != "pending"
        ):
            mark_triggered_reminders(self._store, route_id, ingest.triggered_reminders)
        return self._record_duplicate_digest(
            route_id,
            ingest,
            trigger=trigger,
            started_iso=started_iso,
            digest_hash=digest_hash,
            triage_decision=triage_decision,
        )

    def execute_delivery_stage(
        self,
        route: RouteConfig,
        ingest: IngestStageResult,
        *,
        adapters: Sequence[SourceAdapter],
        trigger: str,
        started_dt: datetime,
        started_iso: str,
        local_date: str,
        effective_force_brief: bool,
        triage_decision: TriageDecision | None,
    ) -> WakeResult:
        """Execute Stage 4 synthesis/enqueue and Stage 5 emission/commit for a route wake."""
        route_id = route.route_id
        digest_hash = compute_digest_hash(
            route_id=route_id,
            trigger=trigger,
            effective_force_brief=effective_force_brief,
            local_date=local_date,
            changed_items=ingest.changed_items,
            due_timers=ingest.due_timers,
        )
        duplicate = self._check_duplicate_digest(
            route_id,
            ingest,
            trigger=trigger,
            started_iso=started_iso,
            digest_hash=digest_hash,
            triage_decision=triage_decision,
        )
        if duplicate is not None:
            return duplicate

        brief_context = (
            build_daily_brief_context(
                self._store,
                route,
                started_dt,
                polled_items=ingest.polled_items,
                source_errors=ingest.source_errors,
                poll_outcomes=ingest.poll_outcomes,
                configured_sources=adapters,
            )
            if effective_force_brief
            else None
        )
        injected_auto_actions: list[dict[str, str]] = []
        selection_counts: dict[str, int] = {}
        payload_spec = PayloadSynthesisInput(
            route=route,
            trigger=trigger,
            started_iso=started_iso,
            changed_items=ingest.changed_items,
            due_timers=ingest.due_timers,
            source_errors=ingest.source_errors,
            triage_decision=triage_decision,
            digest_hash=digest_hash,
            is_brief=effective_force_brief,
            brief_context=brief_context,
        )
        payload, summary = synthesize_payload(
            payload_spec,
            store=self._store,
            injected_auto_actions_out=injected_auto_actions,
            selection_counts_out=selection_counts,
        )
        daily_brief_date = local_date if trigger == "daily_brief" else None
        expires_dt = started_dt + timedelta(seconds=OUTBOX_DEFAULT_TTL_SEC)
        outbox_record = self._store.enqueue_outbox(
            route_id,
            digest_hash=digest_hash,
            summary=summary,
            payload_data=build_outbox_payload_data(
                payload_spec,
                local_date=local_date,
                daily_brief_date=daily_brief_date,
                triggered_reminders=ingest.triggered_reminders,
            ),
            now_iso=started_iso,
            expires_at=format_utc_timestamp(expires_dt),
            items=ingest.changed_items,
            timer_ids=[timer.id for timer in ingest.due_timers],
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

        triage_mode = str(
            route.settings.get("triage_mode", DEFAULT_TRIAGE_MODE) or DEFAULT_TRIAGE_MODE
        )
        return self._attempt_outbox_delivery(
            route,
            outbox_record,
            _DeliveryAttemptContext(
                run_trigger=trigger,
                pointer_trigger=trigger,
                started_iso=started_iso,
                is_retry=False,
                daily_brief_date=daily_brief_date,
                payload=payload,
                brief_context=brief_context,
                changed_items=ingest.changed_items,
                due_timers=ingest.due_timers,
                source_errors=ingest.source_errors,
                triggered_reminders=ingest.triggered_reminders,
                triage_decision=triage_decision,
                injected_auto_actions=injected_auto_actions,
                selection_counts=selection_counts,
                triage_mode=triage_mode,
                base_trace=ingest.trace,
            ),
        )

    def render_payload(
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

        env = _unpack_stored_outbox_envelope(record)
        injected_auto_actions: list[dict[str, str]] = []
        payload, _summary = synthesize_payload(
            PayloadSynthesisInput(
                route=route,
                trigger=env.orig_trigger,
                started_iso=env.orig_started_iso,
                changed_items=env.changed_items,
                due_timers=env.due_timers,
                source_errors=env.source_errors,
                triage_decision=env.triage_decision,
                digest_hash=record.digest_hash,
                is_brief=env.orig_is_brief,
                brief_context=env.orig_brief_context,
                is_retry=(record.attempts > 1),
            ),
            store=self._store,
            injected_auto_actions_out=injected_auto_actions,
        )
        return {
            "ok": True,
            "outbox_id": record.id,
            "route_id": record.route_id,
            "trigger": env.orig_trigger,
            "digest_hash": record.digest_hash,
            "status": record.status,
            "created_at": record.created_at,
            "sent_at": record.updated_at if record.status == "sent" else None,
            "injected_auto_actions": injected_auto_actions,
            "payload": payload,
        }
