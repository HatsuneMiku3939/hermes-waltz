"""Five-stage deterministic wake pipeline orchestrator for the Waltz Kernel."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from waltz.kernel.ingestion import IngestStageResult, run_ingest_stage
from waltz.kernel.models import (
    RouteConfig,
    SourceError,
    TimerRecord,
    WakeResult,
)
from waltz.kernel.outbox_drain import _OutboxDrainMixin
from waltz.kernel.payload import (
    PayloadSynthesisInput,
    synthesize_payload,
    unpack_outbox_payload_data,
)
from waltz.kernel.ports import (
    Clock,
    DeliveryAdapter,
    FilterPort,
    SourceAdapter,
    SystemClock,
)
from waltz.kernel.schedule import parse_hhmm
from waltz.kernel.store import (
    WaltzStore,
    format_utc_timestamp,
    resolve_followup_item_link,
)
from waltz.kernel.triage import TriageStageOutcome, run_triage_stage
from waltz.kernel.wake_trace import mark_triggered_reminders, record_wake_outcome

logger = logging.getLogger(__name__)


class WaltzKernel(_OutboxDrainMixin):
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
            unpack_outbox_payload_data(data)
        )

        injected_auto_actions: list[dict[str, str]] = []
        payload, _summary = synthesize_payload(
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
            store=self._store,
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
            return self._run_wake_locked(
                route_id,
                trigger=trigger,
                force_brief=force_brief,
                seed=seed,
            )
        finally:
            lock.release()

    def _run_wake_locked(
        self,
        route_id: str,
        *,
        trigger: str,
        force_brief: bool,
        seed: bool,
    ) -> WakeResult:
        route = self._store.get_route(route_id)
        if route is None:
            raise KeyError(f"Unknown route: {route_id}")

        started_dt = self._now_utc()
        started_iso = format_utc_timestamp(started_dt)

        if not seed and trigger == "outbox_retry":
            return self._handle_outbox_retry_only_wake(route, started_dt, started_iso)

        drained_outbox: list[WakeResult] = (
            []
            if seed
            else self._drain_pending_outbox_locked(
                route,
                started_dt,
                ignore_backoff=(trigger == "manual"),
            )
        )

        # Stage 2: Ingest & Diff (error-isolated sources)
        adapters = tuple(self._sources_by_route.get(route_id, ()))
        due_timers = [] if seed else self._store.get_due_timers(route_id, started_dt)
        ingest = run_ingest_stage(
            self._store,
            route,
            adapters,
            started_dt=started_dt,
            started_iso=started_iso,
            seed=seed,
            due_timers=due_timers,
        )

        # Stage 3: Quiet Gate & Two-Stage Triage Filter
        if seed:
            return self._finalize_seed_wake(
                route,
                ingest,
                trigger=trigger,
                started_dt=started_dt,
                started_iso=started_iso,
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
        if not ingest.changed_items and not ingest.due_timers and not effective_force_brief:
            return self._finalize_silent_wake(
                route_id,
                trigger=trigger,
                started_iso=started_iso,
                drained_outbox=drained_outbox,
                source_errors=ingest.source_errors,
                trace=ingest.trace,
            )

        triage_outcome = run_triage_stage(
            self._store,
            self._filter_port,
            route,
            ingest,
            trigger=trigger,
            started_dt=started_dt,
            effective_force_brief=effective_force_brief,
        )
        early_triage = self._finalize_triage_outcome(
            route_id,
            ingest,
            triage_outcome,
            trigger=trigger,
            started_iso=started_iso,
        )
        if early_triage is not None:
            return early_triage
        triage_decision = triage_outcome.decision

        # Re-fetch route before Stage 4/5 in case a concurrent re-bind or delete occurred.
        latest_route = self._store.get_route(route_id)
        if latest_route is None:
            return WakeResult(
                route_id=route_id,
                trigger=trigger,
                decision="ROUTE_DELETED",
                changed_events=len(ingest.changed_items),
                due_timers=len(ingest.due_timers),
                delivered=False,
                source_errors=tuple(ingest.source_errors),
                triage_decision=triage_decision,
            )

        # Stages 4 & 5: Synthesize -> Enqueue Outbox -> Emit -> Commit / Schedule Retry
        return self._execute_delivery_stage(
            latest_route,
            ingest,
            trigger=trigger,
            started_dt=started_dt,
            started_iso=started_iso,
            local_date=local_date,
            effective_force_brief=effective_force_brief,
            triage_decision=triage_decision,
        )

    def _finalize_triage_outcome(
        self,
        route_id: str,
        ingest: IngestStageResult,
        outcome: TriageStageOutcome,
        *,
        trigger: str,
        started_iso: str,
    ) -> WakeResult | None:
        if outcome.status == "error":
            return record_wake_outcome(
                self._store,
                route_id,
                trigger=trigger,
                started_iso=started_iso,
                finished_iso=format_utc_timestamp(self._now_utc()),
                decision="TRIAGE_ERROR",
                changed_events=len(ingest.changed_items),
                due_timers=len(ingest.due_timers),
                delivered=False,
                source_errors=ingest.source_errors,
                trace=ingest.trace,
            )
        if outcome.status == "silent":
            mark_triggered_reminders(self._store, route_id, ingest.triggered_reminders)
            return record_wake_outcome(
                self._store,
                route_id,
                trigger=trigger,
                started_iso=started_iso,
                finished_iso=format_utc_timestamp(self._now_utc()),
                decision="TRIAGED_SILENT",
                changed_events=len(ingest.changed_items),
                due_timers=len(ingest.due_timers),
                delivered=False,
                source_errors=ingest.source_errors,
                trace=ingest.trace,
                triage_decision=outcome.decision,
            )
        return None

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
        return record_wake_outcome(
            self._store,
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
        ingest: IngestStageResult,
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
                target_hour, target_minute = parse_hhmm(route.daily_brief_time)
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
        return record_wake_outcome(
            self._store,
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
