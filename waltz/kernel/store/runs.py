"""Run history, triage results ledger, route status, summary stats, and pruning."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from waltz.kernel.models import SourceError, TriageDecision, normalize_remind_before_map
from waltz.kernel.store.schema import parse_utc_timestamp

if TYPE_CHECKING:
    from waltz.kernel.models import TimerRecord

_SILENT_DECISIONS = frozenset({"SILENT", "TRIAGED_SILENT", "SILENT_DUPLICATE_DIGEST"})
_ERROR_DECISIONS = frozenset({"DELIVERY_FAILED", "TRIAGE_ERROR", "OUTBOX_EXPIRED"})
_PRUNE_DELETE_BATCH_SIZE = 500


class _RunsStoreMixin:
    _conn: sqlite3.Connection
    _lock: threading.RLock

    if TYPE_CHECKING:

        @staticmethod
        def _parse_trace_json(raw: Any) -> dict[str, Any]: ...
        def get_route_meta(self, route_id: str) -> dict[str, Any] | None: ...
        def list_timers(self, route_id: str, *, status: str | None = None) -> list[TimerRecord]: ...
        def get_source_states(self, route_id: str) -> dict[str, dict[str, Any]]: ...
        def get_delivery_health(
            self,
            route_id: str,
            *,
            pending_outbox_count: int | None = None,
        ) -> dict[str, Any]: ...

    def record_run(
        self,
        route_id: str,
        *,
        trigger: str,
        started_at: str,
        finished_at: str,
        changed_events: int,
        due_timers: int,
        decision: str,
        source_errors: list[SourceError] | tuple[SourceError, ...],
        trace: dict[str, Any] | None = None,
    ) -> int:
        """Persist a wake run record and return its row ID."""
        errors_json = json.dumps(
            [{"source": err.source, "error": err.error} for err in source_errors]
        )
        trace_json = json.dumps(trace or {}, sort_keys=True, ensure_ascii=False, default=str)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                INSERT INTO runs (
                    route_id,
                    trigger,
                    started_at,
                    finished_at,
                    changed_events,
                    due_timers,
                    decision,
                    source_errors_json,
                    trace_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    route_id,
                    trigger,
                    started_at,
                    finished_at,
                    changed_events,
                    due_timers,
                    decision,
                    errors_json,
                    trace_json,
                ),
            )
        return int(cursor.lastrowid or 0)

    def save_triage_result(
        self,
        token: str,
        route_id: str,
        mode: str,
        decision: TriageDecision,
        created_at: str,
    ) -> None:
        """Persist a triage decision keyed by its per-invocation token."""
        selected_json = json.dumps(list(decision.selected_item_ids), ensure_ascii=False)
        remind_before_json = json.dumps(
            normalize_remind_before_map(decision.remind_before),
            sort_keys=True,
            ensure_ascii=False,
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO triage_results (
                    token,
                    route_id,
                    mode,
                    notify,
                    urgency,
                    reason,
                    brief_hint,
                    selected_item_ids_json,
                    remind_before_json,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token,
                    route_id,
                    mode,
                    1 if decision.should_notify else 0,
                    decision.urgency,
                    decision.reason,
                    decision.brief_hint,
                    selected_json,
                    remind_before_json,
                    created_at,
                ),
            )

    def get_triage_result(self, token: str) -> TriageDecision | None:
        """Return the stored TriageDecision for token, or None if not found."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    notify,
                    urgency,
                    reason,
                    brief_hint,
                    selected_item_ids_json,
                    remind_before_json
                FROM triage_results
                WHERE token = ?
                """,
                (token,),
            ).fetchone()
        if row is None:
            return None
        try:
            raw_selected = json.loads(row["selected_item_ids_json"])
        except (ValueError, TypeError):
            raw_selected = []
        selected_ids = (
            tuple(item_id for item_id in raw_selected if isinstance(item_id, str))
            if isinstance(raw_selected, list)
            else ()
        )
        try:
            raw_remind_before = json.loads(row["remind_before_json"])
        except (ValueError, TypeError):
            raw_remind_before = {}
        remind_before = normalize_remind_before_map(raw_remind_before)
        return TriageDecision(
            should_notify=bool(row["notify"]),
            urgency=str(row["urgency"]),
            reason=str(row["reason"]),
            brief_hint=str(row["brief_hint"] or ""),
            selected_item_ids=selected_ids,
            remind_before=remind_before,
        )

    def get_run_detail(self, route_id: str, run_id: int) -> dict[str, Any] | None:
        """Return full details including parsed trace for a single wake run."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM runs
                WHERE route_id = ? AND id = ?
                """,
                (route_id, run_id),
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "route_id": row["route_id"],
            "trigger": row["trigger"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "changed_events": row["changed_events"],
            "due_timers": row["due_timers"],
            "decision": row["decision"],
            "source_errors": json.loads(row["source_errors_json"]),
            "trace": self._parse_trace_json(row["trace_json"]),
        }

    def get_last_run_at(
        self,
        route_id: str,
        *,
        triggers: tuple[str, ...] | None = None,
    ) -> datetime | None:
        """Return the finished_at UTC datetime of the latest run for route_id."""
        with self._lock:
            if triggers:
                placeholders = ", ".join("?" for _ in triggers)
                row = self._conn.execute(
                    f"""
                    SELECT finished_at FROM runs
                    WHERE route_id = ? AND trigger IN ({placeholders})
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (route_id, *triggers),
                ).fetchone()
            else:
                row = self._conn.execute(
                    """
                    SELECT finished_at FROM runs
                    WHERE route_id = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (route_id,),
                ).fetchone()
        if row is None:
            return None
        return parse_utc_timestamp(row["finished_at"])

    def list_runs(
        self,
        route_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Return a paginated slice of runs (newest first) and total run count for route_id."""
        with self._lock:
            count_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM runs WHERE route_id = ?",
                (route_id,),
            ).fetchone()
            total = int(count_row["cnt"]) if count_row else 0
            run_rows = self._conn.execute(
                """
                SELECT * FROM runs
                WHERE route_id = ?
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (route_id, limit, offset),
            ).fetchall()

        return [self._row_to_run_summary(row) for row in run_rows], total

    def route_status(self, route_id: str, *, recent_runs_limit: int = 10) -> dict[str, Any]:
        """Return durable status for a route: config, active timers, recent runs, and errors."""
        meta = self.get_route_meta(route_id)
        if meta is None:
            raise KeyError(f"Unknown route: {route_id}")

        active_timers = self.list_timers(route_id, status="pending")
        with self._lock:
            recent_runs, total_runs = self.list_runs(route_id, limit=recent_runs_limit, offset=0)
            event_count_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM inbox_events WHERE route_id = ?",
                (route_id,),
            ).fetchone()
            outbox_count_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM outbox WHERE route_id = ? AND status = 'pending'",
                (route_id,),
            ).fetchone()

        latest_errors = recent_runs[0]["source_errors"] if recent_runs else []
        pending_outbox_count = int(outbox_count_row["cnt"]) if outbox_count_row else 0

        return {
            "route": meta,
            "active_timers": [
                {
                    "id": timer.id,
                    "route_id": timer.route_id,
                    "kind": timer.kind,
                    "due_at": timer.due_at,
                    "title": timer.title,
                    "payload": timer.payload,
                    "status": timer.status,
                    "created_at": timer.created_at,
                    "completed_at": timer.completed_at,
                    "item_source": timer.item_source,
                    "item_id": timer.item_id,
                    "item_snapshot": timer.item_snapshot,
                }
                for timer in active_timers
            ],
            "recent_runs": recent_runs,
            "total_runs": total_runs,
            "source_errors": latest_errors,
            "source_states": self.get_source_states(route_id),
            "tracked_events_count": int(event_count_row["cnt"]) if event_count_row else 0,
            "pending_outbox_count": pending_outbox_count,
            "delivery_health": self.get_delivery_health(
                route_id,
                pending_outbox_count=pending_outbox_count,
            ),
            "summary_stats": self.route_summary_stats(route_id),
        }

    def prune_history(
        self,
        *,
        retention_days: int,
        now_utc: datetime | None = None,
    ) -> dict[str, int]:
        """Delete aged runs, triage_results, and terminal outbox rows older than retention_days.

        Preserves routes, inbox_events, source_state, timers, and pending outbox rows.
        When retention_days <= 0, returns zero counts without modifying any rows.
        """
        if isinstance(retention_days, bool) or retention_days <= 0:
            return {"runs": 0, "triage_results": 0, "outbox": 0}

        now_dt = (
            datetime.now(UTC)
            if now_utc is None
            else (
                now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
            )
        )
        cutoff = now_dt - timedelta(days=int(retention_days))

        def _is_before_cutoff(raw_ts: Any) -> bool:
            if not isinstance(raw_ts, str) or not raw_ts.strip():
                return False
            try:
                return parse_utc_timestamp(raw_ts.strip()) < cutoff
            except ValueError:
                return False

        deleted_runs = 0
        deleted_triage = 0
        deleted_outbox = 0

        with self._lock, self._conn:
            run_ids = [
                int(row["id"])
                for row in self._conn.execute("SELECT id, started_at FROM runs").fetchall()
                if _is_before_cutoff(row["started_at"])
            ]
            for i in range(0, len(run_ids), _PRUNE_DELETE_BATCH_SIZE):
                chunk = run_ids[i : i + _PRUNE_DELETE_BATCH_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                cursor = self._conn.execute(
                    f"DELETE FROM runs WHERE id IN ({placeholders})",
                    chunk,
                )
                deleted_runs += cursor.rowcount

            triage_tokens = [
                str(row["token"])
                for row in self._conn.execute(
                    "SELECT token, created_at FROM triage_results"
                ).fetchall()
                if _is_before_cutoff(row["created_at"])
            ]
            for i in range(0, len(triage_tokens), _PRUNE_DELETE_BATCH_SIZE):
                token_chunk = triage_tokens[i : i + _PRUNE_DELETE_BATCH_SIZE]
                placeholders = ", ".join("?" for _ in token_chunk)
                cursor = self._conn.execute(
                    f"DELETE FROM triage_results WHERE token IN ({placeholders})",
                    token_chunk,
                )
                deleted_triage += cursor.rowcount

            outbox_ids = [
                int(row["id"])
                for row in self._conn.execute(
                    """
                    SELECT id, updated_at, created_at
                    FROM outbox
                    WHERE status IN ('sent', 'expired')
                    """
                ).fetchall()
                if _is_before_cutoff(row["updated_at"] or row["created_at"])
            ]
            for i in range(0, len(outbox_ids), _PRUNE_DELETE_BATCH_SIZE):
                chunk = outbox_ids[i : i + _PRUNE_DELETE_BATCH_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                cursor = self._conn.execute(
                    f"""
                    DELETE FROM outbox
                    WHERE status IN ('sent', 'expired') AND id IN ({placeholders})
                    """,
                    chunk,
                )
                deleted_outbox += cursor.rowcount

        return {
            "runs": deleted_runs,
            "triage_results": deleted_triage,
            "outbox": deleted_outbox,
        }

    def route_summary_stats(
        self,
        route_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> dict[str, dict[str, int]]:
        """Compute 24h and 7d run summary statistics and current pending outbox count for route_id."""
        now_dt = (
            datetime.now(UTC)
            if now_utc is None
            else (
                now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
            )
        )
        cutoff_24h = now_dt - timedelta(hours=24)
        cutoff_7d = now_dt - timedelta(days=7)

        with self._lock:
            run_rows = self._conn.execute(
                """
                SELECT started_at, decision, source_errors_json
                FROM runs
                WHERE route_id = ?
                """,
                (route_id,),
            ).fetchall()
            outbox_count_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM outbox WHERE route_id = ? AND status = 'pending'",
                (route_id,),
            ).fetchone()

        pending_outbox = int(outbox_count_row["cnt"]) if outbox_count_row else 0

        def _empty_bucket() -> dict[str, int]:
            return {
                "total_runs": 0,
                "delivered": 0,
                "silent": 0,
                "errors": 0,
                "source_error_runs": 0,
                "pending_outbox": pending_outbox,
            }

        stats_24h = _empty_bucket()
        stats_7d = _empty_bucket()

        for row in run_rows:
            raw_started = row["started_at"]
            if not isinstance(raw_started, str) or not raw_started.strip():
                continue
            try:
                started_dt = parse_utc_timestamp(raw_started.strip())
            except ValueError:
                continue
            if started_dt < cutoff_7d:
                continue

            decision = str(row["decision"] or "")
            is_delivered = decision == "DELIVERED"
            is_silent = decision in _SILENT_DECISIONS
            is_error = decision in _ERROR_DECISIONS
            has_source_errors = False
            raw_errors = row["source_errors_json"]
            if isinstance(raw_errors, str) and raw_errors.strip():
                try:
                    parsed_errors = json.loads(raw_errors)
                except (ValueError, TypeError):
                    parsed_errors = None
                if isinstance(parsed_errors, list) and len(parsed_errors) > 0:
                    has_source_errors = True

            buckets = [stats_7d]
            if started_dt >= cutoff_24h:
                buckets.append(stats_24h)
            for bucket in buckets:
                bucket["total_runs"] += 1
                if is_delivered:
                    bucket["delivered"] += 1
                if is_silent:
                    bucket["silent"] += 1
                if is_error:
                    bucket["errors"] += 1
                if has_source_errors:
                    bucket["source_error_runs"] += 1

        return {"24h": stats_24h, "7d": stats_7d}

    @staticmethod
    def _row_to_run_summary(row: sqlite3.Row) -> dict[str, Any]:
        raw_trace = dict(row).get("trace_json") or "{}"
        try:
            parsed = json.loads(raw_trace)
        except (ValueError, TypeError):
            parsed = None
        raw_fetched = parsed.get("fetched_count") if isinstance(parsed, dict) else None
        fetched_items = (
            raw_fetched
            if isinstance(raw_fetched, int) and not isinstance(raw_fetched, bool)
            else None
        )
        return {
            "id": row["id"],
            "route_id": row["route_id"],
            "trigger": row["trigger"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "changed_events": row["changed_events"],
            "due_timers": row["due_timers"],
            "decision": row["decision"],
            "source_errors": json.loads(row["source_errors_json"]),
            "has_trace": bool(raw_trace and raw_trace.strip() not in ("", "{}")),
            "fetched_items": fetched_items,
        }
