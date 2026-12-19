"""Offline unit tests for waltz.kernel.store and waltz.kernel.models."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

from waltz.kernel.store import WaltzStore, format_utc_timestamp


class TestTimersStore(unittest.TestCase):
    def test_timers_due_filtering_and_completion(self) -> None:
        with WaltzStore(":memory:") as store:
            created = "2026-12-14T08:00:00+00:00"
            t_due = store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T09:00:00Z",
                title="Check flight status",
                payload={"flight": "NH101"},
                created_at=created,
            )
            t_future = store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T12:00:00+00:00",
                title="Afternoon check",
                created_at=created,
            )

            now = datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC)
            due = store.get_due_timers("personal", now)
            self.assertEqual([t.id for t in due], [t_due.id])

            store.complete_timers("personal", [t_due.id], format_utc_timestamp(now))
            self.assertEqual(store.get_due_timers("personal", now), [])
            pending = store.list_timers("personal", status="pending")
            self.assertEqual([t.id for t in pending], [t_future.id])

    def test_cancel_timer_updates_pending_and_ignores_non_pending_or_missing(self) -> None:
        with WaltzStore(":memory:") as store:
            created = "2026-12-14T08:00:00+00:00"
            done_at = "2026-12-14T09:00:00+00:00"
            cancelled_at = "2026-12-14T09:30:00+00:00"
            t_pending = store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T11:00:00+00:00",
                title="Cancel me",
                created_at=created,
            )
            t_done = store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T08:30:00+00:00",
                title="Already done",
                created_at=created,
            )
            store.complete_timers("personal", [t_done.id], done_at)

            # Wrong route_id or missing timer -> False.
            self.assertFalse(store.cancel_timer("work", t_pending.id, cancelled_at))
            self.assertFalse(store.cancel_timer("personal", "missing-id", cancelled_at))
            # Already completed timer -> False.
            self.assertFalse(store.cancel_timer("personal", t_done.id, cancelled_at))

            # Pending timer -> True, moves to cancelled with completed_at set.
            self.assertTrue(store.cancel_timer("personal", t_pending.id, cancelled_at))
            # Cancelling again -> False.
            self.assertFalse(store.cancel_timer("personal", t_pending.id, cancelled_at))

            self.assertEqual(store.list_timers("personal", status="pending"), [])
            cancelled = store.list_timers("personal", status="cancelled")
            self.assertEqual(len(cancelled), 1)
            self.assertEqual(cancelled[0].id, t_pending.id)
            self.assertEqual(cancelled[0].status, "cancelled")
            self.assertEqual(cancelled[0].completed_at, cancelled_at)


if __name__ == "__main__":
    unittest.main()
