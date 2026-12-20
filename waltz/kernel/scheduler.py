"""Pure deterministic scheduler for per-route polls, daily briefs, and follow-up timers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from waltz.kernel.ports import Clock, SystemClock
from waltz.kernel.store import WaltzStore, parse_utc_timestamp


@dataclass(frozen=True)
class ScheduledWake:
    """A due wake action computed by WaltzScheduler for a single route."""

    route_id: str
    trigger: str
    force_brief: bool = False


def _parse_hhmm(value: str) -> tuple[int, int]:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM daily_brief_time: {value!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Out-of-range HH:MM daily_brief_time: {value!r}")
    return hour, minute


def _is_in_quiet_hours(local_now: datetime, quiet_hours: dict[str, object] | None) -> bool:
    if not isinstance(quiet_hours, dict) or not quiet_hours.get("enabled"):
        return False
    raw_start = quiet_hours.get("start")
    raw_end = quiet_hours.get("end")
    if not isinstance(raw_start, str) or not isinstance(raw_end, str):
        return False
    try:
        start_h, start_m = _parse_hhmm(raw_start)
        end_h, end_m = _parse_hhmm(raw_end)
    except ValueError:
        return False

    now_minutes = local_now.hour * 60 + local_now.minute
    start_minutes = start_h * 60 + start_m
    end_minutes = end_h * 60 + end_m
    if start_minutes == end_minutes:
        return False
    if start_minutes < end_minutes:
        return start_minutes <= now_minutes < end_minutes
    return now_minutes >= start_minutes or now_minutes < end_minutes


class WaltzScheduler:
    """Computes which registered routes are due to wake at a given UTC instant."""

    def __init__(self, store: WaltzStore, clock: Clock | None = None) -> None:
        self._store = store
        self._clock: Clock = clock or SystemClock()

    def _resolve_now(self, now: datetime | None) -> datetime:
        current = self._clock.now_utc() if now is None else now
        if current.tzinfo is None:
            return current.replace(tzinfo=UTC)
        return current.astimezone(UTC)

    def _is_quiet_hours_for_meta(self, meta: dict[str, Any], current: datetime) -> bool:
        settings = meta.get("settings")
        if not isinstance(settings, dict):
            return False
        quiet_hours = settings.get("quiet_hours")
        if not isinstance(quiet_hours, dict) or not quiet_hours.get("enabled"):
            return False
        tz = ZoneInfo(meta["timezone"] or "UTC")
        local_now = current.astimezone(tz)
        return _is_in_quiet_hours(local_now, quiet_hours)

    def _is_poll_due_for_meta(
        self,
        route_id: str,
        meta: dict[str, Any],
        current: datetime,
    ) -> bool:
        interval_sec = int(meta["poll_interval_sec"])
        if interval_sec <= 0:
            return False

        if self._is_quiet_hours_for_meta(meta, current):
            return False

        last_run = self._store.get_last_run_at(route_id, triggers=("poll", "seed"))
        if last_run is None:
            seeded_at = meta.get("seeded_at")
            if seeded_at is None:
                return True
            last_run = parse_utc_timestamp(seeded_at)

        return current >= last_run + timedelta(seconds=interval_sec)

    def _is_daily_brief_due_for_meta(
        self,
        route_id: str,
        meta: dict[str, Any],
        current: datetime,
    ) -> bool:
        settings = meta.get("settings")
        if isinstance(settings, dict) and settings.get("daily_brief_enabled", True) is False:
            return False

        brief_time = meta.get("daily_brief_time")
        if not brief_time:
            return False

        target_hour, target_minute = _parse_hhmm(brief_time)
        tz = ZoneInfo(meta["timezone"] or "UTC")
        local_now = current.astimezone(tz)
        local_date = local_now.date().isoformat()

        if meta.get("last_daily_brief_date") == local_date:
            return False

        if self._store.has_daily_brief_outbox_for_date(route_id, local_date):
            return False

        return (local_now.hour, local_now.minute) >= (target_hour, target_minute)

    def is_quiet_hours(self, route_id: str, now: datetime | None = None) -> bool:
        """Return True when the route's configured quiet_hours window is active locally."""
        meta = self._store.get_route_meta(route_id)
        if meta is None:
            return False
        return self._is_quiet_hours_for_meta(meta, self._resolve_now(now))

    def is_poll_due(self, route_id: str, now: datetime | None = None) -> bool:
        """Return True when the route's periodic poll interval has elapsed outside quiet hours."""
        meta = self._store.get_route_meta(route_id)
        if meta is None:
            return False
        return self._is_poll_due_for_meta(route_id, meta, self._resolve_now(now))

    def is_daily_brief_due(self, route_id: str, now: datetime | None = None) -> bool:
        """Return True when the route's daily brief time has passed today and not yet fired."""
        meta = self._store.get_route_meta(route_id)
        if meta is None:
            return False
        return self._is_daily_brief_due_for_meta(route_id, meta, self._resolve_now(now))

    def has_due_timers(self, route_id: str, now: datetime | None = None) -> bool:
        """Return True when at least one pending timer for route_id is due."""
        current = self._resolve_now(now)
        return bool(self._store.get_due_timers(route_id, current))

    def has_due_outbox(self, route_id: str, now: datetime | None = None) -> bool:
        """Return True when at least one pending outbox entry is due for retry or expiry."""
        current = self._resolve_now(now)
        return self._store.has_due_outbox(route_id, current)

    def due_wakes(self, now: datetime | None = None) -> list[ScheduledWake]:
        """Return at most one prioritized ScheduledWake per registered route."""
        current = self._resolve_now(now)
        wakes: list[ScheduledWake] = []

        for route in self._store.list_routes():
            route_id = route.route_id
            meta = self._store.get_route_meta(route_id)
            if meta is not None and self._is_daily_brief_due_for_meta(route_id, meta, current):
                wakes.append(
                    ScheduledWake(
                        route_id=route_id,
                        trigger="daily_brief",
                        force_brief=True,
                    )
                )
            elif self.has_due_timers(route_id, current):
                wakes.append(
                    ScheduledWake(
                        route_id=route_id,
                        trigger="followup",
                        force_brief=False,
                    )
                )
            elif self.has_due_outbox(route_id, current):
                wakes.append(
                    ScheduledWake(
                        route_id=route_id,
                        trigger="outbox_retry",
                        force_brief=False,
                    )
                )
            elif meta is not None and self._is_poll_due_for_meta(route_id, meta, current):
                wakes.append(
                    ScheduledWake(
                        route_id=route_id,
                        trigger="poll",
                        force_brief=False,
                    )
                )

        return wakes
