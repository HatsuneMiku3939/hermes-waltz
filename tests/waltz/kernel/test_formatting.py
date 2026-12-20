"""Unit tests for waltz.kernel.formatting."""

from __future__ import annotations

from waltz.kernel.formatting import (
    _MAX_BRIEF_ID_CHARS,
    _MAX_BRIEF_SOURCE_CHARS,
    _extract_item_title,
    _extract_linked_item_summary,
    _sanitize_single_line,
)
from waltz.kernel.models import InboxItem, TimerRecord


def test_sanitize_single_line_collapses_whitespace_and_truncates() -> None:
    assert _sanitize_single_line(None) == ""
    assert _sanitize_single_line(123) == ""
    assert _sanitize_single_line("  hello\n\tworld  ") == "hello world"
    assert _sanitize_single_line("abcdef", max_chars=3) == "abc"
    assert _sanitize_single_line("abcdef", max_chars=5) == "ab..."
    assert _sanitize_single_line("abc   def", max_chars=6) == "abc..."


def test_extract_item_title_precedence_and_fallback() -> None:
    item = InboxItem(
        source="gmail",
        item_id="msg-1",
        kind="email",
        snapshot_hash="h",
        metadata={"title": "  ", "subject": "  Subject Wins  ", "summary": "Summary"},
    )
    assert _extract_item_title(item) == "Subject Wins"

    fallback = InboxItem(
        source="gmail",
        item_id="x" * 200,
        kind="email",
        snapshot_hash="h",
        metadata={"title": None},
    )
    assert _extract_item_title(fallback) == "x" * 160


def test_extract_linked_item_summary_handles_present_and_missing_links() -> None:
    unlinked = TimerRecord(
        id="t1",
        route_id="personal",
        kind="followup",
        due_at="2026-12-20T10:00:00+00:00",
        title="Ping",
        payload={},
        status="pending",
        created_at="2026-12-20T09:00:00+00:00",
    )
    assert _extract_linked_item_summary(unlinked) is None

    linked = TimerRecord(
        id="t2",
        route_id="personal",
        kind="followup",
        due_at="2026-12-20T10:00:00+00:00",
        title="Ping",
        payload={},
        status="pending",
        created_at="2026-12-20T09:00:00+00:00",
        item_source="s" * (_MAX_BRIEF_SOURCE_CHARS + 10),
        item_id="i" * (_MAX_BRIEF_ID_CHARS + 10),
        item_snapshot={"found": True, "metadata": {"subject": "  Follow\nup  "}},
    )
    summary = _extract_linked_item_summary(linked)
    assert summary is not None
    assert len(summary["source"]) == _MAX_BRIEF_SOURCE_CHARS
    assert len(summary["item_id"]) == _MAX_BRIEF_ID_CHARS
    assert summary["found"] is True
    assert summary["title"] == "Follow up"
