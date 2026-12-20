"""Offline unit tests for per-route delivery health, daily-brief guard, and Stage 4/5 re-read."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from dashboard.plugin_api import WaltzDashboardService
from tests.waltz.kernel._fakes import FakeClock, FakeDelivery, FakeSource
from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import (
    DELIVERY_UNREACHABLE_FAILURE_THRESHOLD,
    InboxItem,
    RouteConfig,
    TriageDecision,
    compute_snapshot_hash,
)
from waltz.kernel.scheduler import ScheduledWake, WaltzScheduler
from waltz.kernel.store import WaltzStore, format_utc_timestamp


class _MutatingFilter:
    """Fake filter that invokes a callback during Stage 3 triage to simulate concurrent DB edits."""

    def __init__(self, decision: TriageDecision, on_triage: Any) -> None:
        self._decision = decision
        self._on_triage = on_triage

    def triage(
        self,
        route_id: str,
        items: list[InboxItem],
        context_summary: str,
    ) -> TriageDecision:
        del route_id, items, context_summary
        self._on_triage()
        return self._decision


class TestDeliveryHealth(unittest.TestCase):
    def test_legacy_routes_table_migrates_delivery_health_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy.db"
            conn = sqlite3.connect(str(db_path))
            try:
                conn.executescript(
                    """
                    CREATE TABLE routes (
                        route_id TEXT PRIMARY KEY,
                        session_key TEXT NOT NULL,
                        sources_json TEXT NOT NULL,
                        poll_interval_sec INTEGER NOT NULL DEFAULT 600,
                        daily_brief_time TEXT,
                        timezone TEXT NOT NULL DEFAULT 'UTC',
                        last_daily_brief_date TEXT,
                        seeded_at TEXT,
                        updated_at TEXT NOT NULL,
                        settings_json TEXT NOT NULL DEFAULT '{}',
                        pending_manual_wake INTEGER NOT NULL DEFAULT 0
                    );
                    INSERT INTO routes (
                        route_id, session_key, sources_json, poll_interval_sec,
                        timezone, updated_at
                    ) VALUES (
                        'personal', 'discord:thread:1', '["gmail"]', 600,
                        'UTC', '2026-12-19T00:00:00+00:00'
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

            with WaltzStore(db_path) as store:
                health = store.route_status("personal")["delivery_health"]
                self.assertEqual(health["status"], "healthy")
                self.assertFalse(health["warning"])
                self.assertFalse(health["awaiting_verification"])
                self.assertEqual(health["consecutive_failures"], 0)
                self.assertEqual(health["expired_outbox_count"], 0)
                self.assertIsNone(health["warning_message"])
                self.assertIsNone(health["rebind_hint"])

    def test_delivery_health_transitions_healthy_degraded_unreachable_and_clears_on_ok(
        self,
    ) -> None:
        t0 = datetime(2026, 12, 20, 8, 0, 0, tzinfo=UTC)
        with WaltzStore(":memory:") as store:
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="discord:1"),
                format_utc_timestamp(t0),
            )
            record = store.enqueue_outbox(
                "personal",
                digest_hash="hash-1",
                summary="alert 1",
                payload_data={"trigger": "poll"},
                now_iso=format_utc_timestamp(t0),
                expires_at=format_utc_timestamp(t0 + timedelta(hours=6)),
                items=[],
                timer_ids=[],
            )
            assert record is not None

            # Failures 1 and 2 -> degraded, no warning yet.
            for attempt in range(1, DELIVERY_UNREACHABLE_FAILURE_THRESHOLD):
                ts = format_utc_timestamp(t0 + timedelta(minutes=attempt))
                store.mark_outbox_retry(
                    "personal",
                    record.id,
                    next_retry_at=format_utc_timestamp(t0 + timedelta(minutes=attempt + 1)),
                    last_error=f"fail {attempt}",
                    now_iso=ts,
                )
                health = store.route_status("personal")["delivery_health"]
                self.assertEqual(health["status"], "degraded")
                self.assertFalse(health["warning"])
                self.assertEqual(health["consecutive_failures"], attempt)
                self.assertEqual(health["last_error"], f"fail {attempt}")
                self.assertIsNone(health["warning_message"])

            # Failure 3 -> unreachable, warning=True.
            t3 = format_utc_timestamp(t0 + timedelta(minutes=3))
            store.mark_outbox_retry(
                "personal",
                record.id,
                next_retry_at=format_utc_timestamp(t0 + timedelta(minutes=6)),
                last_error="Delivery adapter returned False",
                now_iso=t3,
            )
            health = store.route_status("personal")["delivery_health"]
            self.assertEqual(health["status"], "unreachable")
            self.assertTrue(health["warning"])
            self.assertFalse(health["awaiting_verification"])
            self.assertEqual(health["consecutive_failures"], DELIVERY_UNREACHABLE_FAILURE_THRESHOLD)
            self.assertEqual(health["expired_outbox_count"], 0)
            self.assertEqual(health["pending_outbox_count"], 1)
            self.assertIn("personal", health["warning_message"] or "")
            self.assertIn("waltz_bind", health["rebind_hint"] or "")

            # Delivery succeeds -> counters reset and warning clears automatically.
            t4 = format_utc_timestamp(t0 + timedelta(minutes=7))
            store.mark_outbox_sent(
                "personal",
                record.id,
                items=[],
                timer_ids=[],
                now_iso=t4,
            )
            health = store.route_status("personal")["delivery_health"]
            self.assertEqual(health["status"], "healthy")
            self.assertFalse(health["warning"])
            self.assertEqual(health["consecutive_failures"], 0)
            self.assertEqual(health["expired_outbox_count"], 0)
            self.assertEqual(health["last_ok_at"], t4)
            self.assertEqual(health["last_error"], "")
            self.assertIsNone(health["warning_message"])

    def test_exhausted_retry_and_ttl_expiry_increment_expired_counter_and_survive_pruning(
        self,
    ) -> None:
        t0 = datetime(2026, 12, 1, 8, 0, 0, tzinfo=UTC)
        with WaltzStore(":memory:") as store:
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="discord:1"),
                format_utc_timestamp(t0),
            )
            rec1 = store.enqueue_outbox(
                "personal",
                digest_hash="hash-exhaust",
                summary="exhaust",
                payload_data={"trigger": "poll"},
                now_iso=format_utc_timestamp(t0),
                expires_at=format_utc_timestamp(t0 + timedelta(hours=6)),
                items=[],
                timer_ids=[],
            )
            assert rec1 is not None
            # Single exhausted attempt -> status becomes expired & unreachable immediately.
            store.mark_outbox_retry(
                "personal",
                rec1.id,
                next_retry_at=None,
                last_error="channel gone",
                now_iso=format_utc_timestamp(t0 + timedelta(minutes=1)),
                exhausted=True,
            )
            health = store.route_status("personal")["delivery_health"]
            self.assertEqual(health["status"], "unreachable")
            self.assertTrue(health["warning"])
            self.assertEqual(health["consecutive_failures"], 1)
            self.assertEqual(health["expired_outbox_count"], 1)

            # A second row expires via TTL (expire_stale_outbox) with empty last_error.
            rec2 = store.enqueue_outbox(
                "personal",
                digest_hash="hash-ttl",
                summary="ttl",
                payload_data={"trigger": "poll"},
                now_iso=format_utc_timestamp(t0 + timedelta(minutes=2)),
                expires_at=format_utc_timestamp(t0 + timedelta(hours=1)),
                items=[],
                timer_ids=[],
            )
            assert rec2 is not None
            expired = store.expire_stale_outbox(
                "personal",
                t0 + timedelta(hours=2),
                format_utc_timestamp(t0 + timedelta(hours=2)),
            )
            self.assertEqual(len(expired), 1)
            health = store.route_status("personal")["delivery_health"]
            self.assertEqual(health["expired_outbox_count"], 2)
            self.assertIn("expired", health["last_error"].lower())

            # History pruning removes old expired outbox rows, but route health persists.
            pruned = store.prune_history(retention_days=7, now_utc=t0 + timedelta(days=30))
            self.assertEqual(pruned["outbox"], 2)
            health_after_prune = store.route_status("personal")["delivery_health"]
            self.assertEqual(health_after_prune["status"], "unreachable")
            self.assertTrue(health_after_prune["warning"])
            self.assertEqual(health_after_prune["expired_outbox_count"], 2)

            # Legacy commit_delivery also clears route delivery health.
            store.commit_delivery(
                "personal",
                items=[],
                timer_ids=[],
                digest_hash="hash-ok",
                summary="ok",
                now_iso=format_utc_timestamp(t0 + timedelta(days=30, minutes=1)),
            )
            health_cleared = store.route_status("personal")["delivery_health"]
            self.assertEqual(health_cleared["status"], "healthy")
            self.assertFalse(health_cleared["warning"])
            self.assertEqual(health_cleared["expired_outbox_count"], 0)
            self.assertEqual(health_cleared["consecutive_failures"], 0)

    def test_dashboard_overview_exposes_delivery_health(self) -> None:
        t0 = datetime(2026, 12, 20, 8, 0, 0, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "waltz.db"
            with WaltzStore(db_path) as store:
                store.upsert_route(
                    RouteConfig(route_id="personal", session_key="discord:1"),
                    format_utc_timestamp(t0),
                )
                rec = store.enqueue_outbox(
                    "personal",
                    digest_hash="h-dash",
                    summary="s",
                    payload_data={"trigger": "poll"},
                    now_iso=format_utc_timestamp(t0),
                    expires_at=format_utc_timestamp(t0 + timedelta(hours=6)),
                    items=[],
                    timer_ids=[],
                )
                assert rec is not None
                store.mark_outbox_retry(
                    "personal",
                    rec.id,
                    next_retry_at=None,
                    last_error="gone",
                    now_iso=format_utc_timestamp(t0 + timedelta(minutes=1)),
                    exhausted=True,
                )

            svc = WaltzDashboardService(db_path=db_path)
            overview = svc.overview()
            self.assertEqual(len(overview["routes"]), 1)
            health = overview["routes"][0]["delivery_health"]
            self.assertEqual(health["status"], "unreachable")
            self.assertTrue(health["warning"])
            self.assertEqual(health["expired_outbox_count"], 1)

    def test_is_daily_brief_due_suppresses_hot_loop_while_brief_is_pending_or_expired(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 8, 0, 0, tzinfo=UTC))
        with WaltzStore(":memory:") as store:
            delivery = FakeDelivery(accept=False)
            kernel = WaltzKernel(store, delivery_adapter=delivery, clock=clock)
            scheduler = WaltzScheduler(store, clock=clock)
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    poll_interval_sec=600,
                    daily_brief_time="08:00",
                    timezone="UTC",
                ),
                seed=False,
            )
            store.mark_seeded("personal", format_utc_timestamp(clock.now_utc()))
            self.assertTrue(scheduler.is_daily_brief_due("personal"))

            # First daily_brief wake fails delivery and enqueues pending outbox row.
            res = kernel.wake_route("personal", trigger="daily_brief", force_brief=True)
            self.assertEqual(res.decision, "DELIVERY_FAILED")

            # 30s later: is_daily_brief_due must be False so scheduler does not hot-loop.
            clock.advance(seconds=30)
            self.assertFalse(scheduler.is_daily_brief_due("personal"))
            self.assertEqual(scheduler.due_wakes(), [])

            # At 60s backoff: outbox_retry fires (not daily_brief).
            clock.advance(seconds=30)
            self.assertFalse(scheduler.is_daily_brief_due("personal"))
            self.assertEqual(
                scheduler.due_wakes(),
                [ScheduledWake(route_id="personal", trigger="outbox_retry", force_brief=False)],
            )

            # Expire the pending daily_brief outbox row -> stays suppressed for the rest of the day
            # (prevents SILENT_DUPLICATE_DIGEST hot-loops against the expired outbox digest).
            clock.advance(hours=7)
            store.expire_stale_outbox(
                "personal",
                clock.now_utc(),
                format_utc_timestamp(clock.now_utc()),
            )
            self.assertFalse(scheduler.is_daily_brief_due("personal"))

            # Next day at 08:00 UTC -> daily_brief becomes due again.
            clock.current = datetime(2026, 12, 21, 8, 0, 0, tzinfo=UTC)
            self.assertTrue(scheduler.is_daily_brief_due("personal"))

    def test_awaiting_verification_lifecycle_and_kernel_three_failure_progression(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        item = InboxItem(
            source="gmail",
            item_id="msg-retry",
            kind="email",
            snapshot_hash=compute_snapshot_hash({"id": "msg-retry", "subject": "Alert"}),
            metadata={"title": "Alert"},
        )
        with WaltzStore(":memory:") as store:
            delivery = FakeDelivery(accept=False)
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [FakeSource("gmail", items=[item])]},
                delivery_adapter=delivery,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:dead",
                    sources=("gmail",),
                    settings={"triage_enabled": False},
                ),
                seed=False,
            )

            # Failure 1 (initial wake) -> degraded.
            r1 = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(r1.decision, "DELIVERY_FAILED")
            h1 = store.route_status("personal")["delivery_health"]
            self.assertEqual(h1["status"], "degraded")
            self.assertFalse(h1["warning"])

            # Failure 2 (outbox retry after 60s) -> degraded.
            clock.advance(seconds=60)
            r2 = kernel.drain_pending_outbox("personal")
            self.assertEqual(r2[0].decision, "DELIVERY_FAILED")
            h2 = store.route_status("personal")["delivery_health"]
            self.assertEqual(h2["status"], "degraded")
            self.assertEqual(h2["consecutive_failures"], 2)

            # Failure 3 (outbox retry after 120s) -> unreachable.
            clock.advance(seconds=120)
            r3 = kernel.drain_pending_outbox("personal")
            self.assertEqual(r3[0].decision, "DELIVERY_FAILED")
            h3 = store.route_status("personal")["delivery_health"]
            self.assertEqual(h3["status"], "unreachable")
            self.assertTrue(h3["warning"])
            self.assertFalse(h3["awaiting_verification"])

            # Mark rebound_at -> awaiting_verification flips True with verification message.
            rebound_iso = format_utc_timestamp(clock.now_utc())
            with store._lock, store._conn:
                store._conn.execute(
                    "UPDATE routes SET rebound_at = ? WHERE route_id = 'personal'",
                    (rebound_iso,),
                )
            h_verifying = store.route_status("personal")["delivery_health"]
            self.assertTrue(h_verifying["warning"])
            self.assertTrue(h_verifying["awaiting_verification"])
            self.assertIn("re-bound", (h_verifying["warning_message"] or "").lower())

            # A failed retry on the new channel clears rebound_at and awaiting_verification immediately.
            clock.advance(seconds=240)
            r4 = kernel.drain_pending_outbox("personal")
            self.assertEqual(r4[0].decision, "DELIVERY_FAILED")
            h_failed_again = store.route_status("personal")["delivery_health"]
            self.assertTrue(h_failed_again["warning"])
            self.assertFalse(h_failed_again["awaiting_verification"])

            # Delivery succeeds on next retry -> healthy and warning cleared.
            delivery.accept = True
            clock.advance(seconds=480)
            r5 = kernel.drain_pending_outbox("personal")
            self.assertEqual(r5[0].decision, "DELIVERED")
            h_ok = store.route_status("personal")["delivery_health"]
            self.assertEqual(h_ok["status"], "healthy")
            self.assertFalse(h_ok["warning"])
            self.assertFalse(h_ok["awaiting_verification"])
            self.assertEqual(h_ok["consecutive_failures"], 0)

    def test_stage_4_5_refetches_route_on_concurrent_rebind_and_delete(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        item = InboxItem(
            source="gmail",
            item_id="msg-1",
            kind="email",
            snapshot_hash=compute_snapshot_hash({"id": "msg-1", "subject": "Urgent"}),
            metadata={"title": "Urgent"},
        )
        with WaltzStore(":memory:") as store:
            delivery = FakeDelivery(accept=True)
            source = FakeSource("gmail", items=[item])

            def _swap_session() -> None:
                store.upsert_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:new-session",
                        sources=("gmail",),
                    ),
                    format_utc_timestamp(clock.now_utc()),
                )

            triage_filter = _MutatingFilter(
                TriageDecision(should_notify=True, urgency="high", reason="urgent"),
                on_triage=_swap_session,
            )
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [source]},
                filter_port=triage_filter,
                delivery_adapter=delivery,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal", session_key="discord:old-session", sources=("gmail",)
                ),
                seed=False,
            )

            result = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(result.decision, "DELIVERED")
            self.assertEqual(len(delivery.deliveries), 1)
            # Delivered to the NEW session_key, not the stale one loaded at Stage 1.
            self.assertEqual(delivery.deliveries[0][0], "discord:new-session")

            # Now simulate route deletion during Stage 3 triage -> aborts cleanly.
            item2 = InboxItem(
                source="gmail",
                item_id="msg-2",
                kind="email",
                snapshot_hash=compute_snapshot_hash({"id": "msg-2", "subject": "Urgent 2"}),
                metadata={"title": "Urgent 2"},
            )
            source.items = [item2]
            triage_filter._on_triage = lambda: store.delete_route("personal")
            deleted_result = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(deleted_result.decision, "ROUTE_DELETED")
            self.assertFalse(deleted_result.delivered)
            self.assertEqual(len(delivery.deliveries), 1)
            runs_after_delete, total_after_delete = store.list_runs("personal")
            self.assertEqual(runs_after_delete, [])
            self.assertEqual(total_after_delete, 0)


if __name__ == "__main__":
    unittest.main()
