"""Offline unit tests for waltz.kernel.engine (five-stage wake pipeline)."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

from tests.waltz.kernel._fakes import (
    FakeClock,
    FakeDelivery,
    FakeFilter,
    FakeRefetchSource,
    FakeSource,
    KernelTestCase,
    _make_item,
)
from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import (
    InboxItem,
    RefetchResult,
    RouteConfig,
    TriageDecision,
    compute_snapshot_hash,
)
from waltz.kernel.store import WaltzStore, format_utc_timestamp


class TestKernelIngestion(KernelTestCase):
    def test_broken_source_is_isolated_from_healthy_sibling(self) -> None:
        """[SRC-AC-002] Failing source records redacted source_errors without blocking siblings."""
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        healthy = FakeSource("googlecalendar", [])
        throwing = FakeSource("gmail", exc=RuntimeError("boom"))
        soft_err = FakeSource("phone_reminders", error="PROVIDER_ERROR")
        flt = FakeFilter(TriageDecision(should_notify=True))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [throwing, soft_err, healthy]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("gmail", "phone_reminders", "googlecalendar"),
                ),
                seed=True,
            )

            healthy.items = [_make_item("googlecalendar", "ev-1", "v1", "Dentist at 3pm")]
            res = kernel.wake_route("personal")
            self.assertEqual(res.decision, "DELIVERED")
            self.assertTrue(res.delivered)
            self.assertEqual(res.changed_events, 1)
            self.assertEqual(len(res.source_errors), 2)
            self.assertEqual(res.source_errors[0].source, "gmail")
            self.assertIn("RuntimeError: boom", res.source_errors[0].error)
            self.assertEqual(res.source_errors[1].source, "phone_reminders")
            self.assertEqual(res.source_errors[1].error, "PROVIDER_ERROR")

            status = kernel.route_status("personal")
            self.assertEqual(len(status["source_errors"]), 2)
            self.assertEqual(status["recent_runs"][0]["decision"], "DELIVERED")

    def test_historical_unseen_item_is_silently_absorbed_while_new_item_triggers(self) -> None:
        """[SRC-AC-001] Unseen items older than route.seeded_at are silently absorbed."""
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="normal", reason="new email"))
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

            # Advance 10 minutes; an old archived email slides into the top-N window.
            clock.advance(minutes=10)
            old_item = InboxItem(
                source="gmail",
                item_id="old-1",
                kind="email_message",
                snapshot_hash=compute_snapshot_hash({"id": "old-1", "v": 1}),
                metadata={
                    "subject": "Archived invoice",
                    "timestamp": "2026-12-13T23:00:00Z",
                },
            )
            src.items = [old_item]
            r_old = kernel.wake_route("personal")
            self.assertEqual(r_old.decision, "SILENT")
            self.assertEqual(r_old.changed_events, 0)
            self.assertFalse(r_old.delivered)
            self.assertEqual(len(flt.calls), 0)
            self.assertEqual(len(dlv.deliveries), 0)

            # Verify old_item was recorded with reported_hash == snapshot_hash.
            row = store._conn.execute(
                "SELECT reported_hash FROM inbox_events WHERE route_id = ? AND item_id = ?",
                ("personal", "old-1"),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["reported_hash"], old_item.snapshot_hash)

            # A newly seen item with timestamp >= seeded_at triggers normally.
            new_item = InboxItem(
                source="gmail",
                item_id="new-1",
                kind="email_message",
                snapshot_hash=compute_snapshot_hash({"id": "new-1", "v": 1}),
                metadata={
                    "subject": "Fresh alert",
                    "timestamp": "2026-12-14T09:00:00Z",
                },
            )
            src.items = [old_item, new_item]
            r_new = kernel.wake_route("personal")
            self.assertEqual(r_new.decision, "DELIVERED")
            self.assertEqual(r_new.changed_events, 1)
            self.assertTrue(r_new.delivered)
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(len(dlv.deliveries), 1)

    def test_remind_before_proximity_promotion_lifecycle(self) -> None:
        # Event starts at 12:00 UTC.
        event_start = "2026-12-15T12:00:00+00:00"
        event_item = InboxItem(
            source="googlecalendar",
            item_id="evt-1",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-1", "start": event_start}),
            metadata={"summary": "Client Lunch", "start": event_start},
        )
        # Start at T-120m (10:00 UTC).
        clock = FakeClock(datetime(2026, 12, 15, 10, 0, tzinfo=UTC))
        src = FakeSource("googlecalendar", [])
        delivery = FakeDelivery(accept=True)
        filter_port = FakeFilter(
            TriageDecision(
                should_notify=False,
                urgency="low",
                reason="scheduled for later",
                remind_before={"evt-1": [60, 15]},
            )
        )

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=filter_port,
                delivery_adapter=delivery,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("googlecalendar",),
                ),
                seed=True,
            )

            # T-120m: Event arrives -> TRIAGED_SILENT with remind_before=[60, 15].
            src.items = [event_item]
            res0 = kernel.wake_route("personal")
            self.assertEqual(res0.decision, "TRIAGED_SILENT")
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "evt-1"),
                ([60, 15], []),
            )
            runs0, _ = store.list_runs("personal", limit=1)
            detail0 = store.get_run_detail("personal", runs0[0]["id"])
            assert detail0 is not None
            self.assertEqual(detail0["trace"]["triage"]["remind_before"], {"evt-1": ["1h", "15m"]})

            # T-90m (10:30 UTC): unchanged and outside 60m window -> SILENT.
            clock.current = datetime(2026, 12, 15, 10, 30, tzinfo=UTC)
            res_t90 = kernel.wake_route("personal")
            self.assertEqual(res_t90.decision, "SILENT")
            self.assertEqual(len(delivery.deliveries), 0)

            # T-55m (11:05 UTC): 60m offset due -> promotes & notifies with 1h triggered.
            clock.current = datetime(2026, 12, 15, 11, 5, tzinfo=UTC)
            filter_port.decision = TriageDecision(
                should_notify=True,
                urgency="normal",
                reason="1h reminder due",
                selected_item_ids=("evt-1",),
            )
            res_t55 = kernel.wake_route("personal")
            self.assertEqual(res_t55.decision, "DELIVERED")
            self.assertEqual(len(delivery.deliveries), 1)
            payload_t55 = self._assert_compact_trigger_and_render_payload(
                kernel, delivery.deliveries[0], expected_retry=False
            )
            self.assertIn(
                "Reminder triggered: 1h before start (55 min remaining)",
                payload_t55,
            )
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "evt-1"),
                ([60, 15], [60]),
            )
            runs55, _ = store.list_runs("personal", limit=1)
            detail55 = store.get_run_detail("personal", runs55[0]["id"])
            assert detail55 is not None
            self.assertEqual(detail55["trace"]["items"][0]["status"], "remind_due")
            self.assertEqual(detail55["trace"]["items"][0]["remind_before_triggered"], "1h")
            self.assertEqual(detail55["trace"]["items"][0]["minutes_until_start"], 55)

            # T-40m (11:20 UTC): 60m already fired, 15m not due yet -> SILENT.
            clock.current = datetime(2026, 12, 15, 11, 20, tzinfo=UTC)
            res_t40 = kernel.wake_route("personal")
            self.assertEqual(res_t40.decision, "SILENT")
            self.assertEqual(len(delivery.deliveries), 1)

            # T-12m (11:48 UTC): 15m offset due -> promotes & notifies with 15m triggered.
            clock.current = datetime(2026, 12, 15, 11, 48, tzinfo=UTC)
            filter_port.decision = TriageDecision(
                should_notify=True,
                urgency="high",
                reason="15m reminder due",
                selected_item_ids=("evt-1",),
            )
            res_t12 = kernel.wake_route("personal")
            self.assertEqual(res_t12.decision, "DELIVERED")
            self.assertEqual(len(delivery.deliveries), 2)
            payload_t12 = self._assert_compact_trigger_and_render_payload(
                kernel, delivery.deliveries[1], expected_retry=False
            )
            self.assertIn(
                "Reminder triggered: 15m before start (12 min remaining)",
                payload_t12,
            )
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "evt-1"),
                ([60, 15], [60, 15]),
            )

            # T-5m (11:55 UTC): all offsets already fired -> SILENT.
            clock.current = datetime(2026, 12, 15, 11, 55, tzinfo=UTC)
            res_t5 = kernel.wake_route("personal")
            self.assertEqual(res_t5.decision, "SILENT")
            self.assertEqual(len(delivery.deliveries), 2)

    def test_remind_before_delivery_failure_does_not_consume_offset(self) -> None:
        event_start = "2026-12-15T12:00:00+00:00"
        event_item = InboxItem(
            source="googlecalendar",
            item_id="evt-retry",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-retry", "start": event_start}),
            metadata={"summary": "Doctor", "start": event_start},
        )
        clock = FakeClock(datetime(2026, 12, 15, 10, 0, tzinfo=UTC))
        src = FakeSource("googlecalendar", [event_item])
        delivery = FakeDelivery(accept=False)
        filter_port = FakeFilter(
            TriageDecision(
                should_notify=False,
                urgency="low",
                reason="remind later",
                remind_before={"evt-retry": [30]},
            )
        )

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=filter_port,
                delivery_adapter=delivery,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("googlecalendar",),
                ),
                seed=False,
            )
            # Initial silent triage sets remind_before=[30].
            self.assertEqual(kernel.wake_route("personal").decision, "TRIAGED_SILENT")

            # At T-20m: delivery fails -> offset 30 is NOT consumed.
            clock.current = datetime(2026, 12, 15, 11, 40, tzinfo=UTC)
            filter_port.decision = TriageDecision(should_notify=True, urgency="high", reason="due")
            res_fail = kernel.wake_route("personal")
            self.assertEqual(res_fail.decision, "DELIVERY_FAILED")
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "evt-retry"),
                ([30], []),
            )

            # Next poll at T-18m with delivery healthy -> retries and consumes offset 30.
            clock.current = datetime(2026, 12, 15, 11, 42, tzinfo=UTC)
            delivery.accept = True
            res_ok = kernel.wake_route("personal")
            self.assertEqual(res_ok.decision, "DELIVERED")
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "evt-retry"),
                ([30], [30]),
            )

    def test_remind_before_triage_error_does_not_consume_offset(self) -> None:
        """[TMR-AC-001] TRIAGE_ERROR leaves remind_before offset unconsumed for next-poll retry."""
        event_start = "2026-12-15T12:00:00+00:00"
        event_item = InboxItem(
            source="googlecalendar",
            item_id="evt-triage-err",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-triage-err", "start": event_start}),
            metadata={"summary": "Dentist", "start": event_start},
        )
        clock = FakeClock(datetime(2026, 12, 15, 10, 0, tzinfo=UTC))
        src = FakeSource("googlecalendar", [event_item])
        delivery = FakeDelivery(accept=True)

        filter_port = FakeFilter(
            TriageDecision(
                should_notify=False,
                urgency="low",
                reason="remind later",
                remind_before={"evt-triage-err": [30]},
            )
        )

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=filter_port,
                delivery_adapter=delivery,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("googlecalendar",),
                ),
                seed=False,
            )
            self.assertEqual(kernel.wake_route("personal").decision, "TRIAGED_SILENT")

            # At T-20m: triage fails -> TRIAGE_ERROR, offset 30 stays unconsumed.
            clock.current = datetime(2026, 12, 15, 11, 40, tzinfo=UTC)
            filter_port.exc = RuntimeError("simulated triage backend 500")
            res_err = kernel.wake_route("personal")
            self.assertEqual(res_err.decision, "TRIAGE_ERROR")
            self.assertEqual(len(delivery.deliveries), 0)
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "evt-triage-err"),
                ([30], []),
            )

            # At T-18m: triage recovers -> promotes again, delivers, and consumes offset 30.
            clock.current = datetime(2026, 12, 15, 11, 42, tzinfo=UTC)
            filter_port.exc = None
            filter_port.decision = TriageDecision(should_notify=True, urgency="high", reason="due")
            res_ok = kernel.wake_route("personal")
            self.assertEqual(res_ok.decision, "DELIVERED")
            self.assertEqual(len(delivery.deliveries), 1)
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "evt-triage-err"),
                ([30], [30]),
            )

    def test_remind_before_resets_when_event_start_moves(self) -> None:
        start_v1 = "2026-12-15T12:00:00+00:00"
        item_v1 = InboxItem(
            source="googlecalendar",
            item_id="evt-move",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-move", "start": start_v1}),
            metadata={"summary": "Sync", "start": start_v1},
        )
        clock = FakeClock(datetime(2026, 12, 15, 10, 0, tzinfo=UTC))
        src = FakeSource("googlecalendar", [item_v1])
        delivery = FakeDelivery(accept=True)
        filter_port = FakeFilter(
            TriageDecision(
                should_notify=False,
                urgency="low",
                reason="set 30m reminder",
                remind_before={"evt-move": [30]},
            )
        )

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=filter_port,
                delivery_adapter=delivery,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("googlecalendar",),
                ),
                seed=False,
            )
            self.assertEqual(kernel.wake_route("personal").decision, "TRIAGED_SILENT")

            # At 11:35 (T-25m for v1): fires 30m reminder.
            clock.current = datetime(2026, 12, 15, 11, 35, tzinfo=UTC)
            filter_port.decision = TriageDecision(
                should_notify=True, urgency="normal", reason="30m"
            )
            self.assertEqual(kernel.wake_route("personal").decision, "DELIVERED")
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "evt-move"),
                ([30], [30]),
            )

            # Event moves to 14:00 UTC -> hash changes, reminded_offsets resets to [].
            start_v2 = "2026-12-15T14:00:00+00:00"
            src.items = [
                InboxItem(
                    source="googlecalendar",
                    item_id="evt-move",
                    kind="calendar_event",
                    snapshot_hash=compute_snapshot_hash({"id": "evt-move", "start": start_v2}),
                    metadata={"summary": "Sync", "start": start_v2},
                )
            ]
            clock.current = datetime(2026, 12, 15, 11, 40, tzinfo=UTC)
            filter_port.decision = TriageDecision(
                should_notify=False,
                urgency="low",
                reason="rescheduled to 14:00",
            )
            self.assertEqual(kernel.wake_route("personal").decision, "TRIAGED_SILENT")
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "evt-move"),
                ([30], []),
            )

            # At 13:35 (T-25m for v2): fires 30m reminder for the new start time!
            clock.current = datetime(2026, 12, 15, 13, 35, tzinfo=UTC)
            filter_port.decision = TriageDecision(
                should_notify=True, urgency="normal", reason="30m"
            )
            res_v2 = kernel.wake_route("personal")
            self.assertEqual(res_v2.decision, "DELIVERED")
            self.assertEqual(len(delivery.deliveries), 2)
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "evt-move"),
                ([30], [30]),
            )

    def test_vanished_future_calendar_event_emits_removed_once_then_silent(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        evt = InboxItem(
            source="googlecalendar",
            item_id="evt-future-1",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-future-1", "status": "confirmed"}),
            metadata={
                "summary": "1:1 with Alice",
                "start": "2026-12-16T14:00:00Z",
                "end": "2026-12-16T15:00:00Z",
            },
        )
        cal = FakeSource("googlecalendar", [evt], lookahead_hours=24, track_vanished=True)
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="cancelled"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [cal]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            seed_res = kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("googlecalendar",),
                ),
                seed=True,
            )
            self.assertEqual(seed_res.decision, "SEEDED")

            # Event is still present -> SILENT.
            clock.advance(minutes=10)
            self.assertEqual(kernel.wake_route("personal").decision, "SILENT")

            # Event disappears from Google Calendar while still in future window -> vanished change!
            clock.advance(minutes=10)
            cal.items = []
            r_removed = kernel.wake_route("personal")
            self.assertEqual(r_removed.decision, "DELIVERED")
            self.assertEqual(r_removed.changed_events, 1)
            self.assertEqual(len(flt.calls), 1)
            removed_item = flt.calls[0][1][0]
            self.assertEqual(removed_item.item_id, "evt-future-1")
            self.assertEqual(removed_item.metadata["status"], "vanished")
            self.assertEqual(
                removed_item.metadata["vanished_at"],
                format_utc_timestamp(clock.now_utc()),
            )
            removed_payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[0], expected_retry=False
            )
            self.assertIn('"status": "vanished"', removed_payload)

            # Subsequent poll with event still absent -> SILENT (not emitted twice).
            clock.advance(minutes=10)
            r_after = kernel.wake_route("personal")
            self.assertEqual(r_after.decision, "SILENT")
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(len(dlv.deliveries), 1)

    def test_past_errored_and_truncated_calendar_polls_do_not_emit_false_removals(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        evt_soon = InboxItem(
            source="googlecalendar",
            item_id="evt-soon",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-soon", "status": "confirmed"}),
            metadata={
                "summary": "Morning Standup",
                "start": "2026-12-16T09:30:00Z",
                "end": "2026-12-16T10:00:00Z",
            },
        )
        evt_later = InboxItem(
            source="googlecalendar",
            item_id="evt-later",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-later", "status": "confirmed"}),
            metadata={
                "summary": "Afternoon Sync",
                "start": "2026-12-16T16:00:00Z",
                "end": "2026-12-16T17:00:00Z",
            },
        )
        cal = FakeSource("googlecalendar", [evt_soon, evt_later], lookahead_hours=24)
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="change"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [cal]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("googlecalendar",),
                ),
                seed=True,
            )

            # 1. Errored calendar poll with empty items -> NO false removal.
            clock.advance(minutes=10)
            cal.items = []
            cal.error = "PROVIDER_ERROR: transient"
            r_err = kernel.wake_route("personal")
            self.assertEqual(r_err.decision, "SILENT")
            self.assertEqual(len(flt.calls), 0)

            # 2. Truncated calendar poll missing evt_later -> NO false removal.
            clock.advance(minutes=10)
            cal.error = None
            cal.last_poll_truncated = True
            cal.items = [evt_soon]
            r_trunc = kernel.wake_route("personal")
            self.assertEqual(r_trunc.decision, "SILENT")
            self.assertEqual(len(flt.calls), 0)

            # 3. Advance clock past evt_soon start (09:30 -> 10:00): evt_soon disappears naturally.
            clock.advance(minutes=40)
            cal.last_poll_truncated = False
            cal.items = [evt_later]
            r_past = kernel.wake_route("personal")
            self.assertEqual(r_past.decision, "SILENT")
            self.assertEqual(len(flt.calls), 0)
            self.assertEqual(len(dlv.deliveries), 0)

    def test_per_source_state_tracks_seed_and_recovery_independently(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        gmail = FakeSource("gmail", [])
        cal = FakeSource("googlecalendar", [], error="CONNECTION_REQUIRED", lookahead_hours=24)
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="normal", reason="recovered"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [gmail, cal]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            seed_res = kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("gmail", "googlecalendar"),
                ),
                seed=True,
            )
            self.assertEqual(seed_res.decision, "SEEDED")

            states_after_seed = store.route_status("personal")["source_states"]
            self.assertEqual(states_after_seed["gmail"]["seeded_at"], "2026-12-16T09:00:00+00:00")
            self.assertEqual(states_after_seed["gmail"]["last_ok_at"], "2026-12-16T09:00:00+00:00")
            self.assertEqual(states_after_seed["gmail"]["last_error"], "")
            self.assertIsNone(states_after_seed["googlecalendar"]["seeded_at"])
            self.assertIsNone(states_after_seed["googlecalendar"]["last_ok_at"])
            self.assertEqual(
                states_after_seed["googlecalendar"]["last_error"], "CONNECTION_REQUIRED"
            )

            # Advance 10m: gmail gets an old pre-seed email (absorbed as historical),
            # while googlecalendar recovers with an item timestamped before route seed (surfaced!).
            clock.advance(minutes=10)
            gmail.items = [
                InboxItem(
                    source="gmail",
                    item_id="old-mail",
                    kind="email_message",
                    snapshot_hash=compute_snapshot_hash({"id": "old-mail"}),
                    metadata={"subject": "Old mail", "timestamp": "2026-12-16T08:00:00Z"},
                )
            ]
            cal.error = None
            cal.items = [
                InboxItem(
                    source="googlecalendar",
                    item_id="cal-rec",
                    kind="calendar_event",
                    snapshot_hash=compute_snapshot_hash({"id": "cal-rec"}),
                    metadata={
                        "summary": "Recovered Meeting",
                        "start": "2026-12-16T15:00:00Z",
                        "timestamp": "2026-12-16T08:30:00Z",
                    },
                )
            ]
            r_rec = kernel.wake_route("personal")
            self.assertEqual(r_rec.decision, "DELIVERED")
            self.assertEqual(r_rec.changed_events, 1)
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual([item.item_id for item in flt.calls[0][1]], ["cal-rec"])

            states_after_rec = store.route_status("personal")["source_states"]
            self.assertEqual(states_after_rec["gmail"]["seeded_at"], "2026-12-16T09:00:00+00:00")
            self.assertEqual(states_after_rec["gmail"]["last_ok_at"], "2026-12-16T09:10:00+00:00")
            self.assertEqual(
                states_after_rec["googlecalendar"]["seeded_at"], "2026-12-16T09:10:00+00:00"
            )
            self.assertEqual(
                states_after_rec["googlecalendar"]["last_ok_at"], "2026-12-16T09:10:00+00:00"
            )
            self.assertEqual(states_after_rec["googlecalendar"]["last_error"], "")

    def test_vanished_gmail_zero_loop_three_poll_lifecycle(self) -> None:
        """[SRC-AC-003] Vanished items trigger bounded refetch and settle without poll loops."""
        clock = FakeClock(datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC))
        unread_email = InboxItem(
            source="gmail",
            item_id="msg-1",
            kind="email_message",
            snapshot_hash=compute_snapshot_hash(
                {
                    "id": "msg-1",
                    "threadId": "th-1",
                    "labels": ["INBOX", "UNREAD"],
                    "timestamp": "t1",
                }
            ),
            metadata={
                "unread": True,
                "labels": ["INBOX", "UNREAD"],
                "subject": "Urgent Contract",
                "sender": "legal@example.com",
                "timestamp": "2026-12-17T08:50:00Z",
            },
        )
        read_email = InboxItem(
            source="gmail",
            item_id="msg-1",
            kind="email_message",
            snapshot_hash=compute_snapshot_hash(
                {"id": "msg-1", "threadId": "th-1", "labels": ["INBOX"], "timestamp": "t1"}
            ),
            metadata={
                "unread": False,
                "labels": ["INBOX"],
                "subject": "Urgent Contract",
                "sender": "legal@example.com",
                "timestamp": "2026-12-17T08:50:00Z",
            },
        )
        gmail = FakeRefetchSource(
            "gmail",
            [unread_email],
            refetch_fn=lambda ids: RefetchResult(items=[read_email] if "msg-1" in ids else []),
            track_vanished=True,
        )
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="normal", reason="marked read"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [gmail]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            # Poll 1 (seed): sees unread email -> in_latest_poll = 1.
            self.assertEqual(
                kernel.bind_route(
                    RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                    seed=True,
                ).decision,
                "SEEDED",
            )

            # Poll 2: unread email omitted -> refetched as read (unread: False) -> surfaced once.
            clock.advance(minutes=10)
            gmail.items = []
            r2 = kernel.wake_route("personal")
            self.assertEqual(r2.decision, "DELIVERED")
            self.assertEqual(r2.changed_events, 1)
            self.assertEqual(gmail.refetch_calls, [["msg-1"]])
            self.assertEqual(len(flt.calls), 1)
            self.assertFalse(flt.calls[0][1][0].metadata["unread"])

            # Poll 3: still omitted -> SILENT with ZERO additional refetch calls (no loop!).
            clock.advance(minutes=10)
            r3 = kernel.wake_route("personal")
            self.assertEqual(r3.decision, "SILENT")
            self.assertEqual(gmail.refetch_calls, [["msg-1"]])
            self.assertEqual(len(flt.calls), 1)

    def test_vanished_calendar_distinguishes_cancelled_deleted_rescheduled_and_elapsed(
        self,
    ) -> None:
        clock = FakeClock(datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC))
        evt_cancel = InboxItem(
            source="googlecalendar",
            item_id="evt-cancel",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-cancel", "status": "confirmed"}),
            metadata={
                "summary": "Cancel Me",
                "status": "confirmed",
                "start": "2026-12-17T14:00:00Z",
            },
        )
        evt_del = InboxItem(
            source="googlecalendar",
            item_id="evt-del",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-del", "status": "confirmed"}),
            metadata={
                "summary": "Delete Me",
                "status": "confirmed",
                "start": "2026-12-17T15:00:00Z",
            },
        )
        evt_move = InboxItem(
            source="googlecalendar",
            item_id="evt-move",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash(
                {"id": "evt-move", "start": "2026-12-17T16:00:00Z"}
            ),
            metadata={"summary": "Move Me", "status": "confirmed", "start": "2026-12-17T16:00:00Z"},
        )
        evt_past = InboxItem(
            source="googlecalendar",
            item_id="evt-past",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-past", "status": "confirmed"}),
            metadata={
                "summary": "Past Event",
                "status": "confirmed",
                "start": "2026-12-17T09:15:00Z",
            },
        )

        def _refetch(ids: list[str]) -> RefetchResult:
            items: list[InboxItem] = []
            deleted: list[str] = []
            for item_id in ids:
                if item_id == "evt-cancel":
                    items.append(
                        InboxItem(
                            source="googlecalendar",
                            item_id="evt-cancel",
                            kind="calendar_event",
                            snapshot_hash=compute_snapshot_hash(
                                {"id": "evt-cancel", "status": "cancelled"}
                            ),
                            metadata={
                                "summary": "Cancel Me",
                                "status": "cancelled",
                                "start": "2026-12-17T14:00:00Z",
                            },
                        )
                    )
                elif item_id == "evt-move":
                    items.append(
                        InboxItem(
                            source="googlecalendar",
                            item_id="evt-move",
                            kind="calendar_event",
                            snapshot_hash=compute_snapshot_hash(
                                {"id": "evt-move", "start": "2026-12-22T16:00:00Z"}
                            ),
                            metadata={
                                "summary": "Move Me",
                                "status": "confirmed",
                                "start": "2026-12-22T16:00:00Z",
                            },
                        )
                    )
                elif item_id == "evt-del":
                    deleted.append(item_id)
            return RefetchResult(items=items, deleted_ids=deleted)

        cal = FakeRefetchSource(
            "googlecalendar",
            [evt_cancel, evt_del, evt_move, evt_past],
            refetch_fn=_refetch,
            lookahead_hours=24,
            track_vanished=True,
        )
        flt = FakeFilter(
            TriageDecision(should_notify=True, urgency="high", reason="schedule changed")
        )
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [cal]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal", session_key="discord:1", sources=("googlecalendar",)
                ),
                seed=True,
            )

            # Advance past evt_past (09:15 -> 09:30) and drop all 4 events from poll.
            clock.advance(minutes=30)
            cal.items = []
            res = kernel.wake_route("personal")
            self.assertEqual(res.decision, "DELIVERED")
            self.assertEqual(res.changed_events, 3)
            # evt-past must NOT be refetched.
            self.assertEqual(sorted(cal.refetch_calls[0]), ["evt-cancel", "evt-del", "evt-move"])

            by_id = {item.item_id: item for item in flt.calls[0][1]}
            self.assertEqual(by_id["evt-cancel"].metadata["status"], "cancelled")
            self.assertEqual(by_id["evt-del"].metadata["status"], "deleted")
            self.assertIn("deleted_at", by_id["evt-del"].metadata)
            self.assertEqual(by_id["evt-move"].metadata["start"], "2026-12-22T16:00:00Z")
            self.assertNotIn("evt-past", by_id)

            # Next poll stays SILENT with zero refetch calls.
            clock.advance(minutes=10)
            self.assertEqual(kernel.wake_route("personal").decision, "SILENT")
            self.assertEqual(len(cal.refetch_calls), 1)

    def test_vanished_burst_cap_overflow_skips_refetch_and_synthesizes_vanished(self) -> None:
        clock = FakeClock(datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC))
        emails = [
            InboxItem(
                source="gmail",
                item_id=f"m-{i}",
                kind="email_message",
                snapshot_hash=compute_snapshot_hash({"id": f"m-{i}", "unread": True}),
                metadata={"subject": f"Bulk {i}", "unread": True},
            )
            for i in range(4)
        ]
        gmail = FakeRefetchSource(
            "gmail",
            emails,
            refetch_fn=lambda ids: RefetchResult(),
            track_vanished=True,
            max_refetch_per_poll=3,
        )
        flt = FakeFilter(
            TriageDecision(should_notify=True, urgency="normal", reason="bulk vanished")
        )
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [gmail]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )

            clock.advance(minutes=10)
            gmail.items = []
            res = kernel.wake_route("personal")
            self.assertEqual(res.decision, "DELIVERED")
            self.assertEqual(res.changed_events, 4)
            # Zero refetch API calls issued when burst exceeds cap.
            self.assertEqual(gmail.refetch_calls, [])
            for item in flt.calls[0][1]:
                self.assertEqual(item.metadata["status"], "vanished")
                self.assertIn("vanished_at", item.metadata)

            runs, _ = store.list_runs("personal", limit=1)
            detail = store.get_run_detail("personal", runs[0]["id"])
            assert detail is not None
            self.assertTrue(detail["trace"]["vanished_refetch"]["gmail"]["vanished_refetch_capped"])

    def test_vanished_transient_error_falls_back_once_with_warning_and_no_loop(self) -> None:
        clock = FakeClock(datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC))
        email = InboxItem(
            source="gmail",
            item_id="m-transient",
            kind="email_message",
            snapshot_hash=compute_snapshot_hash({"id": "m-transient", "unread": True}),
            metadata={"subject": "Flaky", "unread": True},
        )
        gmail = FakeRefetchSource(
            "gmail",
            [email],
            refetch_fn=lambda ids: RefetchResult(
                failed_ids=list(ids), error="RATE_LIMITED: 429 Too Many Requests"
            ),
            track_vanished=True,
        )
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="normal", reason="vanished"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [gmail]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )

            clock.advance(minutes=10)
            gmail.items = []
            res = kernel.wake_route("personal")
            self.assertEqual(res.decision, "DELIVERED")
            self.assertEqual(len(gmail.refetch_calls), 1)
            self.assertEqual(len(res.source_errors), 1)
            self.assertIn("429", res.source_errors[0].error)
            vanished = flt.calls[0][1][0]
            self.assertEqual(vanished.metadata["status"], "vanished")
            self.assertIn("429", vanished.metadata["refetch_error"])

            # Next poll does NOT retry or loop.
            clock.advance(minutes=10)
            r_next = kernel.wake_route("personal")
            self.assertEqual(r_next.decision, "SILENT")
            self.assertEqual(len(gmail.refetch_calls), 1)

    def test_vanished_disabled_and_truncated_poll_guards(self) -> None:
        clock = FakeClock(datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC))
        email = InboxItem(
            source="gmail",
            item_id="m-off",
            kind="email_message",
            snapshot_hash=compute_snapshot_hash({"id": "m-off"}),
            metadata={"subject": "Ignore vanished"},
        )
        custom = InboxItem(
            source="linear-issues",
            item_id="iss-1",
            kind="connector_item",
            snapshot_hash=compute_snapshot_hash({"id": "iss-1"}),
            metadata={"title": "Issue 1"},
        )
        cal_evt = InboxItem(
            source="googlecalendar",
            item_id="evt-trunc",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-trunc"}),
            metadata={"summary": "Keep Me", "start": "2026-12-17T15:00:00Z"},
        )
        gmail_off = FakeRefetchSource(
            "gmail", [email], refetch_fn=lambda ids: RefetchResult(), track_vanished=False
        )
        custom_src = FakeSource("linear-issues", [custom])
        cal = FakeRefetchSource(
            "googlecalendar",
            [cal_evt],
            refetch_fn=lambda ids: RefetchResult(deleted_ids=list(ids)),
            lookahead_hours=24,
            track_vanished=True,
        )
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="normal", reason="change"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [gmail_off, custom_src, cal]},
                filter_port=flt,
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

            # Drop items from gmail (track_vanished=False), custom (unsupported),
            # and calendar (truncated=True) -> ALL must stay SILENT with zero refetch calls.
            clock.advance(minutes=10)
            gmail_off.items = []
            custom_src.items = []
            cal.items = []
            cal.last_poll_truncated = True
            r_trunc = kernel.wake_route("personal")
            self.assertEqual(r_trunc.decision, "SILENT")
            self.assertEqual(gmail_off.refetch_calls, [])
            self.assertEqual(cal.refetch_calls, [])

            # Because the truncated calendar poll preserved in_latest_poll=1,
            # the next non-truncated empty calendar poll DOES detect evt-trunc.
            clock.advance(minutes=10)
            cal.last_poll_truncated = False
            r_after = kernel.wake_route("personal")
            self.assertEqual(r_after.decision, "DELIVERED")
            self.assertEqual(cal.refetch_calls, [["evt-trunc"]])
            self.assertEqual(flt.calls[0][1][0].metadata["status"], "deleted")

    def test_build_vanished_refetch_fallback_bounds_error_and_synthesizes_items(self) -> None:
        from waltz.kernel.ingestion import build_vanished_refetch_fallback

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
        self.assertEqual(source_error.source, "gmail")
        self.assertEqual(source_error.error, long_err)
        self.assertEqual(len(synthesized), 1)
        self.assertEqual(synthesized[0].item_id, "msg-1")
        self.assertEqual(
            diag,
            {
                "candidates": 1,
                "cap": 5,
                "vanished_refetch_capped": False,
                "refetched": 0,
                "deleted": 0,
                "vanished": 1,
                "error": "e" * 200,
            },
        )

    def test_apply_refetch_result_reconciles_refetched_deleted_and_vanished_items(self) -> None:
        from waltz.kernel.ingestion import apply_refetch_result
        from waltz.kernel.models import SourceError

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
        self.assertEqual([item.item_id for item in polled_items], ["m-refetch", "m-del", "m-miss"])
        self.assertEqual(polled_items[1].metadata["status"], "deleted")
        self.assertEqual(polled_items[2].metadata["status"], "vanished")
        self.assertEqual(polled_items[2].metadata["refetch_error"], "partial timeout")
        self.assertEqual(len(source_errors), 1)
        self.assertIn("partial timeout", source_errors[0].error)
        self.assertEqual(
            diag,
            {
                "candidates": 3,
                "cap": 10,
                "vanished_refetch_capped": False,
                "refetched": 1,
                "deleted": 1,
                "vanished": 1,
                "error": "partial timeout",
            },
        )


if __name__ == "__main__":
    unittest.main()
