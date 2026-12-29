"""Tests for canonical item lifecycle resolution and kernel inactive-item filtering."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from waltz.kernel.engine import WaltzKernel
from waltz.kernel.ingestion import (
    SourcePollOutcome,
    synthesize_deleted_item,
    synthesize_vanished_item,
)
from waltz.kernel.lifecycle import (
    extract_item_lifecycle,
    is_item_inactive,
    normalize_item_lifecycle,
)
from waltz.kernel.models import (
    InboxItem,
    RouteConfig,
    TriageDecision,
    compute_snapshot_hash,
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
    def __init__(self, name: str, items: list[InboxItem]) -> None:
        self.name = name
        self.items = list(items)
        self.last_poll_truncated = False

    def poll(self) -> tuple[list[InboxItem], str | None]:
        return list(self.items), None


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


def test_normalize_and_extract_item_lifecycle() -> None:
    assert normalize_item_lifecycle("active") == "active"
    assert normalize_item_lifecycle(" Completed ") == "completed"
    assert normalize_item_lifecycle("canceled") == "cancelled"
    assert normalize_item_lifecycle("CANCELLED") == "cancelled"
    assert normalize_item_lifecycle("archived") == "archived"
    assert normalize_item_lifecycle("deleted") == "deleted"
    assert normalize_item_lifecycle("vanished") is None
    assert normalize_item_lifecycle("done") is None
    assert normalize_item_lifecycle("") is None
    assert normalize_item_lifecycle(None) is None

    # Explicit lifecycle takes precedence over status.
    assert extract_item_lifecycle({"lifecycle": "active", "status": "completed"}) == "active"
    assert is_item_inactive({"lifecycle": "active", "status": "completed"}) is False
    assert extract_item_lifecycle({"lifecycle": "completed", "status": "완료"}) == "completed"
    assert is_item_inactive({"lifecycle": "completed", "status": "완료"}) is True
    assert extract_item_lifecycle({"lifecycle": "unknown", "status": "completed"}) == "completed"

    # Fallback inference from status.
    for raw_status, expected in (
        ("completed", "completed"),
        ("COMPLETED", "completed"),
        ("cancelled", "cancelled"),
        ("canceled", "cancelled"),
        ("archived", "archived"),
        ("deleted", "deleted"),
        ("removed", "deleted"),
        ("vanished", "deleted"),
    ):
        assert extract_item_lifecycle({"status": raw_status}) == expected
        assert is_item_inactive({"status": raw_status}) is True

    # Active or unknown statuses default to active.
    for raw_status in ("", "confirmed", "tentative", "needsAction", "started", "In Review"):
        assert extract_item_lifecycle({"status": raw_status}) == "active"
        assert is_item_inactive({"status": raw_status}) is False

    assert extract_item_lifecycle(None) == "active"
    assert is_item_inactive(None) is False


def test_synthesized_deleted_and_vanished_items_set_deleted_lifecycle() -> None:
    stored = _make_item(
        "googletasks", "t1", "google_task", {"title": "Task", "status": "needsAction"}
    )
    deleted = synthesize_deleted_item(stored, "2026-12-21T10:00:00+00:00")
    assert deleted.metadata["status"] == "deleted"
    assert deleted.metadata["lifecycle"] == "deleted"
    assert is_item_inactive(deleted.metadata) is True

    vanished = synthesize_vanished_item(stored, "2026-12-21T10:00:00+00:00")
    assert vanished.metadata["status"] == "vanished"
    assert vanished.metadata["lifecycle"] == "deleted"
    assert is_item_inactive(vanished.metadata) is True


def test_store_and_briefing_exclude_completed_and_archived_and_preserve_stale_status(
    tmp_path: Path,
) -> None:
    store = WaltzStore(tmp_path / "waltz.db")
    now = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)  # 09:00 JST
    clock = _FixedClock(now)
    route = RouteConfig(
        route_id="personal",
        session_key="discord:chan-1",
        timezone="Asia/Tokyo",
        sources=("googlecalendar", "googletasks", "linear", "notion"),
        settings={"triage_enabled": False},
    )

    active_mtg = _make_item(
        "googlecalendar",
        "mtg-active",
        "calendar_event",
        {
            "summary": "Sync",
            "start": "2026-12-21T11:00:00+09:00",
            "status": "tentative",
        },
    )
    cancelled_mtg = _make_item(
        "googlecalendar",
        "mtg-cancelled",
        "calendar_event",
        {
            "summary": "Cancelled Sync",
            "start": "2026-12-21T12:00:00+09:00",
            "status": "cancelled",
        },
    )
    override_active = _make_item(
        "notion",
        "not-override",
        "notion_db_item",
        {
            "title": "Reopened item",
            "due_at": "2026-12-21",
            "status": "completed",
            "lifecycle": "active",
        },
    )
    completed_task = _make_item(
        "googletasks",
        "gt-done",
        "google_task",
        {
            "title": "Done task",
            "due_at": "2026-12-21",
            "status": "completed",
        },
    )
    archived_issue = _make_item(
        "linear",
        "lin-arch",
        "linear_issue",
        {
            "title": "Archived issue",
            "due_at": "2026-12-21",
            "status": "archived",
        },
    )
    archived_no_due = _make_item(
        "notion",
        "not-arch",
        "notion_db_item",
        {
            "title": "Old note",
            "status": "archived",
        },
    )

    all_items = [
        active_mtg,
        cancelled_mtg,
        override_active,
        completed_task,
        archived_issue,
        archived_no_due,
    ]
    kernel = WaltzKernel(
        store,
        sources_by_route={
            "personal": [
                _StaticSource("googlecalendar", [active_mtg, cancelled_mtg]),
                _StaticSource("googletasks", [completed_task]),
                _StaticSource("linear", [archived_issue]),
                _StaticSource("notion", [override_active, archived_no_due]),
            ]
        },
        clock=clock,
    )
    kernel.bind_route(route, seed=True)

    # list_latest_poll_items excludes completed/archived items.
    assert store.list_latest_poll_items("personal", "googletasks") == []
    assert store.list_latest_poll_items("personal", "linear") == []
    assert [i.item_id for i in store.list_latest_poll_items("personal", "notion")] == [
        "not-override"
    ]

    # list_active_future_items excludes inactive items.
    future_cal = store.list_active_future_items(
        "personal",
        "googlecalendar",
        kind="calendar_event",
        after_utc=now,
        before_utc=now + timedelta(hours=24),
    )
    assert [i.item_id for i in future_cal] == ["mtg-active"]

    # build_reference_context excludes completed/archived and preserves status + lifecycle.
    ref_ctx = store.build_reference_context(
        "personal",
        changed_items=[],
        now_utc=now,
        lookahead_hours=24,
        route_timezone="Asia/Tokyo",
    )
    ref_by_id = {entry["item_id"]: entry for entry in ref_ctx["upcoming_items"]}
    assert set(ref_by_id) == {"mtg-active", "not-override"}
    assert ref_by_id["mtg-active"]["status"] == "tentative"
    assert ref_by_id["not-override"]["lifecycle"] == "active"

    # Live Daily Brief excludes completed/archived from both upcoming and active_inbox_items.
    from waltz.kernel.briefing import build_daily_brief_context

    brief = build_daily_brief_context(
        store,
        route,
        now,
        polled_items=all_items,
        source_errors=[],
    )
    assert {e["item_id"] for e in brief["upcoming_events"]} == {"mtg-active", "not-override"}
    assert brief["active_inbox_items"] == []

    # Stale cached fallback preserves display status and honors explicit lifecycle="active",
    # without leaking internal lifecycle into final sanitized brief output.
    stale_brief = build_daily_brief_context(
        store,
        route,
        now,
        polled_items=[],
        source_errors=[],
        poll_outcomes=[
            SourcePollOutcome("googlecalendar", ok=False, truncated=False, lookahead_hours=24),
            SourcePollOutcome("googletasks", ok=False, truncated=False, lookahead_hours=None),
            SourcePollOutcome("linear", ok=False, truncated=False, lookahead_hours=None),
            SourcePollOutcome("notion", ok=False, truncated=False, lookahead_hours=None),
        ],
    )
    stale_by_id = {e["item_id"]: e for e in stale_brief["upcoming_events"]}
    assert set(stale_by_id) == {"mtg-active", "not-override"}
    assert stale_by_id["mtg-active"]["status"] == "tentative"
    assert "lifecycle" not in stale_by_id["not-override"]


def test_transition_wake_emits_raw_status_and_remind_before_skips_inactive(
    tmp_path: Path,
) -> None:
    store = WaltzStore(tmp_path / "waltz.db")
    now = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)  # 09:00 JST
    clock = _FixedClock(now)
    delivery = _RecordingDelivery()
    route = RouteConfig(
        route_id="personal",
        session_key="discord:chan-1",
        timezone="Asia/Tokyo",
        sources=("linear",),
        settings={"triage_enabled": True},
    )

    active_issue = _make_item(
        "linear",
        "lin-1",
        "linear_issue",
        {
            "title": "Deploy patch",
            "due_at": "2026-12-21T11:00:00+09:00",
            "status": "started",
        },
    )
    src = _StaticSource("linear", [active_issue])
    flt = _StaticFilter(
        TriageDecision(
            should_notify=False,
            urgency="low",
            reason="remind later",
            brief_hint="",
            remind_before={"lin-1": [60]},
        )
    )
    kernel = WaltzKernel(
        store,
        sources_by_route={"personal": [src]},
        filter_port=flt,
        delivery_adapter=delivery,
        clock=clock,
    )
    kernel.bind_route(route, seed=True)

    # Transition active -> completed must still emit a wake with raw status preserved,
    # and triage cannot persist new remind_before onto the now-completed item.
    completed_issue = _make_item(
        "linear",
        "lin-1",
        "linear_issue",
        {
            "title": "Deploy patch",
            "due_at": "2026-12-21T11:00:00+09:00",
            "status": "completed",
        },
    )
    src.items = [completed_issue]
    flt._decision = TriageDecision(
        should_notify=True,
        urgency="normal",
        reason="issue completed",
        brief_hint="Deploy patch completed",
        remind_before={"lin-1": [60]},
    )
    res1 = kernel.wake_route("personal", trigger="poll")
    assert res1.decision == "DELIVERED"
    rendered = kernel.render_outbox_payload(1, session_key="discord:chan-1")
    assert rendered["ok"] is True
    assert '"status": "completed"' in rendered["payload"]
    assert store.get_item_reminder_state("personal", "linear", "lin-1") == ([], [])

    # Even if remind_before was previously stored, evaluation skips the completed item.
    store.set_item_remind_before("personal", "linear", "lin-1", [60])
    clock.advance(timedelta(hours=1))  # 10:00 JST (60m before 11:00 JST)
    res2 = kernel.wake_route("personal", trigger="poll")
    assert res2.decision == "SILENT"
