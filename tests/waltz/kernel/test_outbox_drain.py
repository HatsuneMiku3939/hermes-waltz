"""Unit tests for waltz.kernel.outbox_drain helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from waltz.kernel.models import (
    OUTBOX_INITIAL_BACKOFF_SEC,
    OUTBOX_MAX_ATTEMPTS,
    OUTBOX_MAX_BACKOFF_SEC,
    OutboxRecord,
    TimerRecord,
)
from waltz.kernel.outbox_drain import _compute_outbox_retry_schedule
from waltz.kernel.wake_trace import build_outbox_drain_trace


def _make_outbox_record(
    *,
    attempts: int = 0,
    expires_at: str | None = None,
) -> OutboxRecord:
    return OutboxRecord(
        id=1,
        route_id="personal",
        digest_hash="digest-1",
        summary="summary",
        status="pending",
        payload_data={},
        attempts=attempts,
        next_retry_at=None,
        expires_at=expires_at,
        last_error="",
        created_at="2026-12-20T08:00:00+00:00",
        updated_at=None,
    )


def test_build_outbox_drain_trace_structure() -> None:
    timer = TimerRecord(
        id="t-1",
        route_id="personal",
        kind="followup",
        due_at="2026-12-20T09:00:00+00:00",
        title="Follow up",
        payload={},
        status="delivering",
        created_at="2026-12-20T08:00:00+00:00",
    )
    trace = build_outbox_drain_trace(
        triage_mode="full",
        due_timers=[timer],
        delivery_fields={"attempted": True, "delivered": True},
    )
    assert trace["triage"]["mode"] == "full"
    assert trace["triage"]["skipped_reason"] == "outbox_retry"
    assert trace["due_timers"] == [
        {"id": "t-1", "title": "Follow up", "due_at": "2026-12-20T09:00:00+00:00"}
    ]
    assert trace["delivery"] == {"attempted": True, "delivered": True}


def test_compute_outbox_retry_schedule_backoff_cap_and_exhaustion() -> None:
    now = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)

    next_attempts, next_retry, exhausted = _compute_outbox_retry_schedule(
        _make_outbox_record(attempts=0), now
    )
    assert next_attempts == 1
    assert next_retry == now + timedelta(seconds=OUTBOX_INITIAL_BACKOFF_SEC)
    assert exhausted is False

    # High attempt count hits max backoff cap and max attempts exhaustion.
    next_attempts, next_retry, exhausted = _compute_outbox_retry_schedule(
        _make_outbox_record(attempts=max(10, OUTBOX_MAX_ATTEMPTS - 1)), now
    )
    assert next_attempts >= OUTBOX_MAX_ATTEMPTS
    assert next_retry == now + timedelta(seconds=OUTBOX_MAX_BACKOFF_SEC)
    assert exhausted is True

    # Next retry crossing expires_at marks exhausted even before max attempts.
    soon_expiry = (now + timedelta(seconds=OUTBOX_INITIAL_BACKOFF_SEC - 1)).isoformat()
    _, _, exhausted_by_ttl = _compute_outbox_retry_schedule(
        _make_outbox_record(attempts=0, expires_at=soon_expiry), now
    )
    assert exhausted_by_ttl is True
