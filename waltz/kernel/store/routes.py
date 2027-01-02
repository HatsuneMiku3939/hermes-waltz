"""Route configuration, lifecycle metadata, and source poll state persistence."""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import TYPE_CHECKING, Any

from waltz.kernel.models import (
    DELIVERY_UNREACHABLE_FAILURE_THRESHOLD,
    RouteConfig,
    normalize_route_settings,
)
from waltz.kernel.store.schema import parse_utc_timestamp


class _RoutesStoreMixin:
    _conn: sqlite3.Connection
    _lock: threading.RLock

    if TYPE_CHECKING:

        @staticmethod
        def _parse_settings_json(raw: Any) -> dict[str, Any]: ...

    def upsert_route(self, config: RouteConfig, now_iso: str) -> None:
        """Insert or update a route while preserving seed, brief date, and manual wake state."""
        sources_json = json.dumps(list(config.sources))
        settings_json = json.dumps(
            normalize_route_settings(config.settings),
            sort_keys=True,
            ensure_ascii=False,
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO routes (
                    route_id,
                    session_key,
                    sources_json,
                    poll_interval_sec,
                    daily_brief_time,
                    timezone,
                    settings_json,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(route_id) DO UPDATE SET
                    session_key = excluded.session_key,
                    sources_json = excluded.sources_json,
                    poll_interval_sec = excluded.poll_interval_sec,
                    daily_brief_time = excluded.daily_brief_time,
                    timezone = excluded.timezone,
                    settings_json = excluded.settings_json,
                    updated_at = excluded.updated_at
                """,
                (
                    config.route_id,
                    config.session_key,
                    sources_json,
                    config.poll_interval_sec,
                    config.daily_brief_time,
                    config.timezone,
                    settings_json,
                    now_iso,
                ),
            )

    def get_route(self, route_id: str) -> RouteConfig | None:
        """Return the RouteConfig for route_id, or None if not registered."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM routes WHERE route_id = ?",
                (route_id,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_route_config(row)

    def get_route_meta(self, route_id: str) -> dict[str, Any] | None:
        """Return full route metadata including seeded_at and last_daily_brief_date."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM routes WHERE route_id = ?",
                (route_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "route_id": row["route_id"],
            "session_key": row["session_key"],
            "sources": json.loads(row["sources_json"]),
            "poll_interval_sec": row["poll_interval_sec"],
            "daily_brief_time": row["daily_brief_time"],
            "timezone": row["timezone"],
            "last_daily_brief_date": row["last_daily_brief_date"],
            "seeded_at": row["seeded_at"],
            "updated_at": row["updated_at"],
            "settings": self._parse_settings_json(row["settings_json"]),
            "pending_manual_wake": bool(row["pending_manual_wake"]),
            "consecutive_delivery_failures": int(row["consecutive_delivery_failures"] or 0),
            "expired_outbox_since_last_delivery": int(
                row["expired_outbox_since_last_delivery"] or 0
            ),
            "last_delivery_ok_at": row["last_delivery_ok_at"],
            "last_delivery_error_at": row["last_delivery_error_at"],
            "last_delivery_error": str(row["last_delivery_error"] or ""),
            "rebound_at": row["rebound_at"],
        }

    def get_delivery_health(
        self,
        route_id: str,
        *,
        pending_outbox_count: int | None = None,
    ) -> dict[str, Any]:
        """Compute canonical per-route delivery health state for status and UI surfaces."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    consecutive_delivery_failures,
                    expired_outbox_since_last_delivery,
                    last_delivery_ok_at,
                    last_delivery_error_at,
                    last_delivery_error,
                    rebound_at
                FROM routes
                WHERE route_id = ?
                """,
                (route_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown route: {route_id}")
            if pending_outbox_count is None:
                count_row = self._conn.execute(
                    "SELECT COUNT(*) AS cnt FROM outbox WHERE route_id = ? AND status = 'pending'",
                    (route_id,),
                ).fetchone()
                resolved_pending = int(count_row["cnt"]) if count_row else 0
            else:
                resolved_pending = int(pending_outbox_count)

        consecutive_failures = int(row["consecutive_delivery_failures"] or 0)
        expired_count = int(row["expired_outbox_since_last_delivery"] or 0)
        last_ok_at: str | None = row["last_delivery_ok_at"]
        last_error_at: str | None = row["last_delivery_error_at"]
        last_error = str(row["last_delivery_error"] or "")
        rebound_at: str | None = row["rebound_at"]

        if consecutive_failures >= DELIVERY_UNREACHABLE_FAILURE_THRESHOLD or expired_count >= 1:
            status = "unreachable"
        elif consecutive_failures >= 1:
            status = "degraded"
        else:
            status = "healthy"

        warning = status == "unreachable"
        awaiting_verification = False
        if warning and isinstance(rebound_at, str) and rebound_at.strip():
            if not isinstance(last_error_at, str) or not last_error_at.strip():
                awaiting_verification = True
            else:
                try:
                    awaiting_verification = parse_utc_timestamp(rebound_at) >= parse_utc_timestamp(
                        last_error_at
                    )
                except ValueError:
                    awaiting_verification = False

        warning_message: str | None = None
        rebind_hint: str | None = None
        if warning:
            rebind_hint = (
                f"Open a target chat and ask Hermes to run "
                f"waltz_bind(route_id='{route_id}', must_exist=true)."
            )
            if awaiting_verification:
                warning_message = (
                    f"Route '{route_id}' was re-bound to a new channel and is waiting for its "
                    "first successful delivery to clear this warning. Click Wake Now or wait "
                    "for the next wake to verify."
                )
            else:
                warning_message = (
                    f"Deliveries to the bound channel for route '{route_id}' have repeatedly "
                    "failed or expired. The channel may have been deleted, archived, or become "
                    "unreachable."
                )

        return {
            "status": status,
            "warning": warning,
            "awaiting_verification": awaiting_verification,
            "consecutive_failures": consecutive_failures,
            "expired_outbox_count": expired_count,
            "pending_outbox_count": resolved_pending,
            "last_ok_at": last_ok_at,
            "last_error_at": last_error_at,
            "last_error": last_error,
            "rebound_at": rebound_at,
            "warning_message": warning_message,
            "rebind_hint": rebind_hint,
        }

    def list_routes(self) -> list[RouteConfig]:
        """Return all registered routes ordered by route_id."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM routes ORDER BY route_id ASC").fetchall()
        return [self._row_to_route_config(row) for row in rows]

    def delete_route(self, route_id: str) -> bool:
        """Atomically delete a route and all of its state across all tables."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM inbox_events WHERE route_id = ?", (route_id,))
            self._conn.execute("DELETE FROM timers WHERE route_id = ?", (route_id,))
            self._conn.execute("DELETE FROM outbox WHERE route_id = ?", (route_id,))
            self._conn.execute("DELETE FROM runs WHERE route_id = ?", (route_id,))
            self._conn.execute("DELETE FROM triage_results WHERE route_id = ?", (route_id,))
            self._conn.execute("DELETE FROM source_state WHERE route_id = ?", (route_id,))
            cursor = self._conn.execute("DELETE FROM routes WHERE route_id = ?", (route_id,))
        return cursor.rowcount > 0

    def mark_seeded(self, route_id: str, seeded_at: str) -> None:
        """Record the baseline seed timestamp for a route."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE routes
                SET seeded_at = ?, updated_at = ?
                WHERE route_id = ?
                """,
                (seeded_at, seeded_at, route_id),
            )

    def mark_route_rebound(self, route_id: str, now_iso: str) -> None:
        """Record that route_id was re-bound to a new session while preserving failure counters."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE routes
                SET rebound_at = ?, updated_at = ?
                WHERE route_id = ?
                """,
                (now_iso, now_iso, route_id),
            )

    def get_health_alert_state(self, route_id: str) -> tuple[str | None, str | None]:
        """Return (last_health_alert_fingerprint, last_health_alert_at) for route_id."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT last_health_alert_fingerprint, last_health_alert_at
                FROM routes
                WHERE route_id = ?
                """,
                (route_id,),
            ).fetchone()
        if row is None:
            return (None, None)
        fingerprint = row["last_health_alert_fingerprint"]
        alerted_at = row["last_health_alert_at"]
        return (
            str(fingerprint) if isinstance(fingerprint, str) and fingerprint else None,
            str(alerted_at) if isinstance(alerted_at, str) and alerted_at else None,
        )

    def set_health_alert_state(
        self,
        route_id: str,
        fingerprint: str,
        alerted_at: str,
    ) -> None:
        """Persist the active health alert fingerprint and timestamp for route_id."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE routes
                SET last_health_alert_fingerprint = ?,
                    last_health_alert_at = ?
                WHERE route_id = ?
                """,
                (fingerprint, alerted_at, route_id),
            )

    def clear_health_alert_state(self, route_id: str) -> None:
        """Clear the stored health alert fingerprint for route_id upon recovery."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE routes
                SET last_health_alert_fingerprint = NULL,
                    last_health_alert_at = NULL
                WHERE route_id = ?
                """,
                (route_id,),
            )

    def record_direct_delivery_failure(
        self,
        route_id: str,
        *,
        now_iso: str,
        error: str,
    ) -> None:
        """Increment consecutive delivery failure counters after a direct channel send error."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE routes
                SET consecutive_delivery_failures = consecutive_delivery_failures + 1,
                    last_delivery_error_at = ?,
                    last_delivery_error = ?,
                    rebound_at = NULL
                WHERE route_id = ?
                """,
                (now_iso, error, route_id),
            )

    def update_last_daily_brief_date(
        self,
        route_id: str,
        local_date: str,
        updated_at: str,
    ) -> None:
        """Record the local calendar date (YYYY-MM-DD) of the latest delivered daily brief."""
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE routes
                SET last_daily_brief_date = ?, updated_at = ?
                WHERE route_id = ?
                """,
                (local_date, updated_at, route_id),
            )

    def request_manual_wake(self, route_id: str) -> bool:
        """Mark pending_manual_wake=1 for route_id; return True if the route exists."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                UPDATE routes
                SET pending_manual_wake = 1
                WHERE route_id = ?
                """,
                (route_id,),
            )
        return cursor.rowcount > 0

    def consume_manual_wake(self, route_id: str) -> bool:
        """Atomically clear pending_manual_wake for route_id; return True if it was queued."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                UPDATE routes
                SET pending_manual_wake = 0
                WHERE route_id = ? AND pending_manual_wake != 0
                """,
                (route_id,),
            )
        return cursor.rowcount > 0

    def record_source_poll_result(
        self,
        route_id: str,
        source: str,
        *,
        ok: bool,
        now_iso: str,
        error: str = "",
        mark_seeded: bool = False,
    ) -> None:
        """Persist per-source poll health and optional seed timestamp."""
        with self._lock, self._conn:
            if ok:
                seeded_value = now_iso if mark_seeded else None
                self._conn.execute(
                    """
                    INSERT INTO source_state (
                        route_id,
                        source,
                        seeded_at,
                        last_ok_at,
                        last_error_at,
                        last_error
                    )
                    VALUES (?, ?, ?, ?, NULL, '')
                    ON CONFLICT(route_id, source) DO UPDATE SET
                        seeded_at = COALESCE(source_state.seeded_at, excluded.seeded_at),
                        last_ok_at = excluded.last_ok_at,
                        last_error = ''
                    """,
                    (route_id, source, seeded_value, now_iso),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO source_state (
                        route_id,
                        source,
                        seeded_at,
                        last_ok_at,
                        last_error_at,
                        last_error
                    )
                    VALUES (?, ?, NULL, NULL, ?, ?)
                    ON CONFLICT(route_id, source) DO UPDATE SET
                        last_error_at = excluded.last_error_at,
                        last_error = excluded.last_error
                    """,
                    (route_id, source, now_iso, error),
                )

    def get_source_states(self, route_id: str) -> dict[str, dict[str, Any]]:
        """Return per-source seed and health state keyed by source name."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT source, seeded_at, last_ok_at, last_error_at, last_error
                FROM source_state
                WHERE route_id = ?
                ORDER BY source ASC
                """,
                (route_id,),
            ).fetchall()
        return {
            str(row["source"]): {
                "seeded_at": row["seeded_at"],
                "last_ok_at": row["last_ok_at"],
                "last_error_at": row["last_error_at"],
                "last_error": str(row["last_error"] or ""),
            }
            for row in rows
        }

    @classmethod
    def _row_to_route_config(cls, row: sqlite3.Row) -> RouteConfig:
        return RouteConfig(
            route_id=row["route_id"],
            session_key=row["session_key"],
            sources=tuple(json.loads(row["sources_json"])),
            poll_interval_sec=int(row["poll_interval_sec"]),
            daily_brief_time=row["daily_brief_time"],
            timezone=row["timezone"],
            settings=cls._parse_settings_json(row["settings_json"]),
        )
