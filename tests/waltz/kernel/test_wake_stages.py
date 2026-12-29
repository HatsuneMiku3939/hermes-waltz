"""Unit tests for waltz.kernel.wake_stages and vanished-refetch ingestion helpers."""

from __future__ import annotations

from waltz.kernel.ingestion import apply_refetch_result, build_vanished_refetch_fallback
from waltz.kernel.models import InboxItem, RefetchResult, SourceError


def test_build_vanished_refetch_fallback_bounds_error_and_synthesizes_items() -> None:
    candidate = InboxItem(
        source="gmail",
        item_id="msg-1",
        kind="email",
        snapshot_hash="h1",
        metadata={"subject": "Original"},
    )
    long_err = "e" * 300
    source_error, synthesized, diag = build_vanished_refetch_fallback(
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


def test_apply_refetch_result_reconciles_refetched_deleted_and_vanished_items() -> None:
    candidates = [
        InboxItem("gmail", "m-refetch", "email", "h1", {"subject": "Old"}),
        InboxItem("gmail", "m-del", "email", "h2", {"subject": "Deleted"}),
        InboxItem("gmail", "m-miss", "email", "h3", {"subject": "Missing"}),
    ]
    refetched_item = InboxItem("gmail", "m-refetch", "email", "h1-new", {"subject": "Updated"})
    polled_items: list[InboxItem] = []
    source_errors: list[SourceError] = []

    diag = apply_refetch_result(
        "gmail",
        candidates,
        RefetchResult(
            items=[refetched_item],
            deleted_ids=["m-del"],
            error="partial timeout",
        ),
        cap=10,
        started_iso="2026-12-20T10:00:00+00:00",
        polled_items=polled_items,
        source_errors=source_errors,
    )
    assert [item.item_id for item in polled_items] == ["m-refetch", "m-del", "m-miss"]
    assert polled_items[1].metadata["status"] == "deleted"
    assert polled_items[2].metadata["status"] == "vanished"
    assert polled_items[2].metadata["refetch_error"] == "partial timeout"
    assert len(source_errors) == 1
    assert "partial timeout" in source_errors[0].error
    assert diag == {
        "candidates": 3,
        "cap": 10,
        "vanished_refetch_capped": False,
        "refetched": 1,
        "deleted": 1,
        "vanished": 1,
        "error": "partial timeout",
    }
