"""Offline unit tests for waltz.kernel.store and waltz.kernel.models."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

from waltz.kernel.models import (
    InboxItem,
    RouteConfig,
    SourceError,
    compute_snapshot_hash,
)
from waltz.kernel.store import WaltzStore, format_utc_timestamp


class TestOutboxStoreContracts(unittest.TestCase):
    def test_enqueue_retry_expire_and_due_queries(self) -> None:
        t0 = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
        t0_iso = format_utc_timestamp(t0)
        with WaltzStore(":memory:") as store:
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="agent:main:dm:1", sources=("gmail",)),
                t0_iso,
            )
            timer = store.add_timer(
                "personal",
                "followup",
                due_at=t0_iso,
                title="Ping client",
                created_at=t0_iso,
            )
            record = store.enqueue_outbox(
                "personal",
                digest_hash="digest-retry-1",
                summary="Retryable wake",
                payload_data={"due_timers": [{"id": timer.id}]},
                now_iso=t0_iso,
                expires_at=format_utc_timestamp(t0 + timedelta(hours=1)),
                items=[],
                timer_ids=[timer.id],
            )
            self.assertIsNotNone(record)
            assert record is not None
            self.assertEqual(record.status, "pending")
            self.assertTrue(store.has_due_outbox("personal", t0))
            self.assertEqual(len(store.get_due_pending_outbox("personal", t0)), 1)

            # Schedule retry 10 minutes later
            retry_at = format_utc_timestamp(t0 + timedelta(minutes=10))
            status = store.mark_outbox_retry(
                "personal",
                record.id,
                next_retry_at=retry_at,
                last_error="gateway busy",
                now_iso=t0_iso,
            )
            self.assertEqual(status, "pending")
            self.assertFalse(store.has_due_outbox("personal", t0 + timedelta(minutes=5)))
            self.assertEqual(
                len(store.get_due_pending_outbox("personal", t0 + timedelta(minutes=5))),
                0,
            )
            self.assertEqual(
                len(
                    store.get_due_pending_outbox(
                        "personal",
                        t0 + timedelta(minutes=5),
                        ignore_backoff=True,
                    )
                ),
                1,
            )
            self.assertTrue(store.has_due_outbox("personal", t0 + timedelta(minutes=10)))

            # Expire stale outbox past TTL and verify linked delivering timer expires too
            t_expired = t0 + timedelta(hours=2)
            expired = store.expire_stale_outbox(
                "personal",
                t_expired,
                format_utc_timestamp(t_expired),
            )
            self.assertEqual(len(expired), 1)
            self.assertEqual(expired[0].status, "expired")
            self.assertEqual(store.get_outbox_status("personal", "digest-retry-1"), "expired")
            timers = store.list_timers("personal")
            self.assertEqual(timers[0].status, "expired")

    def test_mark_outbox_sent_and_commit_delivery_are_atomic(self) -> None:
        t0 = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
        t0_iso = format_utc_timestamp(t0)
        with WaltzStore(":memory:") as store:
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="agent:main:dm:1", sources=("gmail",)),
                t0_iso,
            )
            meta = {"title": "Urgent alert"}
            item = InboxItem(
                source="gmail",
                item_id="m-1",
                kind="email",
                snapshot_hash=compute_snapshot_hash(meta),
                metadata=meta,
            )
            changed = store.upsert_and_diff_events("personal", [item], t0_iso)
            self.assertEqual(len(changed), 1)

            timer = store.add_timer(
                "personal",
                "followup",
                due_at=t0_iso,
                title="Follow up",
                created_at=t0_iso,
            )
            record = store.enqueue_outbox(
                "personal",
                digest_hash="digest-sent-1",
                summary="Wake",
                payload_data={"due_timers": [{"id": timer.id}]},
                now_iso=t0_iso,
                expires_at=None,
                items=changed,
                timer_ids=[timer.id],
            )
            self.assertIsNotNone(record)
            assert record is not None
            store.mark_outbox_sent(
                "personal",
                record.id,
                items=changed,
                timer_ids=[timer.id],
                now_iso=t0_iso,
                daily_brief_date="2026-12-19",
            )
            fetched = store.get_outbox_by_id(record.id)
            self.assertIsNotNone(fetched)
            assert fetched is not None
            self.assertEqual(fetched.status, "sent")
            self.assertEqual(store.list_timers("personal")[0].status, "done")
            meta_row = store.get_route_meta("personal")
            assert meta_row is not None
            self.assertEqual(meta_row["last_daily_brief_date"], "2026-12-19")
            # Re-diffing same item should yield no changes because reported_hash was committed
            self.assertEqual(store.upsert_and_diff_events("personal", [item], t0_iso), [])

            # Legacy commit_delivery path
            meta2 = {"title": "Second alert"}
            item2 = InboxItem(
                source="gmail",
                item_id="m-2",
                kind="email",
                snapshot_hash=compute_snapshot_hash(meta2),
                metadata=meta2,
            )
            changed2 = store.upsert_and_diff_events("personal", [item2], t0_iso)
            timer2 = store.add_timer(
                "personal",
                "followup",
                due_at=t0_iso,
                title="Second",
                created_at=t0_iso,
            )
            store.commit_delivery(
                "personal",
                items=changed2,
                timer_ids=[timer2.id],
                digest_hash="digest-legacy-2",
                summary="Legacy wake",
                now_iso=t0_iso,
                daily_brief_date="2026-12-20",
            )
            self.assertTrue(store.has_outbox_digest("personal", "digest-legacy-2"))
            self.assertEqual(store.upsert_and_diff_events("personal", [item2], t0_iso), [])
            meta_row2 = store.get_route_meta("personal")
            assert meta_row2 is not None
            self.assertEqual(meta_row2["last_daily_brief_date"], "2026-12-20")


class TestOutboxStore(unittest.TestCase):
    def test_outbox_idempotency_and_route_status(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-14T10:00:00+00:00"
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="sess-p"),
                now,
            )
            store.upsert_route(
                RouteConfig(route_id="work", session_key="sess-w"),
                now,
            )

            self.assertTrue(store.insert_outbox("personal", "abc123", "summary 1", now))
            self.assertFalse(store.insert_outbox("personal", "abc123", "summary 1", now))
            self.assertTrue(store.has_outbox_digest("personal", "abc123"))
            self.assertFalse(store.has_outbox_digest("work", "abc123"))
            self.assertTrue(store.insert_outbox("work", "abc123", "summary work", now))

            store.add_timer(
                route_id="personal",
                kind="followup",
                due_at="2026-12-14T11:00:00+00:00",
                title="Follow up",
                created_at=now,
            )
            store.record_run(
                "personal",
                trigger="poll",
                started_at=now,
                finished_at=now,
                changed_events=1,
                due_timers=0,
                decision="DELIVERED",
                source_errors=[SourceError(source="gmail", error="CONNECTION_REQUIRED")],
            )

            status = store.route_status("personal")
            self.assertEqual(status["route"]["route_id"], "personal")
            self.assertEqual(len(status["active_timers"]), 1)
            self.assertEqual(len(status["recent_runs"]), 1)
            self.assertEqual(
                status["source_errors"],
                [{"source": "gmail", "error": "CONNECTION_REQUIRED"}],
            )

    def test_get_outbox_by_id_found_and_missing(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-17T08:00:00+00:00"
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="discord:1"),
                now,
            )
            self.assertIsNone(store.get_outbox_by_id(999))

            enqueued = store.enqueue_outbox(
                "personal",
                digest_hash="digest-by-id",
                summary="trigger=poll changed_events=1",
                payload_data={"trigger": "poll", "started_iso": now, "changed_items": []},
                now_iso=now,
                expires_at="2026-12-17T14:00:00+00:00",
                items=[],
                timer_ids=[],
            )
            self.assertIsNotNone(enqueued)
            assert enqueued is not None

            fetched = store.get_outbox_by_id(enqueued.id)
            self.assertIsNotNone(fetched)
            assert fetched is not None
            self.assertEqual(fetched.id, enqueued.id)
            self.assertEqual(fetched.route_id, "personal")
            self.assertEqual(fetched.digest_hash, "digest-by-id")
            self.assertEqual(fetched.status, "pending")
            self.assertEqual(fetched.payload_data["trigger"], "poll")
            self.assertIsNone(store.get_outbox_by_id(enqueued.id + 1))

    def test_mark_outbox_sent_and_commit_delivery_commit_identical_artifacts(self) -> None:
        now = "2026-12-17T08:00:00+00:00"
        commit_ts = "2026-12-17T08:05:00+00:00"
        item = InboxItem(
            source="gmail",
            item_id="msg-parity",
            kind="email",
            snapshot_hash="hash-parity",
            metadata={"subject": "Parity"},
        )

        with WaltzStore(":memory:") as store_a, WaltzStore(":memory:") as store_b:
            changed_by_store: list[tuple[list[InboxItem], str]] = []
            for store in (store_a, store_b):
                store.upsert_route(
                    RouteConfig(route_id="personal", session_key="discord:1"),
                    now,
                )
                changed = store.upsert_and_diff_events("personal", [item], now)
                timer = store.add_timer(
                    "personal",
                    "followup",
                    due_at=now,
                    title="Follow up",
                    created_at=now,
                )
                changed_by_store.append((changed, timer.id))

            changed_a, timer_a = changed_by_store[0]
            changed_b, timer_b = changed_by_store[1]

            enqueued = store_a.enqueue_outbox(
                "personal",
                digest_hash="digest-parity",
                summary="trigger=daily_brief",
                payload_data={"trigger": "daily_brief"},
                now_iso=now,
                expires_at="2026-12-17T14:00:00+00:00",
                items=changed_a,
                timer_ids=[timer_a],
            )
            assert enqueued is not None
            store_a.mark_outbox_sent(
                "personal",
                enqueued.id,
                items=changed_a,
                timer_ids=[timer_a],
                now_iso=commit_ts,
                daily_brief_date="2026-12-17",
            )

            store_b.commit_delivery(
                "personal",
                items=changed_b,
                timer_ids=[timer_b],
                digest_hash="digest-parity",
                summary="trigger=daily_brief",
                now_iso=commit_ts,
                daily_brief_date="2026-12-17",
            )

            meta_a = store_a.get_route_meta("personal")
            meta_b = store_b.get_route_meta("personal")
            assert meta_a is not None and meta_b is not None
            self.assertEqual(meta_a["last_daily_brief_date"], "2026-12-17")
            self.assertEqual(meta_a["last_daily_brief_date"], meta_b["last_daily_brief_date"])
            self.assertEqual(
                store_a.get_delivery_health("personal"),
                store_b.get_delivery_health("personal"),
            )
            self.assertEqual(
                [t.status for t in store_a.list_timers("personal")],
                [t.status for t in store_b.list_timers("personal")],
            )
            self.assertEqual(store_a.upsert_and_diff_events("personal", [item], commit_ts), [])
            self.assertEqual(store_b.upsert_and_diff_events("personal", [item], commit_ts), [])


if __name__ == "__main__":
    unittest.main()
