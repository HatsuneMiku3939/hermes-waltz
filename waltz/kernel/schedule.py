"""Unified timed and all-day schedule parsing for Waltz kernel consumers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class TimedSchedule:
    """A scheduled item with a concrete timezone-aware UTC timestamp."""

    at_utc: datetime
    end_utc: datetime | None = None


@dataclass(frozen=True)
class AllDaySchedule:
    """A date-only scheduled item with inclusive start_date and exclusive end_date."""

    start_date: date
    end_date: date


ItemSchedule = TimedSchedule | AllDaySchedule


def parse_hhmm(value: str) -> tuple[int, int]:
    """Parse an HH:MM 24-hour clock string into (hour, minute), raising ValueError if invalid."""
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM daily_brief_time: {value!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Out-of-range HH:MM daily_brief_time: {value!r}")
    return hour, minute


def parse_aware_utc_iso(value: Any) -> datetime | None:
    """Parse a timezone-aware ISO-8601 datetime string into UTC, or return None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or ("T" not in text and " " not in text):
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(UTC)


def parse_date_only_iso(value: Any) -> date | None:
    """Parse a strict YYYY-MM-DD ISO date string, or return None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def parse_all_day_date(value: Any) -> date | None:
    """Parse a calendar date from strict YYYY-MM-DD or a full ISO-8601 datetime string."""
    date_only = parse_date_only_iso(value)
    if date_only is not None:
        return date_only
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or ("T" not in text and " " not in text):
        return None
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


def resolve_route_timezone(timezone_name: str | None) -> ZoneInfo | timezone:
    """Resolve a route's IANA timezone name, falling back to UTC."""
    raw = (timezone_name or "").strip() or "UTC"
    try:
        return ZoneInfo(raw)
    except Exception:
        return UTC


def _local_midnight_utc(day: date, route_tz: ZoneInfo | timezone) -> datetime:
    """Return the UTC instant for local midnight (00:00) on day in route_tz."""
    return datetime(day.year, day.month, day.day, tzinfo=route_tz).astimezone(UTC)


def extract_item_schedule(metadata: Mapping[str, Any] | None) -> ItemSchedule | None:
    """Extract a TimedSchedule or AllDaySchedule from item metadata ('start' then 'due_at')."""
    if not isinstance(metadata, Mapping):
        return None

    primary_key: str | None = None
    raw_primary: str = ""
    for key in ("start", "due_at"):
        val = metadata.get(key)
        if isinstance(val, str) and val.strip():
            primary_key = key
            raw_primary = val.strip()
            break

    if primary_key is None:
        return None

    if metadata.get("all_day") is True:
        start_date = parse_all_day_date(raw_primary)
        if start_date is None:
            return None
        end_date = start_date + timedelta(days=1)
        if primary_key == "start":
            parsed_end = parse_all_day_date(metadata.get("end"))
            if parsed_end is not None and parsed_end > start_date:
                end_date = parsed_end
        return AllDaySchedule(start_date=start_date, end_date=end_date)

    at_utc = parse_aware_utc_iso(raw_primary)
    if at_utc is not None:
        end_utc = parse_aware_utc_iso(metadata.get("end")) if primary_key == "start" else None
        return TimedSchedule(at_utc=at_utc, end_utc=end_utc)

    start_date = parse_date_only_iso(raw_primary)
    if start_date is not None:
        end_date = start_date + timedelta(days=1)
        if primary_key == "start":
            parsed_end = parse_date_only_iso(metadata.get("end"))
            if parsed_end is not None and parsed_end > start_date:
                end_date = parsed_end
        return AllDaySchedule(start_date=start_date, end_date=end_date)

    return None


def resolve_upcoming_sort_time(
    schedule: ItemSchedule,
    *,
    route_tz: ZoneInfo | timezone,
    now_utc: datetime,
    window_start: datetime,
    window_end: datetime,
) -> datetime | None:
    """Return a UTC sort timestamp when schedule falls inside the upcoming window."""
    if isinstance(schedule, TimedSchedule):
        return schedule.at_utc if window_start <= schedule.at_utc <= window_end else None

    start_utc = _local_midnight_utc(schedule.start_date, route_tz)
    end_utc = _local_midnight_utc(schedule.end_date, route_tz)
    if start_utc <= window_end and end_utc > now_utc:
        return start_utc
    return None


def upcoming_sort_key(
    schedule: ItemSchedule,
    sort_dt: datetime,
    *,
    route_tz: ZoneInfo | timezone,
    source: str,
    item_id: str,
) -> tuple[date, int, datetime, str, str]:
    """Return a deterministic sort key placing same-day timed items before all-day items."""
    local_date = (
        schedule.start_date
        if isinstance(schedule, AllDaySchedule)
        else sort_dt.astimezone(route_tz).date()
    )
    all_day_rank = 1 if isinstance(schedule, AllDaySchedule) else 0
    return (local_date, all_day_rank, sort_dt, source, item_id)


def is_schedule_elapsed(
    schedule: ItemSchedule,
    *,
    route_tz: ZoneInfo | timezone,
    now_utc: datetime,
) -> bool:
    """Return True when a scheduled item has elapsed past now_utc."""
    if isinstance(schedule, TimedSchedule):
        return schedule.at_utc <= now_utc
    return _local_midnight_utc(schedule.end_date, route_tz) <= now_utc


def extract_remind_before_target(metadata: Mapping[str, Any] | None) -> datetime | None:
    """Return a UTC datetime eligible for remind_before lead-time alerts, or None."""
    if not isinstance(metadata, Mapping):
        return None
    if metadata.get("all_day") is True:
        return None

    schedule = extract_item_schedule(metadata)
    if isinstance(schedule, TimedSchedule):
        return schedule.at_utc
    if isinstance(schedule, AllDaySchedule):
        return None

    return parse_aware_utc_iso(metadata.get("timestamp"))
