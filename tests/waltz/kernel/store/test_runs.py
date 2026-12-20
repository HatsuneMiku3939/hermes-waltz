"""Offline unit tests for waltz.kernel.store and waltz.kernel.models."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

from waltz.kernel.models import (
    InboxItem,
    RouteConfig,
    SourceError,
    TriageDecision,
    compute_snapshot_hash,
)
from waltz.kernel.store import WaltzStore, format_utc_timestamp


class TestRunsStore(unittest.TestCase):
    def test_list_runs_pagination_and_route_status_total_runs(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-14T10:00:00+00:00"
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="sess-p"),
                now,
            )
            store.upsert_route(
                RouteConfig(route_id="other", session_key="sess-o"),
                now,
            )
            # Record 5 runs for "personal" and 1 for "other".
            personal_ids: list[int] = []
            for idx in range(5):
                run_id = store.record_run(
                    "personal",
                    trigger="poll",
                    started_at=f"2026-12-14T10:0{idx}:00+00:00",
                    finished_at=f"2026-12-14T10:0{idx}:01+00:00",
                    changed_events=idx,
                    due_timers=0,
                    decision="SILENT" if idx % 2 == 0 else "DELIVERED",
                    source_errors=[],
                    trace={"fetched_count": idx} if idx == 4 else None,
                )
                personal_ids.append(run_id)

            store.record_run(
                "other",
                trigger="poll",
                started_at=now,
                finished_at=now,
                changed_events=0,
                due_timers=0,
                decision="SILENT",
                source_errors=[],
            )

            # Page 1: newest 2 runs
            page1, total1 = store.list_runs("personal", limit=2, offset=0)
            self.assertEqual(total1, 5)
            self.assertEqual([r["id"] for r in page1], [personal_ids[4], personal_ids[3]])
            self.assertTrue(page1[0]["has_trace"])
            self.assertEqual(page1[0]["fetched_items"], 4)
            self.assertFalse(page1[1]["has_trace"])
            self.assertIsNone(page1[1]["fetched_items"])

            # Page 2: next 2 runs
            page2, total2 = store.list_runs("personal", limit=2, offset=2)
            self.assertEqual(total2, 5)
            self.assertEqual([r["id"] for r in page2], [personal_ids[2], personal_ids[1]])

            # Page 3: final 1 run
            page3, total3 = store.list_runs("personal", limit=2, offset=4)
            self.assertEqual(total3, 5)
            self.assertEqual([r["id"] for r in page3], [personal_ids[0]])

            # Past end: empty slice, total still 5
            page4, total4 = store.list_runs("personal", limit=2, offset=10)
            self.assertEqual(total4, 5)
            self.assertEqual(page4, [])

            # route_status includes total_runs even when recent_runs_limit truncates recent_runs
            status = store.route_status("personal", recent_runs_limit=2)
            self.assertEqual(status["total_runs"], 5)
            self.assertEqual(len(status["recent_runs"]), 2)
            self.assertEqual(
                [r["id"] for r in status["recent_runs"]],
                [personal_ids[4], personal_ids[3]],
            )

    def test_triage_results_save_replace_and_get(self) -> None:
        with WaltzStore(":memory:") as store:
            now = "2026-12-14T10:00:00+00:00"
            self.assertIsNone(store.get_triage_result("personal:missing"))

            initial = TriageDecision(
                should_notify=False,
                urgency="low",
                reason="newsletter archived",
                brief_hint="",
                selected_item_ids=(),
            )
            store.save_triage_result("personal:tok1", "personal", "full", initial, now)
            loaded = store.get_triage_result("personal:tok1")
            self.assertEqual(loaded, initial)

            updated = TriageDecision(
                should_notify=True,
                urgency="high",
                reason="urgent flight delay",
                brief_hint="Gate changed to B12",
                selected_item_ids=("msg-1", "msg-2"),
                remind_before={"evt-1": [60, 30]},
            )
            store.save_triage_result("personal:tok1", "personal", "light", updated, now)
            reloaded = store.get_triage_result("personal:tok1")
            self.assertEqual(reloaded, updated)

    def test_prune_history_deletes_aged_logs_and_preserves_active_state(self) -> None:
        with WaltzStore(":memory:") as store:
            now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
            old_ts = "2026-11-01T12:00:00Z"  # 45 days old (Z suffix)
            old_ts_offset = "2026-11-10T12:00:00+00:00"  # 36 days old (+00:00 suffix)
            recent_ts = "2026-12-10T12:00:00+00:00"  # 6 days old

            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:dm:1",
                    sources=("gmail",),
                ),
                old_ts_offset,
            )
            store.record_source_poll_result(
                "personal",
                "gmail",
                ok=True,
                now_iso=old_ts_offset,
                mark_seeded=True,
            )
            store.upsert_and_diff_events(
                "personal",
                [
                    InboxItem(
                        source="gmail",
                        item_id="msg-1",
                        kind="email_message",
                        snapshot_hash=compute_snapshot_hash({"id": "msg-1"}),
                        metadata={"subject": "Keep me"},
                    )
                ],
                old_ts_offset,
            )
            store.add_timer(
                "personal",
                "followup",
                "2026-12-17T12:00:00+00:00",
                "Keep pending timer",
                created_at=old_ts_offset,
                timer_id="timer-pending",
            )
            store.add_timer(
                "personal",
                "followup",
                "2026-12-17T13:00:00+00:00",
                "Keep delivering timer",
                created_at=old_ts_offset,
                timer_id="timer-delivering",
            )
            store.enqueue_outbox(
                "personal",
                digest_hash="digest-pending-old",
                summary="Old pending outbox",
                payload_data={"timer_ids": ["timer-delivering"]},
                now_iso=old_ts_offset,
                expires_at="2026-12-18T12:00:00+00:00",
                items=[],
                timer_ids=["timer-delivering"],
            )

            # Old terminal outbox rows (sent and expired) + recent sent outbox row.
            store.insert_outbox("personal", "digest-sent-old", "Old sent", old_ts)
            expired_rec = store.enqueue_outbox(
                "personal",
                digest_hash="digest-expired-old",
                summary="Old expired",
                payload_data={},
                now_iso=old_ts_offset,
                expires_at="2026-11-11T12:00:00+00:00",
                items=[],
                timer_ids=[],
            )
            assert expired_rec is not None
            store.expire_stale_outbox(
                "personal",
                datetime(2026, 11, 12, 0, 0, tzinfo=UTC),
                "2026-11-12T00:00:00+00:00",
            )
            store.insert_outbox("personal", "digest-sent-recent", "Recent sent", recent_ts)

            # Aged and recent runs.
            store.record_run(
                "personal",
                trigger="poll",
                started_at=old_ts,
                finished_at=old_ts,
                changed_events=0,
                due_timers=0,
                decision="SILENT",
                source_errors=[],
            )
            store.record_run(
                "personal",
                trigger="poll",
                started_at=old_ts_offset,
                finished_at=old_ts_offset,
                changed_events=1,
                due_timers=0,
                decision="DELIVERED",
                source_errors=[],
            )
            store.record_run(
                "personal",
                trigger="poll",
                started_at=recent_ts,
                finished_at=recent_ts,
                changed_events=1,
                due_timers=0,
                decision="DELIVERED",
                source_errors=[],
            )

            # Aged and recent triage results.
            decision = TriageDecision(
                should_notify=False,
                urgency="low",
                reason="routine",
                selected_item_ids=(),
            )
            store.save_triage_result("tok-old", "personal", "full", decision, old_ts)
            store.save_triage_result("tok-recent", "personal", "full", decision, recent_ts)

            # retention_days=0 is a strict no-op.
            noop = store.prune_history(retention_days=0, now_utc=now)
            self.assertEqual(noop, {"runs": 0, "triage_results": 0, "outbox": 0})
            _, total_before = store.list_runs("personal", limit=10)
            self.assertEqual(total_before, 3)

            # Prune with retention_days=30.
            pruned = store.prune_history(retention_days=30, now_utc=now)
            self.assertEqual(pruned, {"runs": 2, "triage_results": 1, "outbox": 2})

            # Recent records remain.
            recent_runs, total_after = store.list_runs("personal", limit=10)
            self.assertEqual(total_after, 1)
            self.assertEqual(recent_runs[0]["started_at"], recent_ts)
            self.assertIsNone(store.get_triage_result("tok-old"))
            self.assertIsNotNone(store.get_triage_result("tok-recent"))
            self.assertIsNone(store.get_outbox_status("personal", "digest-sent-old"))
            self.assertIsNone(store.get_outbox_status("personal", "digest-expired-old"))
            self.assertEqual(store.get_outbox_status("personal", "digest-sent-recent"), "sent")

            # Active state strictly preserved.
            self.assertIsNotNone(store.get_route("personal"))
            self.assertIn("gmail", store.get_source_states("personal"))
            self.assertEqual(store.route_status("personal")["tracked_events_count"], 1)
            self.assertEqual(
                {t.id for t in store.list_timers("personal")},
                {"timer-pending", "timer-delivering"},
            )
            self.assertEqual(
                store.get_outbox_status("personal", "digest-pending-old"),
                "pending",
            )

            # Idempotent second run deletes nothing.
            self.assertEqual(
                store.prune_history(retention_days=30, now_utc=now),
                {"runs": 0, "triage_results": 0, "outbox": 0},
            )

    def test_route_summary_stats_computes_24h_and_7d_windows(self) -> None:
        with WaltzStore(":memory:") as store:
            now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:dm:1",
                    sources=("gmail",),
                ),
                format_utc_timestamp(now),
            )
            # 2 pending outbox rows + 1 sent outbox row.
            store.enqueue_outbox(
                "personal",
                digest_hash="p1",
                summary="Pending 1",
                payload_data={},
                now_iso=format_utc_timestamp(now),
                expires_at=None,
                items=[],
                timer_ids=[],
            )
            store.enqueue_outbox(
                "personal",
                digest_hash="p2",
                summary="Pending 2",
                payload_data={},
                now_iso=format_utc_timestamp(now),
                expires_at=None,
                items=[],
                timer_ids=[],
            )
            store.insert_outbox("personal", "s1", "Sent 1", format_utc_timestamp(now))

            # Within 24h: 1 DELIVERED, 1 SILENT, 1 TRIAGED_SILENT (with source error),
            # 1 DELIVERY_FAILED, 1 TRIAGE_ERROR.
            within_24h = [
                ("2026-12-16T11:00:00+00:00", "DELIVERED", []),
                ("2026-12-16T08:00:00Z", "SILENT", []),
                (
                    "2026-12-16T02:00:00+00:00",
                    "TRIAGED_SILENT",
                    [SourceError(source="gmail", error="timeout")],
                ),
                ("2026-12-15T18:00:00+00:00", "DELIVERY_FAILED", []),
                ("2026-12-15T13:00:00+00:00", "TRIAGE_ERROR", []),
            ]
            # Between 24h and 7d: 1 DELIVERED, 1 SILENT_DUPLICATE_DIGEST,
            # 1 OUTBOX_EXPIRED (with source error).
            within_7d_only = [
                ("2026-12-14T10:00:00+00:00", "DELIVERED", []),
                ("2026-12-12T10:00:00+00:00", "SILENT_DUPLICATE_DIGEST", []),
                (
                    "2026-12-10T10:00:00+00:00",
                    "OUTBOX_EXPIRED",
                    [SourceError(source="googlecalendar", error="503")],
                ),
            ]
            # Older than 7d: should be excluded from both windows.
            older_than_7d = [
                ("2026-12-01T10:00:00+00:00", "DELIVERED", []),
                ("2026-12-01T09:00:00+00:00", "DELIVERY_FAILED", []),
            ]

            for ts, dec, errs in [*within_24h, *within_7d_only, *older_than_7d]:
                store.record_run(
                    "personal",
                    trigger="poll",
                    started_at=ts,
                    finished_at=ts,
                    changed_events=0,
                    due_timers=0,
                    decision=dec,
                    source_errors=errs,
                )

            stats = store.route_summary_stats("personal", now_utc=now)
            self.assertEqual(
                stats["24h"],
                {
                    "total_runs": 5,
                    "delivered": 1,
                    "silent": 2,
                    "errors": 2,
                    "source_error_runs": 1,
                    "pending_outbox": 2,
                },
            )
            self.assertEqual(
                stats["7d"],
                {
                    "total_runs": 8,
                    "delivered": 2,
                    "silent": 3,
                    "errors": 3,
                    "source_error_runs": 2,
                    "pending_outbox": 2,
                },
            )

            status = store.route_status("personal")
            self.assertIn("summary_stats", status)
            self.assertIn("24h", status["summary_stats"])
            self.assertIn("7d", status["summary_stats"])

    def test_prune_table_in_batches_rejects_unknown_target(self) -> None:
        with (
            WaltzStore(":memory:") as store,
            self.assertRaisesRegex(ValueError, "Unsupported prune target"),
        ):
            store._prune_table_in_batches_locked("routes", [1])


if __name__ == "__main__":
    unittest.main()
