"""Unit tests for waltz.kernel.wake_stages helpers."""

from __future__ import annotations

from waltz.kernel.models import InboxItem
from waltz.kernel.wake_stages import _build_vanished_refetch_fallback


def test_build_vanished_refetch_fallback_bounds_error_and_synthesizes_items() -> None:
    candidate = InboxItem(
        source="gmail",
        item_id="msg-1",
        kind="email",
        snapshot_hash="h1",
        metadata={"subject": "Original"},
    )
    long_err = "e" * 300
    source_error, synthesized, diag = _build_vanished_refetch_fallback(
        "gmail",
        [candidate],
        cap=5,
        started_iso="2026-12-20T10:00:00+00:00",
        err_msg=long_err,
    )
    assert source_error.source == "gmail"
    assert source_error.error == long_err
    assert len(synthesized) == 1
    assert synthesized[0].item_id == "msg-1"
    assert diag == {
        "candidates": 1,
        "cap": 5,
        "vanished_refetch_capped": False,
        "refetched": 0,
        "deleted": 0,
        "vanished": 1,
        "error": "e" * 200,
    }
