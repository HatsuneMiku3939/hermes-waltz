"""Offline unit tests for waltz.kernel.store and waltz.kernel.models."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from waltz.kernel.models import (
    InboxItem,
    RouteConfig,
    TriageDecision,
    compute_snapshot_hash,
)
from waltz.kernel.store import WaltzStore


class TestRoutesStore(unittest.TestCase):
    def test_route_upsert_preserves_seed_and_daily_brief_date(self) -> None:
        with WaltzStore(":memory:") as store:
            t0 = "2026-12-14T09:00:00+00:00"
            t1 = "2026-12-14T10:00:00+00:00"
            cfg = RouteConfig(
                route_id="personal",
                session_key="discord:channel:1",
                sources=("gmail", "googlecalendar"),
                poll_interval_sec=300,
                daily_brief_time="08:00",
                timezone="Asia/Tokyo",
            )
            store.upsert_route(cfg, t0)
            store.mark_seeded("personal", t0)
            store.update_last_daily_brief_date("personal", "2026-12-14", t0)

            updated_cfg = RouteConfig(
                route_id="personal",
                session_key="discord:channel:2",
                sources=("gmail",),
                poll_interval_sec=600,
                daily_brief_time="09:00",
                timezone="UTC",
            )
            store.upsert_route(updated_cfg, t1)

            loaded = store.get_route("personal")
            self.assertEqual(loaded, updated_cfg)
            meta = store.get_route_meta("personal")
            self.assertIsNotNone(meta)
            assert meta is not None
            self.assertEqual(meta["seeded_at"], t0)
            self.assertEqual(meta["last_daily_brief_date"], "2026-12-14")

    def test_delete_route_cleans_all_tables_and_handles_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "waltz.db"
            now = "2026-12-14T10:00:00+00:00"
            with WaltzStore(db_path) as store:
                for route_id in ("personal", "work"):
                    store.upsert_route(
                        RouteConfig(route_id=route_id, session_key=f"sess-{route_id}"),
                        now,
                    )
                    store.upsert_and_diff_events(
                        route_id,
                        [
                            InboxItem(
                                source="gmail",
                                item_id=f"msg-{route_id}",
                                kind="email",
                                snapshot_hash=compute_snapshot_hash({"id": route_id}),
                                metadata={"subject": route_id},
                            )
                        ],
                        now,
                    )
                    store.add_timer(
                        route_id=route_id,
                        kind="followup",
                        due_at="2026-12-14T11:00:00+00:00",
                        title=f"Timer {route_id}",
                        created_at=now,
                    )
                    store.insert_outbox(route_id, f"hash-{route_id}", "summary", now)
                    store.record_run(
                        route_id,
                        trigger="poll",
                        started_at=now,
                        finished_at=now,
                        changed_events=1,
                        due_timers=0,
                        decision="DELIVERED",
                        source_errors=[],
                    )
                    store.save_triage_result(
                        f"{route_id}:tok123",
                        route_id,
                        "full",
                        TriageDecision(
                            should_notify=True,
                            urgency="high",
                            reason="important",
                            selected_item_ids=(f"msg-{route_id}",),
                        ),
                        now,
                    )
                    store.record_source_poll_result(
                        route_id,
                        "gmail",
                        ok=True,
                        now_iso=now,
                        mark_seeded=True,
                    )

                self.assertTrue(store.delete_route("personal"))
                self.assertFalse(store.delete_route("personal"))
                self.assertFalse(store.delete_route("unknown"))
                self.assertIsNone(store.get_route("personal"))
                self.assertIsNotNone(store.get_route("work"))

            conn = sqlite3.connect(str(db_path))
            try:
                for table in (
                    "routes",
                    "inbox_events",
                    "timers",
                    "outbox",
                    "runs",
                    "triage_results",
                    "source_state",
                ):
                    personal_cnt = conn.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE route_id = ?",
                        ("personal",),
                    ).fetchone()[0]
                    work_cnt = conn.execute(
                        f"SELECT COUNT(*) FROM {table} WHERE route_id = ?",
                        ("work",),
                    ).fetchone()[0]
                    self.assertEqual(personal_cnt, 0, f"Expected 0 personal rows in {table}")
                    self.assertEqual(work_cnt, 1, f"Expected 1 work row in {table}")
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
