"""Tests for M3 source time/all_day normalization and source-to-kernel integration."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import RouteConfig, compute_snapshot_hash
from waltz.kernel.schedule import extract_remind_before_target
from waltz.kernel.store import WaltzStore
from waltz.sources.googlecalendar import GoogleCalendarSource
from waltz.sources.googletasks import GoogleTasksSource
from waltz.sources.linear import LinearSource
from waltz.sources.notion import NotionSource
from waltz.sources.phone import PhoneCalendarSource, PhoneRemindersSource


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now_utc(self) -> datetime:
        return self._now


class _StubConnector:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        return self._payload


class _StubPluginPort:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        return self._payload


def test_google_tasks_normalizes_utc_midnight_without_tz_shift_and_keeps_hash() -> None:
    clock = _FixedClock(datetime(2026, 12, 21, 16, 0, tzinfo=UTC))
    raw_due = "2026-12-21T00:00:00.000Z"
    src = GoogleTasksSource(
        connector=_StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "tasks": [
                            {
                                "id": "t1",
                                "tasklist_id": "list1",
                                "title": "File report",
                                "status": "needsAction",
                                "updated": "2026-12-20T12:00:00Z",
                                "due": raw_due,
                                "parent": "",
                                "notes": "",
                            }
                        ]
                    },
                }
            }
        ),
        clock=clock,
    )
    items, err = src.poll()
    assert err is None
    assert len(items) == 1
    item = items[0]
    assert item.metadata["due_at"] == "2026-12-21"
    assert item.metadata["all_day"] is True
    assert extract_remind_before_target(item.metadata) is None
    # Snapshot hash remains identical to pre-M3 hash using raw due string.
    expected_hash = compute_snapshot_hash(
        {
            "id": "t1",
            "tasklist_id": "list1",
            "updated": "2026-12-20T12:00:00Z",
            "status": "needsAction",
            "title": "File report",
            "due": raw_due,
            "parent": "",
        }
    )
    assert item.snapshot_hash == expected_hash


def test_phone_reminders_and_calendar_normalization_and_hash_stability() -> None:
    clock = _FixedClock(datetime(2026, 12, 21, 1, 0, tzinfo=UTC))

    # All-day reminder carrying both UTC-converted due and explicit due_date prefers due_date.
    rem_src = PhoneRemindersSource(
        plugin_port=_StubPluginPort(
            {
                "status": "succeeded",
                "result": {
                    "reminders": [
                        {
                            "id": "r-allday",
                            "title": "Renew license",
                            "due": "2026-12-20T15:00:00Z",
                            "due_date": "2026-12-21",
                            "all_day": True,
                            "list": "Personal",
                            "list_id": "l1",
                            "priority": 1,
                        },
                        {
                            "id": "r-timed",
                            "title": "Call dentist",
                            "due": "2026-12-21T10:30:00+09:00",
                            "due_date": "",
                            "all_day": False,
                            "list": "Personal",
                            "list_id": "l1",
                            "priority": 0,
                        },
                    ]
                },
            }
        ),
        clock=clock,
    )
    rem_items, rem_err = rem_src.poll()
    assert rem_err is None
    by_id = {item.item_id: item for item in rem_items}
    assert by_id["r-allday"].metadata["due_at"] == "2026-12-21"
    assert by_id["r-allday"].metadata["due"] == "2026-12-20T15:00:00Z"
    assert by_id["r-allday"].metadata["due_date"] == "2026-12-21"
    assert by_id["r-allday"].metadata["all_day"] is True
    assert by_id["r-allday"].snapshot_hash == compute_snapshot_hash(
        {
            "id": "r-allday",
            "title": "Renew license",
            "timestamp": "2026-12-20T15:00:00Z",
            "list": "Personal",
            "list_id": "l1",
            "priority": "1",
            "all_day": True,
        }
    )
    assert by_id["r-timed"].metadata["due_at"] == "2026-12-21T10:30:00+09:00"
    assert by_id["r-timed"].metadata["all_day"] is False

    # Phone calendar date-only sets all_day=True while keeping timestamp=start and hash.
    cal_src = PhoneCalendarSource(
        plugin_port=_StubPluginPort(
            {
                "status": "succeeded",
                "result": {
                    "events": [
                        {
                            "id": "c-allday",
                            "title": "Company Offsite",
                            "start": "2026-12-21",
                            "end": "2026-12-22",
                            "location": "Seoul",
                        }
                    ]
                },
            }
        ),
        clock=clock,
    )
    cal_items, cal_err = cal_src.poll()
    assert cal_err is None
    assert cal_items[0].metadata["all_day"] is True
    assert cal_items[0].metadata["timestamp"] == "2026-12-21"
    assert cal_items[0].snapshot_hash == compute_snapshot_hash(
        {
            "id": "c-allday",
            "summary": "Company Offsite",
            "start": "2026-12-21",
            "end": "2026-12-22",
            "location": "Seoul",
        }
    )


def test_gcal_linear_notion_all_day_flags_and_end_to_end_la_timezone(tmp_path: Path) -> None:
    # 2026-12-21 16:00Z == 2026-12-21 08:00 PST in America/Los_Angeles.
    now = datetime(2026, 12, 21, 16, 0, tzinfo=UTC)
    clock = _FixedClock(now)

    gcal_src = GoogleCalendarSource(
        connector=_StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "items": [
                            {
                                "id": "gc-1",
                                "updated": "2026-12-20T00:00:00Z",
                                "status": "confirmed",
                                "summary": "Winter Solstice",
                                "start": {"date": "2026-12-21"},
                                "end": {"date": "2026-12-22"},
                            }
                        ]
                    },
                }
            }
        ),
        clock=clock,
    )
    gtasks_src = GoogleTasksSource(
        connector=_StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "tasks": [
                            {
                                "id": "gt-1",
                                "tasklist_id": "tl-1",
                                "title": "Ship release",
                                "status": "needsAction",
                                "updated": "2026-12-20T10:00:00Z",
                                "due": "2026-12-21T00:00:00.000Z",
                            }
                        ]
                    },
                }
            }
        ),
        clock=clock,
    )
    linear_src = LinearSource(
        connector=_StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "issues": {
                            "nodes": [
                                {
                                    "id": "lin-1",
                                    "identifier": "ENG-42",
                                    "title": "Close sprint bug",
                                    "updatedAt": "2026-12-20T10:00:00Z",
                                    "dueDate": "2026-12-21",
                                    "state": {"name": "In Progress", "type": "started"},
                                }
                            ],
                            "pageInfo": {"hasNextPage": False},
                        }
                    },
                }
            }
        ),
        assignee_id="",
        clock=clock,
    )
    notion_src = NotionSource(
        connector=_StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "results": [
                            {
                                "id": "not-allday",
                                "last_edited_time": "2026-12-20T10:00:00Z",
                                "created_time": "2026-12-19T10:00:00Z",
                                "properties": {
                                    "Name": {
                                        "type": "title",
                                        "title": [{"plain_text": "Blog draft"}],
                                    },
                                    "Due": {"type": "date", "date": {"start": "2026-12-21"}},
                                },
                            },
                            {
                                "id": "not-timed",
                                "last_edited_time": "2026-12-20T10:00:00Z",
                                "created_time": "2026-12-19T10:00:00Z",
                                "properties": {
                                    "Name": {
                                        "type": "title",
                                        "title": [{"plain_text": "Timed review"}],
                                    },
                                    "Due": {
                                        "type": "date",
                                        "date": {"start": "2026-12-21T10:00:00-08:00"},
                                    },
                                },
                            },
                        ],
                        "has_more": False,
                    },
                }
            }
        ),
        database_ids=["12345678-1234-1234-1234-1234567890ab"],
        due_property="Due",
        clock=clock,
    )
    rem_src = PhoneRemindersSource(
        plugin_port=_StubPluginPort(
            {
                "status": "succeeded",
                "result": {
                    "reminders": [
                        {
                            "id": "rem-1",
                            "title": "Buy gift",
                            "due_date": "2026-12-21",
                            "all_day": True,
                        }
                    ]
                },
            }
        ),
        clock=clock,
    )

    all_sources = [gcal_src, gtasks_src, linear_src, notion_src, rem_src]
    polled_items = []
    for src in all_sources:
        items, err = src.poll()
        assert err is None
        polled_items.extend(items)

    by_id = {item.item_id: item for item in polled_items}
    assert by_id["gc-1"].metadata["all_day"] is True
    assert by_id["tl-1/gt-1"].metadata["all_day"] is True
    assert by_id["tl-1/gt-1"].metadata["due_at"] == "2026-12-21"
    assert by_id["lin-1"].metadata["all_day"] is True
    assert by_id["not-allday"].metadata["all_day"] is True
    assert "all_day" not in by_id["not-timed"].metadata
    assert by_id["rem-1"].metadata["due_at"] == "2026-12-21"

    # End-to-end kernel verification in America/Los_Angeles (UTC-8).
    store = WaltzStore(tmp_path / "waltz.db")
    route = RouteConfig(
        route_id="la-personal",
        session_key="discord:chan-la",
        timezone="America/Los_Angeles",
        sources=("googlecalendar", "googletasks", "linear", "notion", "phone_reminders"),
        settings={"triage_enabled": False},
    )
    kernel = WaltzKernel(
        store,
        sources_by_route={"la-personal": all_sources},
        clock=clock,
    )
    kernel.bind_route(route, seed=True)

    ref_ctx = store.build_reference_context(
        "la-personal",
        changed_items=[],
        now_utc=now,
        lookahead_hours=24,
        max_upcoming=10,
        route_timezone="America/Los_Angeles",
    )
    ref_by_id = {entry["item_id"]: entry for entry in ref_ctx["upcoming_items"]}
    # Timed Notion item sorts first on the same day, followed by all 5 all-day items.
    assert ref_ctx["upcoming_items"][0]["item_id"] == "not-timed"
    for item_id in ("gc-1", "tl-1/gt-1", "lin-1", "not-allday", "rem-1"):
        assert ref_by_id[item_id]["all_day"] is True

    from waltz.kernel.briefing import build_daily_brief_context

    brief_ctx = build_daily_brief_context(
        store,
        route,
        now,
        polled_items=polled_items,
        source_errors=[],
    )
    brief_by_id = {entry["item_id"]: entry for entry in brief_ctx["upcoming_events"]}
    assert brief_ctx["upcoming_events"][0]["item_id"] == "not-timed"
    for item_id in ("gc-1", "tl-1/gt-1", "lin-1", "not-allday", "rem-1"):
        assert brief_by_id[item_id]["all_day"] is True
        assert extract_remind_before_target(by_id[item_id].metadata) is None
    assert extract_remind_before_target(by_id["not-timed"].metadata) is not None
