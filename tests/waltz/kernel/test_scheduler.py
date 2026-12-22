"""Offline unit tests for waltz.kernel.scheduler."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

from waltz.kernel.models import RouteConfig
from waltz.kernel.scheduler import ScheduledWake, WaltzScheduler
from waltz.kernel.store import WaltzStore, format_utc_timestamp


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now_utc(self) -> datetime:
        return self.current

    def advance(self, **kwargs: int) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current


class TestWaltzScheduler(unittest.TestCase):
    def test_periodic_poll_due_interval(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        with WaltzStore(":memory:") as store:
            scheduler = WaltzScheduler(store, clock=clock)
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="sess-1",
                    poll_interval_sec=600,
                ),
                format_utc_timestamp(clock.now_utc()),
            )

            # Never run or seeded -> poll is immediately due.
            self.assertTrue(scheduler.is_poll_due("personal"))

            # Record a seed run at 09:00:00 -> not due at 09:05:00.
            store.mark_seeded("personal", format_utc_timestamp(clock.now_utc()))
            store.record_run(
                "personal",
                trigger="seed",
                started_at=format_utc_timestamp(clock.now_utc()),
                finished_at=format_utc_timestamp(clock.now_utc()),
                changed_events=0,
                due_timers=0,
                decision="SEEDED",
                source_errors=[],
            )
            clock.advance(minutes=5)
            self.assertFalse(scheduler.is_poll_due("personal"))

            # At 09:10:00 (600s elapsed) -> poll is due.
            clock.advance(minutes=5)
            self.assertTrue(scheduler.is_poll_due("personal"))
            self.assertEqual(
                scheduler.due_wakes(),
                [ScheduledWake(route_id="personal", trigger="poll", force_brief=False)],
            )

    def test_daily_brief_respects_timezone_and_fires_once_per_local_day(self) -> None:
        """[BRIEF-AC-001] Daily brief fires once per local calendar day in the route timezone."""
        # 2026-12-14 22:30 UTC == 2026-12-15 07:30 Asia/Tokyo (+09:00).
        clock = FakeClock(datetime(2026, 12, 14, 22, 30, 0, tzinfo=UTC))
        with WaltzStore(":memory:") as store:
            scheduler = WaltzScheduler(store, clock=clock)
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="sess-1",
                    poll_interval_sec=600,
                    daily_brief_time="08:00",
                    timezone="Asia/Tokyo",
                ),
                format_utc_timestamp(clock.now_utc()),
            )
            store.mark_seeded("personal", format_utc_timestamp(clock.now_utc()))

            # 07:30 JST -> not due yet.
            self.assertFalse(scheduler.is_daily_brief_due("personal"))

            # 08:00 JST (23:00 UTC) -> due for local date 2026-12-15.
            clock.advance(minutes=30)
            self.assertTrue(scheduler.is_daily_brief_due("personal"))
            self.assertEqual(
                scheduler.due_wakes(),
                [ScheduledWake(route_id="personal", trigger="daily_brief", force_brief=True)],
            )

            # Mark 2026-12-15 delivered -> must not fire again later the same local day.
            store.update_last_daily_brief_date(
                "personal",
                "2026-12-15",
                format_utc_timestamp(clock.now_utc()),
            )
            clock.advance(hours=2)
            self.assertFalse(scheduler.is_daily_brief_due("personal"))

            # Next day 08:00 JST (2026-12-15 23:00 UTC == 2026-12-16 08:00 JST) -> due again.
            clock.advance(hours=22)
            self.assertTrue(scheduler.is_daily_brief_due("personal"))

    def test_daily_brief_disabled_suppresses_due_brief(self) -> None:
        # 2026-12-14 23:00 UTC == 2026-12-15 08:00 Asia/Tokyo (+09:00).
        clock = FakeClock(datetime(2026, 12, 14, 23, 0, 0, tzinfo=UTC))
        now_iso = format_utc_timestamp(clock.now_utc())
        with WaltzStore(":memory:") as store:
            scheduler = WaltzScheduler(store, clock=clock)
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="sess-1",
                    poll_interval_sec=3600,
                    daily_brief_time="08:00",
                    timezone="Asia/Tokyo",
                    settings={"daily_brief_enabled": False},
                ),
                now_iso,
            )
            store.mark_seeded("personal", now_iso)

            # Time is due (08:00 JST), but daily_brief_enabled=False suppresses it.
            self.assertFalse(scheduler.is_daily_brief_due("personal"))
            self.assertEqual(scheduler.due_wakes(), [])

    def test_followup_timer_priority_and_multi_route(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        now_iso = format_utc_timestamp(clock.now_utc())
        with WaltzStore(":memory:") as store:
            scheduler = WaltzScheduler(store, clock=clock)
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="sess-p",
                    poll_interval_sec=3600,
                    daily_brief_time="08:00",
                    timezone="UTC",
                ),
                now_iso,
            )
            store.upsert_route(
                RouteConfig(
                    route_id="work",
                    session_key="sess-w",
                    poll_interval_sec=3600,
                    daily_brief_time=None,
                    timezone="UTC",
                ),
                now_iso,
            )
            store.mark_seeded("personal", now_iso)
            store.mark_seeded("work", now_iso)

            # Add due timer on work, future timer on personal.
            store.add_timer(
                route_id="work",
                kind="followup",
                due_at="2026-12-14T08:55:00+00:00",
                title="Review PR",
                created_at=now_iso,
            )
            store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T10:00:00+00:00",
                title="Evening reminder",
                created_at=now_iso,
            )

            wakes = scheduler.due_wakes()
            self.assertEqual(
                wakes,
                [
                    ScheduledWake(route_id="personal", trigger="daily_brief", force_brief=True),
                    ScheduledWake(route_id="work", trigger="followup", force_brief=False),
                ],
            )

    def test_quiet_hours_overnight_and_daytime_suppress_only_polls(self) -> None:
        """[WAKE-AC-007] Quiet Hours suppress periodic polls while allowing briefs and timers."""
        # 2026-12-14 17:00 UTC == 2026-12-15 02:00 Asia/Tokyo (+09:00).
        clock = FakeClock(datetime(2026, 12, 14, 17, 0, 0, tzinfo=UTC))
        with WaltzStore(":memory:") as store:
            scheduler = WaltzScheduler(store, clock=clock)
            store.upsert_route(
                RouteConfig(
                    route_id="overnight",
                    session_key="sess-1",
                    poll_interval_sec=300,
                    daily_brief_time="02:00",
                    timezone="Asia/Tokyo",
                    settings={
                        "quiet_hours": {
                            "enabled": True,
                            "start": "23:00",
                            "end": "07:00",
                        }
                    },
                ),
                format_utc_timestamp(clock.now_utc()),
            )
            # At 02:00 local -> inside 23:00-07:00 quiet hours: poll suppressed.
            self.assertTrue(scheduler.is_quiet_hours("overnight"))
            self.assertFalse(scheduler.is_poll_due("overnight"))
            # Daily brief is unaffected by quiet hours.
            self.assertTrue(scheduler.is_daily_brief_due("overnight"))
            self.assertEqual(
                scheduler.due_wakes(),
                [ScheduledWake(route_id="overnight", trigger="daily_brief", force_brief=True)],
            )

            # Mark daily brief done; due followup timer still fires during quiet hours.
            store.update_last_daily_brief_date(
                "overnight",
                "2026-12-15",
                format_utc_timestamp(clock.now_utc()),
            )
            timer = store.add_timer(
                route_id="overnight",
                kind="followup",
                due_at="2026-12-14T16:55:00+00:00",
                title="Urgent follow-up",
                created_at="2026-12-14T16:00:00+00:00",
            )
            self.assertEqual(
                scheduler.due_wakes(),
                [ScheduledWake(route_id="overnight", trigger="followup", force_brief=False)],
            )
            store.complete_timers("overnight", [timer.id], format_utc_timestamp(clock.now_utc()))
            # With no brief or timer due, poll remains suppressed during quiet hours.
            self.assertEqual(scheduler.due_wakes(), [])

            # Advance 8 hours -> 10:00 JST (01:00 UTC) -> outside quiet hours -> poll allowed.
            clock.advance(hours=8)
            self.assertFalse(scheduler.is_quiet_hours("overnight"))
            self.assertTrue(scheduler.is_poll_due("overnight"))
            self.assertEqual(
                scheduler.due_wakes(),
                [ScheduledWake(route_id="overnight", trigger="poll", force_brief=False)],
            )

            # Daytime quiet hours 12:00-13:00 UTC.
            store.upsert_route(
                RouteConfig(
                    route_id="daytime",
                    session_key="sess-2",
                    poll_interval_sec=300,
                    timezone="UTC",
                    settings={
                        "quiet_hours": {
                            "enabled": True,
                            "start": "12:00",
                            "end": "13:00",
                        }
                    },
                ),
                format_utc_timestamp(clock.now_utc()),
            )
            self.assertFalse(
                scheduler.is_poll_due("daytime", now=datetime(2026, 12, 15, 12, 30, tzinfo=UTC))
            )
            self.assertTrue(
                scheduler.is_poll_due("daytime", now=datetime(2026, 12, 15, 13, 0, tzinfo=UTC))
            )

    def test_due_outbox_emits_outbox_retry_wake_respecting_backoff_and_expiry(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 1, 0, 0, tzinfo=UTC))
        now_iso = format_utc_timestamp(clock.now_utc())
        with WaltzStore(":memory:") as store:
            scheduler = WaltzScheduler(store, clock=clock)
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="sess-1",
                    poll_interval_sec=3600,
                    timezone="UTC",
                    settings={
                        "quiet_hours": {
                            "enabled": True,
                            "start": "00:00",
                            "end": "06:00",
                        }
                    },
                ),
                now_iso,
            )
            store.mark_seeded("personal", now_iso)

            # Enqueue pending outbox row and schedule retry 60s in the future.
            record = store.enqueue_outbox(
                "personal",
                digest_hash="deadbeef12345678",
                summary="retry me",
                payload_data={"trigger": "poll"},
                now_iso=now_iso,
                expires_at=format_utc_timestamp(clock.now_utc() + timedelta(hours=6)),
                items=[],
                timer_ids=[],
            )
            assert record is not None
            store.mark_outbox_retry(
                "personal",
                record.id,
                next_retry_at=format_utc_timestamp(clock.now_utc() + timedelta(seconds=60)),
                last_error="transient",
                now_iso=now_iso,
            )

            # Before backoff expires -> not due yet.
            clock.advance(seconds=30)
            self.assertFalse(scheduler.has_due_outbox("personal"))
            self.assertEqual(scheduler.due_wakes(), [])

            # At backoff -> emits outbox_retry even during quiet hours.
            clock.advance(seconds=30)
            self.assertTrue(scheduler.is_quiet_hours("personal"))
            self.assertTrue(scheduler.has_due_outbox("personal"))
            self.assertEqual(
                scheduler.due_wakes(),
                [ScheduledWake(route_id="personal", trigger="outbox_retry", force_brief=False)],
            )

            # If next_retry_at exceeds TTL, has_due_outbox still wakes once expires_at passes.
            store.mark_outbox_retry(
                "personal",
                record.id,
                next_retry_at=format_utc_timestamp(clock.now_utc() + timedelta(hours=10)),
                last_error="transient",
                now_iso=format_utc_timestamp(clock.now_utc()),
            )
            self.assertFalse(scheduler.has_due_outbox("personal"))
            clock.advance(hours=6)
            self.assertTrue(scheduler.has_due_outbox("personal"))
            self.assertEqual(
                scheduler.due_wakes(),
                [ScheduledWake(route_id="personal", trigger="outbox_retry", force_brief=False)],
            )

            # Once expired -> outbox_retry is no longer due and scheduler falls back to normal poll.
            store.expire_stale_outbox(
                "personal",
                clock.now_utc(),
                format_utc_timestamp(clock.now_utc()),
            )
            self.assertFalse(scheduler.has_due_outbox("personal"))
            self.assertEqual(
                scheduler.due_wakes(),
                [ScheduledWake(route_id="personal", trigger="poll", force_brief=False)],
            )

    def test_due_wakes_queries_route_meta_once_per_route(self) -> None:
        with WaltzStore(":memory:") as store:
            clock = FakeClock(datetime(2026, 12, 17, 10, 0, tzinfo=UTC))
            now_iso = format_utc_timestamp(clock.now_utc())
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    poll_interval_sec=300,
                    daily_brief_time="08:00",
                    timezone="UTC",
                    settings={
                        "daily_brief_enabled": True,
                        "quiet_hours": {"enabled": True, "start": "23:00", "end": "07:00"},
                    },
                ),
                now_iso,
            )
            store.update_last_daily_brief_date("personal", "2026-12-17", now_iso)
            store.mark_seeded("personal", now_iso)
            clock.advance(minutes=10)

            original_get_route_meta = store.get_route_meta
            call_count = 0

            def counting_get_route_meta(route_id: str) -> dict[str, object] | None:
                nonlocal call_count
                call_count += 1
                return original_get_route_meta(route_id)

            store.get_route_meta = counting_get_route_meta  # type: ignore[method-assign]
            scheduler = WaltzScheduler(store=store, clock=clock)
            wakes = scheduler.due_wakes()

            self.assertEqual(
                wakes,
                [ScheduledWake(route_id="personal", trigger="poll", force_brief=False)],
            )
            self.assertEqual(call_count, 1)


if __name__ == "__main__":
    unittest.main()
