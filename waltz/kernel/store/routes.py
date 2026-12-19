"""Route configuration, lifecycle metadata, and source poll state persistence."""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import TYPE_CHECKING, Any

from waltz.kernel.models import RouteConfig, normalize_route_settings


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
