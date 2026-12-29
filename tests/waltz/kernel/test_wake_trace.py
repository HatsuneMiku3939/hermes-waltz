"""Unit tests for waltz.kernel.wake_trace."""

from __future__ import annotations

from waltz.kernel.models import InboxItem, TimerRecord
from waltz.kernel.wake_trace import (
    MAX_TRACE_ITEMS,
    build_initial_wake_trace,
    build_triage_ran_trace,
)


def _item(item_id: str, title: str = "Title") -> InboxItem:
    return InboxItem(
        source="gmail",
        item_id=item_id,
        kind="email",
        snapshot_hash=f"hash-{item_id}",
        metadata={"title": title, "timestamp": "2026-12-20T09:00:00Z", "unread": True},
    )


def test_build_initial_wake_trace_caps_items_and_merges_metadata() -> None:
    polled = [_item(f"m-{idx}", f"Subject {idx}") for idx in range(MAX_TRACE_ITEMS + 5)]
    timer = TimerRecord(
        id="t-1",
        route_id="personal",
        kind="followup",
        due_at="2026-12-20T12:00:00+00:00",
        title="Follow up",
        payload={},
        status="pending",
        created_at="2026-12-20T08:00:00+00:00",
    )
    trace = build_initial_wake_trace(
        sources_polled=["gmail"],
        polled_items=polled,
        due_timers=[timer],
        seed=False,
        item_statuses={("gmail", "m-0"): "changed"},
        remind_due_meta={("gmail", "m-1"): {"status": "remind_due", "triggered_offsets": [15]}},
        vanished_diagnostics={"gmail": {"candidates": 1, "vanished": 1}},
        triage_mode="full",
        workspace_dir="/srv/work",
    )
    assert trace["fetched_count"] == MAX_TRACE_ITEMS + 5
    assert len(trace["items"]) == MAX_TRACE_ITEMS
    assert trace["items"][0]["status"] == "changed"
    assert trace["items"][1]["status"] == "remind_due"
    assert trace["items"][1]["triggered_offsets"] == [15]
    assert trace["items"][2]["status"] == "unchanged"
    assert trace["triage"]["workspace_dir"] == "/srv/work"
    assert trace["vanished_refetch"] == {"gmail": {"candidates": 1, "vanished": 1}}
    assert len(trace["due_timers"]) == 1

    seeded = build_initial_wake_trace(
        sources_polled=["gmail"],
        polled_items=[polled[0]],
        due_timers=[],
        seed=True,
        item_statuses={("gmail", "m-0"): "changed"},
        remind_due_meta={},
        vanished_diagnostics={},
        triage_mode="light",
        workspace_dir="",
    )
    assert seeded["items"][0]["status"] == "seeded"
    assert "vanished_refetch" not in seeded
    assert "workspace_dir" not in seeded["triage"]


def test_build_triage_ran_trace_formats_remind_before_and_optional_fields() -> None:
    trace = build_triage_ran_trace(
        mode="full",
        model="gpt-5",
        provider="openai",
        notify=True,
        urgency="high",
        reason="Urgent",
        selected_item_ids=["m-1"],
        ref_ctx_counts={"upcoming_items": 2, "related_items": 1, "pending_timers": 0},
        workspace_dir="/srv/work",
        remind_before_map={"ev-1": [60, 15]},
    )
    assert trace["ran"] is True
    assert trace["model"] == "gpt-5"
    assert trace["provider"] == "openai"
    assert trace["workspace_dir"] == "/srv/work"
    assert trace["remind_before"] == {"ev-1": ["1h", "15m"]}

    minimal = build_triage_ran_trace(
        mode="light",
        model="",
        provider="",
        notify=False,
        urgency="low",
        reason="Quiet",
        selected_item_ids=[],
        ref_ctx_counts={},
        workspace_dir="",
    )
    assert minimal["model"] is None
    assert minimal["provider"] is None
    assert "remind_before" not in minimal
    assert "workspace_dir" not in minimal
