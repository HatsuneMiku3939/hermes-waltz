"""Offline unit tests for waltz.kernel.engine (five-stage wake pipeline)."""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path

from tests.waltz.kernel._fakes import (
    FakeClock,
    FakeDelivery,
    FakeFilter,
    FakeSource,
    KernelTestCase,
    _make_item,
)
from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import (
    OUTBOX_DEFAULT_TTL_SEC,
    OUTBOX_INITIAL_BACKOFF_SEC,
    OUTBOX_MAX_ATTEMPTS,
    OUTBOX_MAX_BACKOFF_SEC,
    InboxItem,
    RouteConfig,
    TriageDecision,
    compute_snapshot_hash,
)
from waltz.kernel.store import WaltzStore, format_utc_timestamp, parse_utc_timestamp


class TestWaltzKernel(KernelTestCase):
    def test_seed_then_unchanged_rewake_is_silent(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        existing = _make_item("gmail", "m1", "v1", "Old newsletter")
        src = FakeSource("gmail", [existing])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="high"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            seed_res = kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )
            self.assertEqual(seed_res.decision, "SEEDED")
            self.assertFalse(seed_res.delivered)
            self.assertEqual(len(flt.calls), 0)
            self.assertEqual(len(dlv.deliveries), 0)

            # Immediate re-wake with unchanged items -> SILENT, 0 filter, 0 delivery.
            wake_res = kernel.wake_route("personal")
            self.assertEqual(wake_res.decision, "SILENT")
            self.assertEqual(wake_res.changed_events, 0)
            self.assertFalse(wake_res.delivered)
            self.assertEqual(len(flt.calls), 0)
            self.assertEqual(len(dlv.deliveries), 0)

    def test_delivery_failure_leaves_state_uncommitted_and_retries_cleanly(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="normal"))
        dlv = FakeDelivery(accept=False)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )
            src.items = [_make_item("gmail", "m4", "v1", "Meeting moved")]
            timer_id = kernel.add_followup(
                "personal",
                "Join standup",
                "2026-12-14T09:00:00+00:00",
            )

            # First attempt fails delivery -> enqueued in outbox, timer locked as delivering.
            r1 = kernel.wake_route("personal")
            self.assertEqual(r1.decision, "DELIVERY_FAILED")
            self.assertFalse(r1.delivered)
            self.assertEqual(store.list_timers("personal", status="pending"), [])
            self.assertEqual(len(store.list_timers("personal", status="delivering")), 1)
            self.assertTrue(store.has_outbox_digest("personal", r1.digest_hash or ""))
            self.assertEqual(store.route_status("personal")["pending_outbox_count"], 1)

            # Delivery raises exception after initial backoff -> stays pending in outbox.
            clock.advance(seconds=OUTBOX_INITIAL_BACKOFF_SEC)
            dlv.exc = RuntimeError("gateway offline")
            r2 = kernel.wake_route("personal")
            self.assertEqual(r2.decision, "DELIVERY_FAILED")
            self.assertEqual(len(store.list_timers("personal", status="delivering")), 1)
            pending_rows = store.list_outbox("personal", status="pending")
            self.assertEqual(len(pending_rows), 1)
            self.assertEqual(pending_rows[0].attempts, 2)
            self.assertIn("RuntimeError: gateway offline", pending_rows[0].last_error)

            # Gateway recovers after second backoff -> retry succeeds and commits event and timer.
            clock.advance(seconds=OUTBOX_INITIAL_BACKOFF_SEC * 2)
            dlv.exc = None
            dlv.accept = True
            r3 = kernel.wake_route("personal")
            self.assertEqual(r3.decision, "DELIVERED")
            self.assertTrue(r3.delivered)
            self.assertEqual(store.list_timers("personal", status="pending"), [])
            self.assertEqual(store.list_timers("personal", status="delivering"), [])
            done_timers = store.list_timers("personal", status="done")
            self.assertEqual([t.id for t in done_timers], [timer_id])
            self.assertEqual(store.route_status("personal")["pending_outbox_count"], 0)

            # Next wake -> SILENT.
            r4 = kernel.wake_route("personal")
            self.assertEqual(r4.decision, "SILENT")

    def test_two_routes_have_isolated_state_and_sessions(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        personal_src = FakeSource("gmail", [])
        work_src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=True))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [personal_src], "work": [work_src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:personal"),
                seed=True,
            )
            kernel.bind_route(
                RouteConfig(route_id="work", session_key="slack:work"),
                seed=True,
            )

            # Same item_id arrives in both routes independently.
            personal_src.items = [_make_item("gmail", "shared-id", "v1", "Personal note")]
            r_p = kernel.wake_route("personal")
            self.assertEqual(r_p.decision, "DELIVERED")
            self.assertEqual(dlv.deliveries[-1][0], "discord:personal")

            # Work route has no items yet -> SILENT.
            r_w_empty = kernel.wake_route("work")
            self.assertEqual(r_w_empty.decision, "SILENT")

            # Now work route gets the same item_id -> delivered to slack:work independently.
            work_src.items = [_make_item("gmail", "shared-id", "v1", "Work ticket")]
            r_w = kernel.wake_route("work")
            self.assertEqual(r_w.decision, "DELIVERED")
            self.assertEqual(dlv.deliveries[-1][0], "slack:work")

            # Verify timers and runs are isolated in route_status.
            kernel.add_followup("work", "Deploy check", "2026-12-14T15:00:00+00:00")
            p_status = kernel.route_status("personal")
            w_status = kernel.route_status("work")
            self.assertEqual(len(p_status["active_timers"]), 0)
            self.assertEqual(len(w_status["active_timers"]), 1)

    def test_single_flight_lock_skips_overlapping_wake_on_same_route(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        entered = threading.Event()
        release = threading.Event()

        class BlockingSource:
            name = "slow"

            def poll(self) -> tuple[list[InboxItem], str | None]:
                entered.set()
                release.wait(timeout=5.0)
                return [], None

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [BlockingSource()]},
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1"),
                seed=False,
            )

            first_result: list[str] = []

            def run_first() -> None:
                res = kernel.wake_route("personal")
                first_result.append(res.decision)

            worker = threading.Thread(target=run_first)
            worker.start()
            self.assertTrue(entered.wait(timeout=5.0))

            second_res = kernel.wake_route("personal")
            self.assertEqual(second_res.decision, "SKIPPED_LOCKED")

            release.set()
            worker.join(timeout=5.0)
            self.assertEqual(first_result, ["SILENT"])

    def test_run_traces_recorded_for_seeded_silent_triaged_silent_and_delivered(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        existing = InboxItem(
            source="gmail",
            item_id="m-seed",
            kind="email_message",
            snapshot_hash=compute_snapshot_hash({"id": "m-seed", "v": 1}),
            metadata={
                "subject": "Seeded thread",
                "timestamp": "2026-12-14T08:00:00Z",
                "unread": False,
            },
        )
        src = FakeSource("gmail", [existing])
        flt = FakeFilter(
            TriageDecision(
                should_notify=False,
                urgency="low",
                reason="routine newsletter, no action needed",
            )
        )
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )

            # 1. SEEDED
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )
            seed_run_id = store.route_status("personal")["recent_runs"][0]["id"]
            seed_detail = store.get_run_detail("personal", seed_run_id)
            assert seed_detail is not None
            self.assertEqual(seed_detail["decision"], "SEEDED")
            self.assertEqual(seed_detail["trace"]["sources_polled"], ["gmail"])
            self.assertEqual(seed_detail["trace"]["fetched_count"], 1)
            self.assertEqual(seed_detail["trace"]["items"][0]["status"], "seeded")
            self.assertEqual(seed_detail["trace"]["items"][0]["title"], "Seeded thread")
            self.assertFalse(seed_detail["trace"]["triage"]["ran"])
            self.assertEqual(seed_detail["trace"]["triage"]["skipped_reason"], "seed")
            self.assertFalse(seed_detail["trace"]["delivery"]["attempted"])

            # 2. SILENT (unchanged + historical_absorbed)
            clock.advance(minutes=10)
            old_item = InboxItem(
                source="gmail",
                item_id="m-old",
                kind="email_message",
                snapshot_hash=compute_snapshot_hash({"id": "m-old", "v": 1}),
                metadata={
                    "subject": "Old receipt",
                    "timestamp": "2026-12-13T20:00:00Z",
                    "unread": False,
                },
            )
            src.items = [existing, old_item]
            kernel.wake_route("personal")
            silent_run_id = store.route_status("personal")["recent_runs"][0]["id"]
            silent_detail = store.get_run_detail("personal", silent_run_id)
            assert silent_detail is not None
            self.assertEqual(silent_detail["decision"], "SILENT")
            statuses_silent = {
                item["item_id"]: item["status"] for item in silent_detail["trace"]["items"]
            }
            self.assertEqual(statuses_silent["m-seed"], "unchanged")
            self.assertEqual(statuses_silent["m-old"], "historical_absorbed")
            self.assertFalse(silent_detail["trace"]["triage"]["ran"])
            self.assertEqual(silent_detail["trace"]["triage"]["skipped_reason"], "no_changes")

            # 3. TRIAGED_SILENT
            clock.advance(minutes=10)
            promo_item = InboxItem(
                source="gmail",
                item_id="m-promo",
                kind="email_message",
                snapshot_hash=compute_snapshot_hash({"id": "m-promo", "v": 1}),
                metadata={
                    "subject": "Weekly Sale",
                    "timestamp": "2026-12-14T09:15:00Z",
                    "unread": True,
                },
            )
            src.items = [existing, promo_item]
            kernel.wake_route("personal")
            triaged_run_id = store.route_status("personal")["recent_runs"][0]["id"]
            triaged_detail = store.get_run_detail("personal", triaged_run_id)
            assert triaged_detail is not None
            self.assertEqual(triaged_detail["decision"], "TRIAGED_SILENT")
            self.assertTrue(triaged_detail["trace"]["triage"]["ran"])
            self.assertFalse(triaged_detail["trace"]["triage"]["notify"])
            self.assertEqual(
                triaged_detail["trace"]["triage"]["reason"],
                "routine newsletter, no action needed",
            )
            self.assertEqual(triaged_detail["trace"]["triage"]["selected_item_ids"], [])
            statuses_triaged = {
                item["item_id"]: item["status"] for item in triaged_detail["trace"]["items"]
            }
            self.assertEqual(statuses_triaged["m-promo"], "changed")
            self.assertFalse(triaged_detail["trace"]["delivery"]["attempted"])

            # 4. DELIVERED
            clock.advance(minutes=10)
            urgent_item = InboxItem(
                source="gmail",
                item_id="m-urgent",
                kind="email_message",
                snapshot_hash=compute_snapshot_hash({"id": "m-urgent", "v": 1}),
                metadata={
                    "subject": "Flight Gate Changed",
                    "timestamp": "2026-12-14T09:25:00Z",
                    "unread": True,
                },
            )
            src.items = [existing, promo_item, urgent_item]
            flt.decision = TriageDecision(
                should_notify=True,
                urgency="high",
                reason="imminent flight gate change",
            )
            kernel.wake_route("personal")
            deliv_run_id = store.route_status("personal")["recent_runs"][0]["id"]
            deliv_detail = store.get_run_detail("personal", deliv_run_id)
            assert deliv_detail is not None
            self.assertEqual(deliv_detail["decision"], "DELIVERED")
            self.assertTrue(deliv_detail["trace"]["triage"]["ran"])
            self.assertTrue(deliv_detail["trace"]["triage"]["notify"])
            self.assertEqual(deliv_detail["trace"]["triage"]["urgency"], "high")
            self.assertEqual(
                deliv_detail["trace"]["triage"]["reason"],
                "imminent flight gate change",
            )
            self.assertEqual(
                deliv_detail["trace"]["triage"]["selected_item_ids"],
                ["m-urgent"],
            )
            statuses_deliv = {
                item["item_id"]: item["status"] for item in deliv_detail["trace"]["items"]
            }
            self.assertEqual(statuses_deliv["m-seed"], "unchanged")
            self.assertEqual(statuses_deliv["m-promo"], "unchanged")
            self.assertEqual(statuses_deliv["m-urgent"], "changed")
            self.assertTrue(deliv_detail["trace"]["delivery"]["attempted"])
            self.assertTrue(deliv_detail["trace"]["delivery"]["delivered"])
            self.assertIsNotNone(deliv_detail["trace"]["delivery"]["digest_hash"])
            self.assertIn(
                "Flight Gate Changed",
                deliv_detail["trace"]["delivery"]["payload_preview"],
            )
            self.assertEqual(deliv_detail["trace"]["triage"]["mode"], "light")

    def test_state_revert_a_b_a_a_delivers_revert_and_silences_repeat(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="state change"))
        dlv = FakeDelivery(accept=True)

        state_a = _make_item("gmail", "m-flip", "state-A", "Status: A")
        state_b = _make_item("gmail", "m-flip", "state-B", "Status: B")

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )

            # Step 1: A -> revision 1 -> DELIVERED (triage #1)
            src.items = [state_a]
            r1 = kernel.wake_route("personal")
            self.assertEqual(r1.decision, "DELIVERED")
            self.assertTrue(r1.delivered)
            self.assertEqual(flt.calls[0][1][0].revision, 1)

            # Step 2: B -> revision 2 -> DELIVERED (triage #2)
            src.items = [state_b]
            r2 = kernel.wake_route("personal")
            self.assertEqual(r2.decision, "DELIVERED")
            self.assertTrue(r2.delivered)
            self.assertEqual(flt.calls[1][1][0].revision, 2)

            # Step 3: revert to A -> revision 3 -> DELIVERED (triage #3, distinct digest)
            src.items = [state_a]
            r3 = kernel.wake_route("personal")
            self.assertEqual(r3.decision, "DELIVERED")
            self.assertTrue(r3.delivered)
            self.assertEqual(flt.calls[2][1][0].revision, 3)
            self.assertNotEqual(r3.digest_hash, r1.digest_hash)

            # Step 4: unchanged A -> SILENT with zero additional triage calls (total == 3)
            src.items = [state_a]
            r4 = kernel.wake_route("personal")
            self.assertEqual(r4.decision, "SILENT")
            self.assertFalse(r4.delivered)
            self.assertEqual(len(flt.calls), 3)
            self.assertEqual(len(dlv.deliveries), 3)

    def test_state_revert_after_triaged_silent_evaluates_cleanly(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="normal", reason="initial"))
        dlv = FakeDelivery(accept=True)

        state_a = _make_item("gmail", "m-silent-flip", "state-A", "Status: A")
        state_b = _make_item("gmail", "m-silent-flip", "state-B", "Status: B")

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )

            # Step 1: A -> DELIVERED (revision 1)
            src.items = [state_a]
            r1 = kernel.wake_route("personal")
            self.assertEqual(r1.decision, "DELIVERED")

            # Step 2: B -> TRIAGED_SILENT (revision 2)
            src.items = [state_b]
            flt.decision = TriageDecision(should_notify=False, urgency="low", reason="ignore B")
            r2 = kernel.wake_route("personal")
            self.assertEqual(r2.decision, "TRIAGED_SILENT")
            self.assertFalse(r2.delivered)

            # Step 3: revert to A -> evaluated cleanly at revision 3 -> DELIVERED
            src.items = [state_a]
            flt.decision = TriageDecision(should_notify=True, urgency="high", reason="reverted")
            r3 = kernel.wake_route("personal")
            self.assertEqual(r3.decision, "DELIVERED")
            self.assertTrue(r3.delivered)
            self.assertEqual(flt.calls[2][1][0].revision, 3)

            # Step 4: unchanged A -> SILENT with zero extra triage calls
            src.items = [state_a]
            r4 = kernel.wake_route("personal")
            self.assertEqual(r4.decision, "SILENT")
            self.assertFalse(r4.delivered)
            self.assertEqual(len(flt.calls), 3)
            self.assertEqual(len(dlv.deliveries), 2)

    def test_legacy_schema_migration_backfills_revisions_without_duplicate_alerts(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC))
        reported_item = _make_item("gmail", "legacy-reported", "v1", "Already reported")
        silent_item = _make_item("gmail", "legacy-silent", "v1", "Already triaged silent")

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy_pre_m2.db"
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
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE inbox_events (
                        route_id TEXT NOT NULL,
                        source TEXT NOT NULL,
                        item_id TEXT NOT NULL,
                        snapshot_hash TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        metadata_json TEXT NOT NULL,
                        first_seen_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL,
                        reported_hash TEXT,
                        triaged_silent_hash TEXT,
                        PRIMARY KEY (route_id, source, item_id)
                    );
                    """
                )
                conn.execute(
                    """
                    INSERT INTO routes (
                        route_id, session_key, sources_json, poll_interval_sec,
                        timezone, seeded_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "personal",
                        "discord:1",
                        '["gmail"]',
                        600,
                        "UTC",
                        "2026-12-15T08:00:00+00:00",
                        "2026-12-15T08:00:00+00:00",
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO inbox_events (
                        route_id, source, item_id, snapshot_hash, kind, metadata_json,
                        first_seen_at, last_seen_at, reported_hash, triaged_silent_hash
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "personal",
                        reported_item.source,
                        reported_item.item_id,
                        reported_item.snapshot_hash,
                        reported_item.kind,
                        '{"subject": "Already reported", "version": "v1"}',
                        "2026-12-15T09:00:00+00:00",
                        "2026-12-15T09:00:00+00:00",
                        reported_item.snapshot_hash,
                        None,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO inbox_events (
                        route_id, source, item_id, snapshot_hash, kind, metadata_json,
                        first_seen_at, last_seen_at, reported_hash, triaged_silent_hash
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "personal",
                        silent_item.source,
                        silent_item.item_id,
                        silent_item.snapshot_hash,
                        silent_item.kind,
                        '{"subject": "Already triaged silent", "version": "v1"}',
                        "2026-12-15T09:05:00+00:00",
                        "2026-12-15T09:05:00+00:00",
                        None,
                        silent_item.snapshot_hash,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            src = FakeSource("gmail", [reported_item, silent_item])
            flt = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="alert"))
            dlv = FakeDelivery(accept=True)

            with WaltzStore(db_path) as store:
                kernel = WaltzKernel(
                    store,
                    sources_by_route={"personal": [src]},
                    filter_port=flt,
                    delivery_adapter=dlv,
                    clock=clock,
                )
                res = kernel.wake_route("personal")
                self.assertEqual(res.decision, "SILENT")
                self.assertFalse(res.delivered)
                self.assertEqual(len(flt.calls), 0)
                self.assertEqual(len(dlv.deliveries), 0)

                # Updating a migrated item increments to revision 2 and triggers triage cleanly.
                updated_silent = _make_item("gmail", "legacy-silent", "v2", "Updated after upgrade")
                src.items = [reported_item, updated_silent]
                res_updated = kernel.wake_route("personal")
                self.assertEqual(res_updated.decision, "DELIVERED")
                self.assertEqual(len(flt.calls), 1)
                self.assertEqual(flt.calls[0][1][0].revision, 2)

    def test_silent_duplicate_digest_marks_processed_revision_preventing_loop(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC))
        item = _make_item("gmail", "m-dup-rev", "v1", "Exact same revision")
        src = FakeSource("gmail", [item])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="normal", reason="notify"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=False,
            )

            # Pre-populate outbox with the exact revision-1 digest hash.
            from waltz.kernel.payload import compute_digest_hash

            expected_digest = compute_digest_hash(
                route_id="personal",
                trigger="poll",
                effective_force_brief=False,
                local_date="2026-12-16",
                changed_items=[
                    InboxItem(
                        source=item.source,
                        item_id=item.item_id,
                        kind=item.kind,
                        snapshot_hash=item.snapshot_hash,
                        metadata=item.metadata,
                        revision=1,
                    )
                ],
                due_timers=[],
            )
            store.insert_outbox(
                "personal",
                expected_digest,
                "pre-existing digest",
                "2026-12-16T09:59:00+00:00",
            )

            # First poll hits SILENT_DUPLICATE_DIGEST and advances processed_revision to 1.
            r1 = kernel.wake_route("personal")
            self.assertEqual(r1.decision, "SILENT_DUPLICATE_DIGEST")
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(len(dlv.deliveries), 0)

            # Next poll stays SILENT with zero additional triage calls (no loop).
            r2 = kernel.wake_route("personal")
            self.assertEqual(r2.decision, "SILENT")
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(len(dlv.deliveries), 0)

    def test_outbox_recovery_after_item_disappears_with_zero_extra_triage(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="urgent alert"))
        dlv = FakeDelivery(accept=False)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )

            # Run 1: item arrives, triage says notify, delivery fails -> persisted in outbox.
            src.items = [_make_item("gmail", "m-vanish", "v1", "Urgent flight update")]
            r1 = kernel.wake_route("personal")
            self.assertEqual(r1.decision, "DELIVERY_FAILED")
            self.assertFalse(r1.delivered)
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(store.route_status("personal")["pending_outbox_count"], 1)
            pending = store.list_outbox("personal", status="pending")
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0].attempts, 1)

            # Before backoff expires, another poll does not re-triage or re-attempt delivery.
            clock.advance(seconds=30)
            r_early = kernel.wake_route("personal")
            self.assertEqual(r_early.decision, "SILENT")
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(len(dlv.deliveries), 1)

            # Item disappears from source; advance past backoff; delivery recovers.
            src.items = []
            clock.advance(seconds=30)
            dlv.accept = True
            r2 = kernel.wake_route("personal")
            self.assertEqual(r2.decision, "DELIVERED")
            self.assertTrue(r2.delivered)
            self.assertEqual(r2.digest_hash, r1.digest_hash)
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(len(dlv.deliveries), 2)
            retry_payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[1], expected_retry=True
            )
            self.assertIn("Urgent flight update", retry_payload)
            self.assertEqual(store.route_status("personal")["pending_outbox_count"], 0)
            sent_rows = store.list_outbox("personal", status="sent")
            self.assertEqual(len(sent_rows), 1)
            self.assertEqual(sent_rows[0].attempts, 2)

            retry_run_id = store.route_status("personal")["recent_runs"][0]["id"]
            retry_detail = store.get_run_detail("personal", retry_run_id)
            assert retry_detail is not None
            self.assertEqual(retry_detail["trigger"], "outbox_retry")
            self.assertEqual(retry_detail["trace"]["delivery"]["outbox_id"], pending[0].id)

            # Subsequent poll is SILENT with zero extra triage calls.
            r3 = kernel.wake_route("personal")
            self.assertEqual(r3.decision, "SILENT")
            self.assertEqual(len(flt.calls), 1)

    def test_outbox_crash_restart_recovery_across_store_reopen(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 11, 0, 0, tzinfo=UTC))
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "crash_recovery.db"

            # Process 1: delivery fails, leaving a durable pending outbox row on disk.
            src1 = FakeSource("gmail", [])
            flt1 = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="urgent"))
            dlv1 = FakeDelivery(accept=False)
            with WaltzStore(db_path) as store1:
                kernel1 = WaltzKernel(
                    store1,
                    sources_by_route={"personal": [src1]},
                    filter_port=flt1,
                    delivery_adapter=dlv1,
                    clock=clock,
                )
                kernel1.bind_route(
                    RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                    seed=True,
                )
                src1.items = [_make_item("gmail", "m-crash", "v1", "Server alert")]
                r1 = kernel1.wake_route("personal")
                self.assertEqual(r1.decision, "DELIVERY_FAILED")
                self.assertEqual(store1.route_status("personal")["pending_outbox_count"], 1)

            # Process 2: fresh store + fresh kernel after restart, empty source, healthy delivery.
            clock.advance(seconds=OUTBOX_INITIAL_BACKOFF_SEC)
            src2 = FakeSource("gmail", [])
            flt2 = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="unused"))
            dlv2 = FakeDelivery(accept=True)
            with WaltzStore(db_path) as store2:
                kernel2 = WaltzKernel(
                    store2,
                    sources_by_route={"personal": [src2]},
                    filter_port=flt2,
                    delivery_adapter=dlv2,
                    clock=clock,
                )
                drained = kernel2.drain_pending_outbox("personal")
                self.assertEqual(len(drained), 1)
                self.assertEqual(drained[0].decision, "DELIVERED")
                self.assertTrue(drained[0].delivered)
                self.assertEqual(src2.poll_count, 0)
                self.assertEqual(len(flt2.calls), 0)
                self.assertEqual(len(dlv2.deliveries), 1)
                recovered_payload = self._assert_compact_trigger_and_render_payload(
                    kernel2, dlv2.deliveries[0], expected_retry=True
                )
                self.assertIn("Server alert", recovered_payload)
                self.assertEqual(store2.route_status("personal")["pending_outbox_count"], 0)
                self.assertEqual(len(store2.list_outbox("personal", status="sent")), 1)

    def test_outbox_bounded_exponential_backoff_and_max_attempts_expiry(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="urgent"))
        dlv = FakeDelivery(accept=False)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )
            timer_id = kernel.add_followup(
                "personal",
                "Check deployment",
                format_utc_timestamp(clock.now_utc()),
            )
            src.items = [_make_item("gmail", "m-retry", "v1", "Retry test")]

            # Attempt 1 fails on initial wake.
            r1 = kernel.wake_route("personal")
            self.assertEqual(r1.decision, "DELIVERY_FAILED")
            expected_backoffs = [60, 120, 240, 480, 960, 1800, 1800]
            self.assertEqual(len(expected_backoffs), OUTBOX_MAX_ATTEMPTS - 1)

            for attempt_idx, expected_backoff in enumerate(expected_backoffs, start=1):
                pending = store.list_outbox("personal", status="pending")
                self.assertEqual(len(pending), 1)
                self.assertEqual(pending[0].attempts, attempt_idx)
                assert pending[0].next_retry_at is not None
                retry_dt = parse_utc_timestamp(pending[0].next_retry_at)
                actual_delta = int((retry_dt - clock.now_utc()).total_seconds())
                self.assertEqual(actual_delta, min(expected_backoff, OUTBOX_MAX_BACKOFF_SEC))

                # 1 second before due -> outbox_retry stays SILENT.
                clock.advance(seconds=expected_backoff - 1)
                early = kernel.wake_route("personal", trigger="outbox_retry")
                self.assertEqual(early.decision, "SILENT")

                # Exactly due -> next attempt runs.
                clock.advance(seconds=1)
                res = kernel.wake_route("personal", trigger="outbox_retry")
                if attempt_idx + 1 < OUTBOX_MAX_ATTEMPTS:
                    self.assertEqual(res.decision, "DELIVERY_FAILED")
                else:
                    self.assertEqual(res.decision, "OUTBOX_EXPIRED")

            # After OUTBOX_MAX_ATTEMPTS failures, row and timer expire and stop retrying.
            self.assertEqual(store.route_status("personal")["pending_outbox_count"], 0)
            expired_rows = store.list_outbox("personal", status="expired")
            self.assertEqual(len(expired_rows), 1)
            self.assertEqual(expired_rows[0].attempts, OUTBOX_MAX_ATTEMPTS)
            self.assertIsNone(expired_rows[0].next_retry_at)
            expired_timers = store.list_timers("personal", status="expired")
            self.assertEqual([t.id for t in expired_timers], [timer_id])
            self.assertEqual(len(dlv.deliveries), OUTBOX_MAX_ATTEMPTS)

            # Further retries do nothing.
            clock.advance(hours=1)
            dlv.accept = True
            self.assertEqual(
                kernel.wake_route("personal", trigger="outbox_retry").decision,
                "SILENT",
            )
            self.assertEqual(len(dlv.deliveries), OUTBOX_MAX_ATTEMPTS)

    def test_outbox_ttl_expiry_expires_row_and_delivering_timer_without_delivery(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC))
        dlv = FakeDelivery(accept=False)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": []},
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1"),
                seed=True,
            )
            timer_id = kernel.add_followup(
                "personal",
                "Time-sensitive check",
                format_utc_timestamp(clock.now_utc()),
            )
            r1 = kernel.wake_route("personal", trigger="followup")
            self.assertEqual(r1.decision, "DELIVERY_FAILED")
            self.assertEqual(len(dlv.deliveries), 1)
            self.assertEqual(len(store.list_timers("personal", status="delivering")), 1)

            # Advance past 6-hour TTL and restore delivery; expired row must NOT be delivered.
            clock.advance(seconds=OUTBOX_DEFAULT_TTL_SEC + 1)
            dlv.accept = True
            r2 = kernel.wake_route("personal", trigger="outbox_retry")
            self.assertEqual(r2.decision, "OUTBOX_EXPIRED")
            self.assertFalse(r2.delivered)
            self.assertEqual(len(dlv.deliveries), 1)
            self.assertEqual(store.route_status("personal")["pending_outbox_count"], 0)
            self.assertEqual(len(store.list_outbox("personal", status="expired")), 1)
            expired_timers = store.list_timers("personal", status="expired")
            self.assertEqual([t.id for t in expired_timers], [timer_id])

    def test_outbox_retry_resynthesizes_and_excludes_disabled_auto_action(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 13, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="team invite"))
        dlv = FakeDelivery(accept=False)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            cfg_enabled = RouteConfig(
                route_id="personal",
                session_key="discord:1",
                sources=("gmail",),
                settings={
                    "auto_actions": [
                        {
                            "id": "aa-revoke",
                            "title": "Auto-RSVP standups",
                            "enabled": True,
                            "sources": ["gmail"],
                            "instruction": "Accept standup invites automatically.",
                        }
                    ]
                },
            )
            kernel.bind_route(cfg_enabled, seed=True)

            # Run 1: Auto Action is enabled, delivery fails -> attempted payload included rule.
            src.items = [_make_item("gmail", "m-rsvp", "v1", "Standup Invite")]
            r1 = kernel.wake_route("personal")
            self.assertEqual(r1.decision, "DELIVERY_FAILED")
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(len(dlv.deliveries), 1)
            first_payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[0], expected_retry=False
            )
            self.assertIn("id=aa-revoke", first_payload)

            # User disables the Auto Action before the retry window.
            cfg_disabled = RouteConfig(
                route_id="personal",
                session_key="discord:1",
                sources=("gmail",),
                settings={
                    "auto_actions": [
                        {
                            "id": "aa-revoke",
                            "title": "Auto-RSVP standups",
                            "enabled": False,
                            "sources": ["gmail"],
                            "instruction": "Accept standup invites automatically.",
                        }
                    ]
                },
            )
            store.upsert_route(cfg_disabled, format_utc_timestamp(clock.now_utc()))

            # Run 2: advance past backoff, delivery recovers -> revoked rule MUST NOT appear!
            clock.advance(seconds=OUTBOX_INITIAL_BACKOFF_SEC)
            dlv.accept = True
            r2 = kernel.wake_route("personal", trigger="outbox_retry")
            self.assertEqual(r2.decision, "DELIVERED")
            self.assertTrue(r2.delivered)
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(len(dlv.deliveries), 2)
            retried_payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[1], expected_retry=True
            )
            self.assertIn("Standup Invite", retried_payload)
            self.assertNotIn("aa-revoke", retried_payload)
            self.assertNotIn("Auto-RSVP standups", retried_payload)
            self.assertNotIn("Pre-authorized Auto-Actions", retried_payload)

            run_id = store.route_status("personal")["recent_runs"][0]["id"]
            detail = store.get_run_detail("personal", run_id)
            assert detail is not None
            self.assertEqual(detail["trace"]["delivery"]["injected_auto_actions"], [])

    def test_outbox_retry_preserves_selected_item_ids_scoping(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC))
        gmail_src = FakeSource("gmail", [])
        gcal_src = FakeSource("googlecalendar", [])
        flt = FakeFilter(
            TriageDecision(
                should_notify=True,
                urgency="high",
                reason="retry only msg-1",
                selected_item_ids=("msg-1",),
            )
        )
        dlv = FakeDelivery(accept=False)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [gmail_src, gcal_src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            cfg = RouteConfig(
                route_id="personal",
                session_key="discord:1",
                sources=("gmail", "googlecalendar"),
                settings={
                    "auto_actions": [
                        {
                            "id": "aa-gmail",
                            "title": "Draft VIP reply",
                            "enabled": True,
                            "sources": ["gmail"],
                            "instruction": "Draft a reply.",
                        },
                        {
                            "id": "aa-gcal",
                            "title": "Auto-RSVP standups",
                            "enabled": True,
                            "sources": ["googlecalendar"],
                            "instruction": "Accept standup invites.",
                        },
                    ]
                },
            )
            kernel.bind_route(cfg, seed=True)

            gmail_src.items = [_make_item("gmail", "msg-1", "v1", "Urgent VIP Email")]
            gcal_src.items = [_make_item("googlecalendar", "evt-2", "v1", "Unselected Event")]
            first = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(first.decision, "DELIVERY_FAILED")
            self.assertEqual(len(dlv.deliveries), 1)

            # Retry after backoff succeeds with identical selected_item_ids scoping.
            dlv.accept = True
            clock.advance(minutes=2)
            retried = kernel.drain_pending_outbox("personal")
            self.assertEqual(len(retried), 1)
            self.assertEqual(retried[0].decision, "DELIVERED")
            self.assertEqual(len(dlv.deliveries), 2)

            retry_payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[1], expected_retry=True
            )
            self.assertIn('"item_id": "msg-1"', retry_payload)
            self.assertNotIn('"item_id": "evt-2"', retry_payload)
            self.assertNotIn("Unselected Event", retry_payload)
            self.assertIn("Draft VIP reply", retry_payload)
            self.assertNotIn("Auto-RSVP standups", retry_payload)

            run_id = store.route_status("personal")["recent_runs"][0]["id"]
            detail = store.get_run_detail("personal", run_id)
            assert detail is not None
            self.assertEqual(
                [entry["id"] for entry in detail["trace"]["delivery"]["injected_auto_actions"]],
                ["aa-gmail"],
            )
            self.assertEqual(detail["trace"]["delivery"]["selected_event_count"], 1)
            self.assertEqual(detail["trace"]["delivery"]["unselected_event_count"], 1)

    def test_vanished_refetch_exception_and_invalid_result_fall_back_identically(self) -> None:
        class VanishingSource:
            name = "gmail"
            track_vanished = True
            max_refetch_per_poll = 5

            def __init__(self, mode: str) -> None:
                self.items: list[InboxItem] = []
                self.mode = mode

            def poll(self) -> tuple[list[InboxItem], str | None]:
                return list(self.items), None

            def refetch_items(self, item_ids: list[str]) -> object:
                assert item_ids == ["msg-vanished"]
                if self.mode == "raise":
                    raise RuntimeError("transient gateway error")
                return {"not": "a RefetchResult"}

        for mode, expected_err_substr in (
            ("raise", "vanished refetch failed: RuntimeError: transient gateway error"),
            ("invalid", "vanished refetch failed: invalid RefetchResult"),
        ):
            with self.subTest(mode=mode), WaltzStore(":memory:") as store:
                clock = FakeClock(datetime(2026, 12, 17, 10, 0, tzinfo=UTC))
                src = VanishingSource(mode)
                src.items = [_make_item("gmail", "msg-vanished", "v1", "Original Subject")]
                dlv = FakeDelivery()
                kernel = WaltzKernel(
                    store=store,
                    delivery_adapter=dlv,
                    sources_by_route={"personal": [src]},
                    clock=clock,
                )
                kernel.bind_route(
                    RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                    seed=True,
                )

                # Item vanishes on next poll; refetch fails -> synthesized vanished item + diagnostic.
                src.items = []
                clock.advance(minutes=5)
                res = kernel.wake_route("personal", trigger="poll")
                self.assertEqual(res.decision, "DELIVERED")
                self.assertEqual(len(res.source_errors), 1)
                self.assertIn(expected_err_substr, res.source_errors[0].error)

                run_id = store.route_status("personal")["recent_runs"][0]["id"]
                detail = store.get_run_detail("personal", run_id)
                assert detail is not None
                diag = detail["trace"]["vanished_refetch"]["gmail"]
                self.assertEqual(diag["candidates"], 1)
                self.assertEqual(diag["refetched"], 0)
                self.assertEqual(diag["deleted"], 0)
                self.assertEqual(diag["vanished"], 1)
                self.assertFalse(diag["vanished_refetch_capped"])
                self.assertIn(expected_err_substr, diag["error"])

    def test_drain_pending_outbox_handles_mixed_success_and_retry_across_records(self) -> None:
        class ToggleDelivery:
            def __init__(self) -> None:
                self.outcomes: list[bool] = []
                self.deliveries: list[tuple[str, str]] = []

            def deliver(self, session_key: str, content: str) -> bool:
                self.deliveries.append((session_key, content))
                return self.outcomes.pop(0)

        with WaltzStore(":memory:") as store:
            clock = FakeClock(datetime(2026, 12, 17, 10, 0, tzinfo=UTC))
            src = FakeSource("gmail")
            dlv = ToggleDelivery()
            kernel = WaltzKernel(
                store=store,
                delivery_adapter=dlv,
                sources_by_route={"personal": [src]},
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )

            # Enqueue two distinct pending outbox records by failing initial deliveries.
            dlv.outcomes = [False, False]
            src.items = [_make_item("gmail", "m1", "v1", "First")]
            self.assertEqual(
                kernel.wake_route("personal", trigger="poll").decision, "DELIVERY_FAILED"
            )
            clock.advance(seconds=10)
            src.items = [
                _make_item("gmail", "m1", "v1", "First"),
                _make_item("gmail", "m2", "v1", "Second"),
            ]
            self.assertEqual(
                kernel.wake_route("personal", trigger="poll").decision, "DELIVERY_FAILED"
            )
            self.assertEqual(len(store.list_outbox("personal", status="pending")), 2)

            # Advance past backoff: first retry fails again, second succeeds.
            clock.advance(minutes=2)
            dlv.outcomes = [False, True]
            results = kernel.drain_pending_outbox("personal")
            self.assertEqual([r.decision for r in results], ["DELIVERY_FAILED", "DELIVERED"])
            self.assertEqual(len(store.list_outbox("personal", status="pending")), 1)
            self.assertEqual(len(store.list_outbox("personal", status="sent")), 1)

    def test_daily_brief_wake_pre_drain_suppresses_duplicate_same_day_brief(self) -> None:
        with WaltzStore(":memory:") as store:
            clock = FakeClock(datetime(2026, 12, 17, 8, 0, tzinfo=UTC))
            src = FakeSource("gmail")
            dlv = FakeDelivery(accept=False)
            kernel = WaltzKernel(
                store=store,
                delivery_adapter=dlv,
                sources_by_route={"personal": [src]},
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("gmail",),
                    daily_brief_time="08:00",
                    timezone="UTC",
                ),
                seed=True,
            )

            # First daily_brief wake fails delivery -> queued in outbox.
            first = kernel.wake_route("personal", trigger="daily_brief", force_brief=True)
            self.assertEqual(first.decision, "DELIVERY_FAILED")
            self.assertEqual(len(dlv.deliveries), 1)
            self.assertEqual(len(store.list_outbox("personal", status="pending")), 1)

            # Delivery recovers and backoff elapses; calling daily_brief wake again must drain
            # the queued brief once and NOT synthesize a second same-day brief in the same wake.
            dlv.accept = True
            clock.advance(minutes=2)
            second = kernel.wake_route("personal", trigger="daily_brief", force_brief=True)
            self.assertEqual(second.decision, "DELIVERED")
            self.assertEqual(second.trigger, "outbox_retry")
            self.assertEqual(len(dlv.deliveries), 2)
            self.assertEqual(len(store.list_outbox("personal", status="pending")), 0)
            self.assertEqual(len(store.list_outbox("personal", status="sent")), 1)
            meta = store.get_route_meta("personal")
            assert meta is not None
            self.assertEqual(meta["last_daily_brief_date"], "2026-12-17")

    def test_register_sources_after_init_is_observed_by_next_wake(self) -> None:
        clock = FakeClock(datetime(2026, 12, 17, 10, 0, tzinfo=UTC))
        initial_src = FakeSource("gmail", [])
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store=store,
                sources_by_route={"personal": [initial_src]},
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("gmail", "googlecalendar"),
                ),
                seed=True,
            )

            # Register a new source adapter dynamically after __init__.
            added_src = FakeSource(
                "googlecalendar",
                [_make_item("googlecalendar", "ev-dyn-1", "v1", "Dynamic Meeting")],
            )
            kernel.register_sources("personal", [initial_src, added_src])

            clock.advance(minutes=5)
            res = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res.decision, "DELIVERED")
            self.assertEqual(res.changed_events, 1)
            payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[0], expected_retry=False
            )
            self.assertIn("Dynamic Meeting", payload)

    def test_bind_route_seed_releases_lock_and_blocks_concurrent_wake(self) -> None:
        clock = FakeClock(datetime(2026, 12, 17, 10, 0, tzinfo=UTC))
        src = FakeSource("gmail", [_make_item("gmail", "m-lock-1", "v1", "Seed item")])
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store=store,
                sources_by_route={"personal": [src]},
                delivery_adapter=dlv,
                clock=clock,
            )
            route = RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",))

            # Holding the route lock causes concurrent wake_route to return SKIPPED_LOCKED.
            lock = kernel._get_route_lock("personal")
            self.assertTrue(lock.acquire(blocking=False))
            try:
                skipped = kernel.wake_route("personal", trigger="poll")
                self.assertEqual(skipped.decision, "SKIPPED_LOCKED")
            finally:
                lock.release()

            # bind_route(seed=True) must release the lock before executing the seed wake (no deadlock).
            seeded = kernel.bind_route(route, seed=True)
            self.assertEqual(seeded.decision, "SEEDED")
            # Lock must be released after bind_route returns.
            self.assertTrue(lock.acquire(blocking=False))
            lock.release()

    def test_delivery_error_formatting_bounds_exception_and_handles_false(self) -> None:
        clock = FakeClock(datetime(2026, 12, 17, 11, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])

        class _FlakyErrorDelivery:
            def __init__(self) -> None:
                self.mode = "exc"

            def deliver(self, session_key: str, content: str) -> bool:
                del session_key, content
                if self.mode == "exc":
                    raise RuntimeError("  line1\n\t" + ("x" * 350))
                return False

        dlv = _FlakyErrorDelivery()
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

            # 1. Exception detail collapses whitespace and truncates to 300 chars.
            src.items = [_make_item("gmail", "m-err-1", "v1", "First")]
            res_exc = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res_exc.decision, "DELIVERY_FAILED")
            run_exc = store.get_run_detail(
                "personal", store.route_status("personal")["recent_runs"][0]["id"]
            )
            assert run_exc is not None
            err_text = run_exc["trace"]["delivery"]["last_error"]
            self.assertTrue(err_text.startswith("RuntimeError: line1 "))
            self.assertNotIn("\n", err_text)
            self.assertNotIn("\t", err_text)
            self.assertEqual(len(err_text), len("RuntimeError: ") + 300)

            # 2. deliver() returning False records the exact canonical message.
            dlv.mode = "false"
            clock.advance(minutes=2)
            res_false = kernel.wake_route("personal", trigger="outbox_retry")
            self.assertEqual(res_false.decision, "DELIVERY_FAILED")
            run_false = store.get_run_detail(
                "personal", store.route_status("personal")["recent_runs"][0]["id"]
            )
            assert run_false is not None
            self.assertEqual(
                run_false["trace"]["delivery"]["last_error"],
                "Delivery adapter returned False",
            )


if __name__ == "__main__":
    unittest.main()
