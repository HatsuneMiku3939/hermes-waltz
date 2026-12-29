"""Tests for unified schedule parsing and all-day handling across Waltz kernel stages."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import (
    InboxItem,
    RefetchResult,
    RouteConfig,
    TriageDecision,
    compute_snapshot_hash,
)
from waltz.kernel.schedule import (
    AllDaySchedule,
    TimedSchedule,
    extract_item_schedule,
    extract_remind_before_target,
    is_schedule_elapsed,
    parse_all_day_date,
    parse_aware_utc_iso,
    parse_date_only_iso,
    resolve_route_timezone,
    resolve_upcoming_sort_time,
    upcoming_sort_key,
)
from waltz.kernel.store import WaltzStore


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now_utc(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        self._now += delta


class _StaticSource:
    def __init__(
        self,
        name: str,
        items: list[InboxItem],
        *,
        error: str | None = None,
        lookahead_hours: int | None = None,
        track_vanished: bool = False,
        refetch_result: RefetchResult | None = None,
    ) -> None:
        self.name = name
        self.items = list(items)
        self.error = error
        self.lookahead_hours = lookahead_hours
        self.track_vanished = track_vanished
        self.last_poll_truncated = False
        self.refetch_calls: list[list[str]] = []
        self._refetch_result = refetch_result

    def poll(self) -> tuple[list[InboxItem], str | None]:
        if self.error is not None:
            return [], self.error
        return list(self.items), None

    def refetch_items(self, item_ids: list[str]) -> RefetchResult:
        self.refetch_calls.append(list(item_ids))
        if self._refetch_result is not None:
            return self._refetch_result
        return RefetchResult(deleted_ids=list(item_ids))


class _RecordingDelivery:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def deliver(self, route_id: str, prompt: str, **kwargs: Any) -> bool:
        self.messages.append((route_id, prompt))
        return True


class _StaticFilter:
    def __init__(self, decision: TriageDecision) -> None:
        self._decision = decision

    def triage(
        self,
        route_id: str,
        changed_items: list[InboxItem],
        context_summary: str,
        **kwargs: Any,
    ) -> TriageDecision:
        return self._decision


def _make_item(
    source: str,
    item_id: str,
    kind: str,
    metadata: dict[str, Any],
) -> InboxItem:
    return InboxItem(
        source=source,
        item_id=item_id,
        kind=kind,
        snapshot_hash=compute_snapshot_hash({"id": item_id, **metadata}),
        metadata=metadata,
    )


def test_parse_helpers_validate_formats_strictly() -> None:
    assert parse_aware_utc_iso("2026-12-21T09:30:00+09:00") == datetime(
        2026, 12, 21, 0, 30, tzinfo=UTC
    )
    assert parse_aware_utc_iso("2026-12-21 00:30:00Z") == datetime(2026, 12, 21, 0, 30, tzinfo=UTC)
    assert parse_aware_utc_iso("2026-12-21T09:30:00") is None
    assert parse_aware_utc_iso("2026-12-21") is None
    assert parse_aware_utc_iso("not-a-date") is None

    assert parse_date_only_iso(" 2026-12-21 ") == date(2026, 12, 21)
    assert parse_date_only_iso("2026-12-21T00:00:00Z") is None
    assert parse_date_only_iso("2026-12-21-garbage") is None

    assert parse_all_day_date("2026-12-21") == date(2026, 12, 21)
    assert parse_all_day_date("2026-12-21T00:00:00.000Z") == date(2026, 12, 21)
    assert parse_all_day_date("2026-12-21T00:00:00+09:00") == date(2026, 12, 21)
    assert parse_all_day_date("2026-12-21-garbage") is None
    assert parse_all_day_date("") is None

    assert resolve_route_timezone("Asia/Tokyo") == ZoneInfo("Asia/Tokyo")
    assert resolve_route_timezone("Invalid/Zone") is UTC
    assert resolve_route_timezone(None) == ZoneInfo("UTC")


def test_extract_item_schedule_covers_timed_all_day_and_edge_cases() -> None:
    timed = extract_item_schedule(
        {
            "start": "2026-12-21T10:00:00+09:00",
            "end": "2026-12-21T11:00:00+09:00",
        }
    )
    assert timed == TimedSchedule(
        at_utc=datetime(2026, 12, 21, 1, 0, tzinfo=UTC),
        end_utc=datetime(2026, 12, 21, 2, 0, tzinfo=UTC),
    )

    # Empty start falls through to due_at.
    due_only = extract_item_schedule({"start": "", "due_at": "2026-12-21"})
    assert due_only == AllDaySchedule(
        start_date=date(2026, 12, 21),
        end_date=date(2026, 12, 22),
    )

    # Multi-day all-day event using all_day=True with midnight ISO strings.
    multi_day = extract_item_schedule(
        {
            "start": "2026-12-20T00:00:00+09:00",
            "end": "2026-12-23T00:00:00+09:00",
            "all_day": True,
        }
    )
    assert multi_day == AllDaySchedule(
        start_date=date(2026, 12, 20),
        end_date=date(2026, 12, 23),
    )

    # all_day=True with empty or malformed date returns None.
    assert extract_item_schedule({"due_at": "", "all_day": True}) is None
    assert extract_item_schedule({"due_at": "2026-12-21-garbage", "all_day": True}) is None


def test_extract_remind_before_target_skips_all_day_and_preserves_timed_fallback() -> None:
    # Timed start / due_at / timestamp fallback all work.
    assert extract_remind_before_target({"start": "2026-12-21T10:00:00+09:00"}) == datetime(
        2026, 12, 21, 1, 0, tzinfo=UTC
    )
    assert extract_remind_before_target({"due_at": "2026-12-21T10:00:00+09:00"}) == datetime(
        2026, 12, 21, 1, 0, tzinfo=UTC
    )
    assert extract_remind_before_target({"timestamp": "2026-12-21T10:00:00+09:00"}) == datetime(
        2026, 12, 21, 1, 0, tzinfo=UTC
    )

    # All-day items never fall through to timestamp.
    assert (
        extract_remind_before_target(
            {
                "due_at": "2026-12-21",
                "timestamp": "2026-12-21T10:00:00+09:00",
            }
        )
        is None
    )
    assert (
        extract_remind_before_target(
            {
                "due_at": "2026-12-21T00:00:00+09:00",
                "all_day": True,
                "timestamp": "2026-12-21T10:00:00+09:00",
            }
        )
        is None
    )


def test_resolve_upcoming_and_elapsed_across_timezones_and_dst() -> None:
    la_tz = ZoneInfo("America/Los_Angeles")
    # 2026-03-08 is US DST spring-forward day in America/Los_Angeles.
    dst_day = AllDaySchedule(start_date=date(2026, 3, 8), end_date=date(2026, 3, 9))
    now_utc = datetime(2026, 3, 8, 16, 0, tzinfo=UTC)  # 09:00 PDT
    window_start = now_utc - timedelta(minutes=30)
    window_end = now_utc + timedelta(hours=48)

    sort_dt = resolve_upcoming_sort_time(
        dst_day,
        route_tz=la_tz,
        now_utc=now_utc,
        window_start=window_start,
        window_end=window_end,
    )
    assert sort_dt == datetime(2026, 3, 8, 8, 0, tzinfo=UTC)  # 00:00 PST
    assert is_schedule_elapsed(dst_day, route_tz=la_tz, now_utc=now_utc) is False
    assert (
        is_schedule_elapsed(
            dst_day,
            route_tz=la_tz,
            now_utc=datetime(2026, 3, 9, 7, 0, tzinfo=UTC),  # 00:00 PDT next day
        )
        is True
    )

    # Same-day timed meeting sorts ahead of same-day all-day item.
    timed = TimedSchedule(at_utc=datetime(2026, 3, 8, 17, 30, tzinfo=UTC))  # 10:30 PDT
    assert upcoming_sort_key(
        timed, timed.at_utc, route_tz=la_tz, source="googlecalendar", item_id="m1"
    ) < upcoming_sort_key(dst_day, sort_dt, route_tz=la_tz, source="linear", item_id="t1")


def test_daily_brief_and_reference_context_surface_all_day_and_prevent_meeting_starvation(
    tmp_path: Path,
) -> None:
    store = WaltzStore(tmp_path / "waltz.db")
    now = datetime(2026, 12, 20, 23, 0, tzinfo=UTC)  # 2026-12-21 08:00 JST
    clock = _FixedClock(now)
    delivery = _RecordingDelivery()
    route = RouteConfig(
        route_id="personal",
        session_key="discord:chan-1",
        timezone="Asia/Tokyo",
        sources=("googlecalendar", "linear", "custom_tasks"),
        settings={"triage_enabled": False},
    )
    store.upsert_route(route, now.isoformat())

    meetings = [
        _make_item(
            "googlecalendar",
            "mtg-1",
            "calendar_event",
            {
                "summary": "Morning Standup",
                "start": "2026-12-21T09:30:00+09:00",
                "end": "2026-12-21T10:00:00+09:00",
                "location": "Room A",
            },
        ),
        _make_item(
            "googlecalendar",
            "mtg-2",
            "calendar_event",
            {
                "summary": "Design Review",
                "start": "2026-12-21T14:00:00+09:00",
                "end": "2026-12-21T15:00:00+09:00",
            },
        ),
    ]
    linear_tasks = [
        _make_item(
            "linear",
            f"ENG-{idx:02d}",
            "linear_issue",
            {
                "title": f"Task {idx}",
                "due_at": "2026-12-21",
                "timestamp": "2026-12-20T05:00:00Z",
            },
        )
        for idx in range(16)
    ]
    custom_task = _make_item(
        "custom_tasks",
        "cust-1",
        "custom_item",
        {
            "title": "Pay utility bill",
            "due_at": "2026-12-21",
            "timestamp": "2026-12-20T01:00:00Z",
        },
    )

    cal_src = _StaticSource("googlecalendar", meetings)
    lin_src = _StaticSource("linear", linear_tasks)
    cust_src = _StaticSource("custom_tasks", [custom_task])
    kernel = WaltzKernel(
        store,
        sources_by_route={"personal": [cal_src, lin_src, cust_src]},
        delivery_adapter=delivery,
        clock=clock,
    )

    # Seed into SQLite first so stale fallback and reference_context have cached rows.
    kernel.bind_route(route, seed=True)

    # Verify build_reference_context puts timed meetings first and derives all_day=True.
    ref_ctx = store.build_reference_context(
        "personal",
        changed_items=[],
        now_utc=now,
        lookahead_hours=24,
        max_upcoming=10,
        route_timezone="Asia/Tokyo",
    )
    upcoming_ids = [entry["item_id"] for entry in ref_ctx["upcoming_items"]]
    assert upcoming_ids[:2] == ["mtg-1", "mtg-2"]
    assert ref_ctx["upcoming_items"][0]["location"] == "Room A"
    assert ref_ctx["upcoming_items"][2]["all_day"] is True

    # Verify Daily Brief live upcoming preserves timed meetings and falls back evicted tasks.
    from waltz.kernel.briefing import build_daily_brief_context

    brief_ctx = build_daily_brief_context(
        store,
        route,
        now,
        polled_items=[*meetings, *linear_tasks, custom_task],
        source_errors=[],
    )
    brief_upcoming_ids = [entry["item_id"] for entry in brief_ctx["upcoming_events"]]
    assert brief_upcoming_ids[:2] == ["mtg-1", "mtg-2"]
    assert len(brief_upcoming_ids) == 15
    assert brief_ctx["upcoming_events"][2]["all_day"] is True
    active_inbox_ids = {entry["item_id"] for entry in brief_ctx["active_inbox_items"]}
    # 19 total scheduled (2 meetings + 17 tasks), cap 15 -> 4 tasks evicted into active_inbox_items.
    assert len(active_inbox_ids) == 4

    # Verify stale cached fallback includes all-day items with all_day=True and location.
    stale_ctx = build_daily_brief_context(
        store,
        route,
        now,
        polled_items=[],
        source_errors=[],
        poll_outcomes=[],
    )
    assert stale_ctx["upcoming_events"] == []
    from waltz.kernel.ingestion import SourcePollOutcome

    failed_outcomes = [
        SourcePollOutcome(source="googlecalendar", ok=False, truncated=False, lookahead_hours=24),
        SourcePollOutcome(source="custom_tasks", ok=False, truncated=False, lookahead_hours=None),
    ]
    stale_fallback_ctx = build_daily_brief_context(
        store,
        route,
        now,
        polled_items=[],
        source_errors=[],
        poll_outcomes=failed_outcomes,
    )
    stale_by_id = {entry["item_id"]: entry for entry in stale_fallback_ctx["upcoming_events"]}
    assert stale_by_id["mtg-1"]["stale"] is True
    assert stale_by_id["mtg-1"]["location"] == "Room A"
    assert stale_by_id["cust-1"]["stale"] is True
    assert stale_by_id["cust-1"]["all_day"] is True


def test_upsert_does_not_historically_absorb_new_all_day_items(tmp_path: Path) -> None:
    store = WaltzStore(tmp_path / "waltz.db")
    route = RouteConfig(
        route_id="personal",
        session_key="discord:chan-1",
        timezone="Asia/Tokyo",
        sources=("phone_reminders",),
    )
    store.upsert_route(route, "2026-12-21T02:00:00+00:00")

    seeded_at = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)  # After 00:00Z
    # 1. Explicit all_day=True with aware ISO timestamp earlier than seeded_at.
    all_day_iso_ts = _make_item(
        "phone_reminders",
        "rem-1",
        "reminder",
        {
            "title": "Submit tax form",
            "due_at": "2026-12-21",
            "due_date": "2026-12-21",
            "timestamp": "2026-12-21T00:00:00+00:00",
            "all_day": True,
        },
    )
    # 2. Date-only timestamp without explicit all_day flag.
    date_only_ts = _make_item(
        "phone_reminders",
        "rem-2",
        "reminder",
        {
            "title": "Renew passport",
            "due_at": "2026-12-21",
            "timestamp": "2026-12-21",
        },
    )
    statuses: dict[tuple[str, str], str] = {}
    changed = store.upsert_and_diff_events(
        "personal",
        [all_day_iso_ts, date_only_ts],
        "2026-12-21T03:00:00+00:00",
        seeded_at=seeded_at,
        statuses_out=statuses,
    )
    assert [item.item_id for item in changed] == ["rem-1", "rem-2"]
    assert statuses[("phone_reminders", "rem-1")] == "changed"
    assert statuses[("phone_reminders", "rem-2")] == "changed"


def test_vanished_items_respects_all_day_end_in_route_timezone(tmp_path: Path) -> None:
    store = WaltzStore(tmp_path / "waltz.db")
    # 2026-12-20 17:00 PST == 2026-12-21 01:00Z (after 00:00Z of Dec 21, before Dec 21 PST starts).
    now = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)
    clock = _FixedClock(now)
    delivery = _RecordingDelivery()
    route = RouteConfig(
        route_id="la-route",
        session_key="discord:chan-1",
        timezone="America/Los_Angeles",
        sources=("googlecalendar",),
        settings={"triage_enabled": False},
    )
    store.upsert_route(route, now.isoformat())

    tomorrow_all_day = _make_item(
        "googlecalendar",
        "allday-tomorrow",
        "calendar_event",
        {"summary": "Holiday", "start": "2026-12-21", "end": "2026-12-22"},
    )
    yesterday_all_day = _make_item(
        "googlecalendar",
        "allday-yesterday",
        "calendar_event",
        {"summary": "Past Holiday", "start": "2026-12-19", "end": "2026-12-20"},
    )
    cal_src = _StaticSource(
        "googlecalendar",
        [tomorrow_all_day, yesterday_all_day],
        lookahead_hours=48,
        track_vanished=True,
    )
    kernel = WaltzKernel(
        store,
        sources_by_route={"la-route": [cal_src]},
        delivery_adapter=delivery,
        clock=clock,
    )
    kernel.bind_route(route, seed=True)

    # Both disappear on the next poll: tomorrow's must refetch, yesterday's is elapsed.
    cal_src.items = []
    clock.advance(timedelta(minutes=5))
    kernel.wake_route("la-route", trigger="poll")
    assert cal_src.refetch_calls == [["allday-tomorrow"]]


def test_triage_remind_before_persistence_and_evaluation_skip_all_day(tmp_path: Path) -> None:
    store = WaltzStore(tmp_path / "waltz.db")
    now = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)  # 09:00 JST
    clock = _FixedClock(now)
    delivery = _RecordingDelivery()
    route = RouteConfig(
        route_id="personal",
        session_key="discord:chan-1",
        timezone="Asia/Tokyo",
        sources=("phone_reminders",),
        settings={"triage_enabled": True},
    )
    store.upsert_route(route, now.isoformat())

    timed_rem = _make_item(
        "phone_reminders",
        "rem-timed",
        "reminder",
        {
            "title": "Doctor",
            "due_at": "2026-12-21T11:00:00+09:00",
            "timestamp": "2026-12-21T11:00:00+09:00",
            "all_day": False,
        },
    )
    all_day_rem = _make_item(
        "phone_reminders",
        "rem-allday",
        "reminder",
        {
            "title": "Buy groceries",
            "due_at": "2026-12-21",
            "timestamp": "2026-12-21T11:00:00+09:00",
            "all_day": True,
        },
    )
    src = _StaticSource("phone_reminders", [timed_rem, all_day_rem])
    flt = _StaticFilter(
        TriageDecision(
            should_notify=False,
            urgency="low",
            reason="defer via remind_before",
            brief_hint="",
            remind_before={"rem-timed": [60], "rem-allday": [60]},
        )
    )
    kernel = WaltzKernel(
        store,
        sources_by_route={"personal": [src]},
        filter_port=flt,
        delivery_adapter=delivery,
        clock=clock,
    )
    result = kernel.wake_route("personal", trigger="poll")
    assert result.decision == "TRIAGED_SILENT"

    # Only the timed item's remind_before was persisted and traced.
    assert store.get_item_reminder_state("personal", "phone_reminders", "rem-timed") == ([60], [])
    assert store.get_item_reminder_state("personal", "phone_reminders", "rem-allday") == ([], [])
    runs, _total = store.list_runs("personal", limit=1)
    detail = store.get_run_detail("personal", int(runs[0]["id"]))
    assert detail is not None
    assert detail["trace"]["triage"]["remind_before"] == {"rem-timed": ["1h"]}

    # Even if remind_before is manually stored on an all-day item, evaluation skips it.
    store.set_item_remind_before("personal", "phone_reminders", "rem-allday", [60])
    clock.advance(timedelta(hours=1))  # 10:00 JST (60m before 11:00 JST)
    flt._decision = TriageDecision(
        should_notify=True,
        urgency="normal",
        reason="reminder due",
        brief_hint="Doctor in 1h",
    )
    result2 = kernel.wake_route("personal", trigger="poll")
    assert result2.decision == "DELIVERED"
    assert len(delivery.messages) == 1
    rendered = kernel.render_outbox_payload(1, session_key="discord:chan-1")
    assert rendered["ok"] is True
    assert "rem-timed" in rendered["payload"]
    assert "rem-allday" not in rendered["payload"]
    assert store.get_item_reminder_state("personal", "phone_reminders", "rem-timed") == (
        [60],
        [60],
    )
    assert store.get_item_reminder_state("personal", "phone_reminders", "rem-allday") == ([60], [])
