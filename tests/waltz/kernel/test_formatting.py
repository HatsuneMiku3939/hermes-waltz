"""Unit tests for waltz.kernel.formatting."""

from __future__ import annotations

from waltz.kernel.formatting import (
    MAX_BRIEF_ID_CHARS,
    MAX_BRIEF_SOURCE_CHARS,
    extract_item_title,
    extract_linked_item_summary,
    sanitize_single_line,
)
from waltz.kernel.models import InboxItem, TimerRecord


def test_sanitize_single_line_collapses_whitespace_and_truncates() -> None:
    assert sanitize_single_line(None) == ""
    assert sanitize_single_line(123) == ""
    assert sanitize_single_line("  hello\n\tworld  ") == "hello world"
    assert sanitize_single_line("abcdef", max_chars=3) == "abc"
    assert sanitize_single_line("abcdef", max_chars=5) == "ab..."
    assert sanitize_single_line("abc   def", max_chars=6) == "abc..."


def test_extract_item_title_precedence_and_fallback() -> None:
    item = InboxItem(
        source="gmail",
        item_id="msg-1",
        kind="email",
        snapshot_hash="h",
        metadata={"title": "  ", "subject": "  Subject Wins  ", "summary": "Summary"},
    )
    assert extract_item_title(item) == "Subject Wins"

    fallback = InboxItem(
        source="gmail",
        item_id="x" * 200,
        kind="email",
        snapshot_hash="h",
        metadata={"title": None},
    )
    assert extract_item_title(fallback) == "x" * 160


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
    assert extract_linked_item_summary(unlinked) is None

    linked = TimerRecord(
        id="t2",
        route_id="personal",
        kind="followup",
        due_at="2026-12-20T10:00:00+00:00",
        title="Ping",
        payload={},
        status="pending",
        created_at="2026-12-20T09:00:00+00:00",
        item_source="s" * (MAX_BRIEF_SOURCE_CHARS + 10),
        item_id="i" * (MAX_BRIEF_ID_CHARS + 10),
        item_snapshot={"found": True, "metadata": {"subject": "  Follow\nup  "}},
    )
    summary = extract_linked_item_summary(linked)
    assert summary is not None
    assert len(summary["source"]) == MAX_BRIEF_SOURCE_CHARS
    assert len(summary["item_id"]) == MAX_BRIEF_ID_CHARS
    assert summary["found"] is True
    assert summary["title"] == "Follow up"
