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
from waltz.kernel.outbox_drain import OutboxDeliverer, compute_outbox_retry_schedule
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

    next_attempts, next_retry, exhausted = compute_outbox_retry_schedule(
        _make_outbox_record(attempts=0), now
    )
    assert next_attempts == 1
    assert next_retry == now + timedelta(seconds=OUTBOX_INITIAL_BACKOFF_SEC)
    assert exhausted is False

    # High attempt count hits max backoff cap and max attempts exhaustion.
    next_attempts, next_retry, exhausted = compute_outbox_retry_schedule(
        _make_outbox_record(attempts=max(10, OUTBOX_MAX_ATTEMPTS - 1)), now
    )
    assert next_attempts >= OUTBOX_MAX_ATTEMPTS
    assert next_retry == now + timedelta(seconds=OUTBOX_MAX_BACKOFF_SEC)
    assert exhausted is True

    # Next retry crossing expires_at marks exhausted even before max attempts.
    soon_expiry = (now + timedelta(seconds=OUTBOX_INITIAL_BACKOFF_SEC - 1)).isoformat()
    _, _, exhausted_by_ttl = compute_outbox_retry_schedule(
        _make_outbox_record(attempts=0, expires_at=soon_expiry), now
    )
    assert exhausted_by_ttl is True


def test_outbox_initial_retry_expiry_and_success_state_parity() -> None:
    from tests.waltz.kernel._fakes import FakeClock, FakeDelivery, FakeSource, _make_item
    from waltz.kernel.engine import WaltzKernel
    from waltz.kernel.models import RouteConfig
    from waltz.kernel.store import WaltzStore

    clock = FakeClock(datetime(2026, 12, 20, 10, 0, tzinfo=UTC))
    src = FakeSource("gmail", [])
    dlv = FakeDelivery(accept=False)

    with WaltzStore(":memory:") as store:
        kernel = WaltzKernel(
            store=store,
            sources_by_route={"personal": [src]},
            delivery_adapter=dlv,
            clock=clock,
        )
        kernel.bind_route(
            RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
            seed=True,
        )

        # Schedule a due timer + changed item so both timer and item commit paths are exercised.
        timer_id = kernel.add_followup("personal", "Check build", "2026-12-20T10:01:00+00:00")
        clock.advance(minutes=2)
        src.items = [_make_item("gmail", "m-parity-1", "v1", "Parity test")]

        # 1. Initial delivery failure: attempts=0 -> 1, pending, next_retry_at set.
        r1 = kernel.wake_route("personal", trigger="poll")
        assert r1.decision == "DELIVERY_FAILED"
        pending1 = store.list_outbox("personal", status="pending")
        assert len(pending1) == 1
        assert pending1[0].attempts == 1
        assert pending1[0].next_retry_at is not None
        run1 = store.get_run_detail(
            "personal", store.route_status("personal")["recent_runs"][0]["id"]
        )
        assert run1 is not None
        assert run1["trace"]["delivery"]["outbox_status"] == "pending"
        assert run1["trace"]["delivery"]["attempts"] == 1

        # 2. Retry delivery failure: attempts=1 -> 2, still pending.
        clock.advance(minutes=2)
        r2 = kernel.wake_route("personal", trigger="outbox_retry")
        assert r2.decision == "DELIVERY_FAILED"
        pending2 = store.list_outbox("personal", status="pending")
        assert len(pending2) == 1
        assert pending2[0].attempts == 2

        # 3. Retry delivery success: status -> sent, timer marked done.
        clock.advance(minutes=5)
        dlv.accept = True
        r3 = kernel.wake_route("personal", trigger="outbox_retry")
        assert r3.decision == "DELIVERED"
        assert store.list_outbox("personal", status="pending") == []
        sent = store.list_outbox("personal", status="sent")
        assert len(sent) == 1
        assert sent[0].attempts == 3
        timers = store.list_timers("personal", status="done")
        assert [t.id for t in timers] == [timer_id]

        # 4. TTL expiry on retry marks outbox expired.
        dlv.accept = False
        src.items = [
            _make_item("gmail", "m-parity-1", "v1", "Parity test"),
            _make_item("gmail", "m-parity-2", "v1", "Will expire"),
        ]
        r_fail = kernel.wake_route("personal", trigger="poll")
        assert r_fail.decision == "DELIVERY_FAILED"
        clock.advance(hours=7)
        r_exp = kernel.wake_route("personal", trigger="outbox_retry")
        assert r_exp.decision == "OUTBOX_EXPIRED"
        assert store.list_outbox("personal", status="pending") == []
        assert len(store.list_outbox("personal", status="expired")) == 1


def test_outbox_deliverer_direct_retry_only_and_render_validation() -> None:
    from tests.waltz.kernel._fakes import FakeClock, FakeDelivery
    from waltz.kernel.models import RouteConfig
    from waltz.kernel.store import WaltzStore

    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    dlv = FakeDelivery(accept=True)
    route = RouteConfig(route_id="personal", session_key="discord:42", sources=("gmail",))

    with WaltzStore(":memory:") as store:
        store.upsert_route(route, now.isoformat())
        deliverer = OutboxDeliverer(store, delivery_adapter=dlv, clock=clock)

        # No due outbox rows -> SILENT with no_due_outbox skipped_reason.
        res = deliverer.handle_retry_only_wake(
            route,
            started_dt=now,
            started_iso=now.isoformat(),
        )
        assert res.decision == "SILENT"
        assert res.delivered is False

        # Direct render_payload validation checks fail closed.
        assert deliverer.render_payload(0, session_key="discord:42")["error"] == "invalid_outbox_id"
        assert deliverer.render_payload(1, session_key="")["error"] == "session_key_required"
        assert deliverer.render_payload(999, session_key="discord:42")["error"] == "not_found"
