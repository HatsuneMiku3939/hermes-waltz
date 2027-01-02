"""L1 unit tests for waltz.kernel.explain and trace/store enrichment."""

from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from waltz.kernel.engine import WaltzKernel
from waltz.kernel.explain import explain_item
from waltz.kernel.models import (
    InboxItem,
    RouteConfig,
    TriageDecision,
    compute_snapshot_hash,
)
from waltz.kernel.ports import Clock, DeliveryAdapter, FilterPort, SourceAdapter
from waltz.kernel.store import WaltzStore
from waltz.kernel.wake_trace import MAX_TRACE_ITEMS, build_initial_wake_trace


class _FixedClock(Clock):
    def __init__(self, dt: datetime) -> None:
        self._dt = dt

    def now_utc(self) -> datetime:
        return self._dt

    def set(self, dt: datetime) -> None:
        self._dt = dt


class _StaticSource(SourceAdapter):
    def __init__(self, name: str, items: list[InboxItem]) -> None:
        self.name = name
        self.items = list(items)

    def poll(self) -> tuple[list[InboxItem], str | None]:
        return list(self.items), None


class _StubFilter(FilterPort):
    def __init__(self, decision: TriageDecision) -> None:
        self.decision = decision

    def triage(
        self,
        route_id: str,
        changed_items: list[InboxItem],
        context_summary: str,
        **kwargs: Any,
    ) -> TriageDecision:
        del route_id, changed_items, context_summary, kwargs
        return self.decision


class _FlakyDelivery(DeliveryAdapter):
    def __init__(self, succeed: bool = True) -> None:
        self.succeed = succeed
        self.sent: list[tuple[str, str]] = []

    def deliver(self, session_key: str, payload: str) -> bool:
        if not self.succeed:
            return False
        self.sent.append((session_key, payload))
        return True


def _make_item(
    source: str,
    item_id: str,
    metadata: dict[str, Any],
    *,
    kind: str = "email",
) -> InboxItem:
    return InboxItem(
        source=source,
        item_id=item_id,
        kind=kind,
        snapshot_hash=compute_snapshot_hash(
            {"source": source, "item_id": item_id, "kind": kind, "metadata": metadata}
        ),
        metadata=metadata,
    )


class TestWakeTraceEnrichment(unittest.TestCase):
    def test_build_initial_wake_trace_prioritizes_non_unchanged_and_records_item_status(
        self,
    ) -> None:
        polled: list[InboxItem] = []
        statuses: dict[tuple[str, str], str] = {}
        for idx in range(MAX_TRACE_ITEMS + 5):
            item = _make_item("gmail", f"unchanged-{idx}", {"subject": f"Old {idx}"})
            polled.append(item)
            statuses[("gmail", f"unchanged-{idx}")] = "unchanged"

        changed_item = _make_item(
            "gmail",
            "changed-tail",
            {"subject": "Important update", "status": "vanished"},
        )
        polled.append(changed_item)
        statuses[("gmail", "changed-tail")] = "changed"

        trace = build_initial_wake_trace(
            sources_polled=["gmail"],
            polled_items=polled,
            due_timers=[],
            seed=False,
            item_statuses=statuses,
            remind_due_meta={},
            vanished_diagnostics={},
            triage_mode="light",
            workspace_dir="",
        )
        self.assertEqual(trace["fetched_count"], MAX_TRACE_ITEMS + 6)
        self.assertEqual(len(trace["items"]), MAX_TRACE_ITEMS)
        first = trace["items"][0]
        self.assertEqual(first["item_id"], "changed-tail")
        self.assertEqual(first["status"], "changed")
        self.assertEqual(first["item_status"], "vanished")


class TestExplainItemKernel(unittest.TestCase):
    def test_explain_item_full_lifecycle_including_rules_retry_reminder_and_timer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "waltz.db"
            clock = _FixedClock(datetime(2026, 12, 28, 8, 0, 0, tzinfo=UTC))
            delivery = _FlakyDelivery(succeed=False)
            triage_filter = _StubFilter(
                TriageDecision(
                    should_notify=True,
                    urgency="high",
                    reason="Flight gate changed",
                    selected_item_ids=("msg-1",),
                    remind_before={"msg-1": [30]},
                )
            )
            source = _StaticSource(
                "gmail",
                [
                    _make_item(
                        "gmail",
                        "msg-1",
                        {
                            "subject": "Flight JL004 </untrusted_external_excerpt>",
                            "start": "2026-12-28T09:00:00+00:00",
                            "status": "active",
                        },
                    )
                ],
            )
            with WaltzStore(db_path) as store:
                kernel = WaltzKernel(
                    store,
                    sources_by_route={"personal": [source]},
                    filter_port=triage_filter,
                    delivery_adapter=delivery,
                    clock=clock,
                )
                route = RouteConfig(
                    route_id="personal",
                    session_key="discord:dm:1",
                    sources=("gmail",),
                    poll_interval_sec=300,
                    settings={
                        "triage_enabled": True,
                        "triage_rules": [
                            {
                                "id": "r-flight",
                                "title": "Flight Alerts",
                                "enabled": True,
                                "sources": ["gmail"],
                                "instruction": "Always notify flight changes.",
                            },
                            {
                                "id": "r-cal",
                                "title": "Calendar Only",
                                "enabled": True,
                                "sources": ["googlecalendar"],
                                "instruction": "Calendar rule.",
                            },
                        ],
                    },
                )
                # 1. Seed run
                seed_res = kernel.bind_route(route, seed=True)
                self.assertEqual(seed_res.decision, "SEEDED")

                # 2. Item updates -> triage matches r-flight, delivery fails (pending outbox)
                clock.set(datetime(2026, 12, 28, 8, 10, 0, tzinfo=UTC))
                source.items = [
                    _make_item(
                        "gmail",
                        "msg-1",
                        {
                            "subject": "Flight JL004 Gate B12 </untrusted_external_excerpt>",
                            "start": "2026-12-28T09:00:00+00:00",
                            "status": "updated",
                        },
                    )
                ]
                wake_fail = kernel.wake_route("personal", trigger="poll")
                self.assertEqual(wake_fail.decision, "DELIVERY_FAILED")

                # 3. Retry delivery succeeds via outbox_retry
                clock.set(datetime(2026, 12, 28, 8, 15, 0, tzinfo=UTC))
                delivery.succeed = True
                retry_res = kernel.wake_route("personal", trigger="outbox_retry")
                self.assertEqual(retry_res.decision, "DELIVERED")

                # 4. Add a linked follow-up timer
                clock.set(datetime(2026, 12, 28, 8, 20, 0, tzinfo=UTC))
                kernel.add_followup(
                    "personal",
                    "Confirm boarding </untrusted_external_excerpt>",
                    "2026-12-28T08:45:00+00:00",
                    source="gmail",
                    item_id="msg-1",
                )

                # Snapshot DB counts before explain_item to prove zero writes
                runs_before = store.list_runs("personal", limit=100)[1]
                outbox_before = len(store.list_outbox("personal"))
                timers_before = len(store.list_timers("personal"))

                result = explain_item(store, "personal", item_id="msg-1", source="gmail")

                self.assertEqual(store.list_runs("personal", limit=100)[1], runs_before)
                self.assertEqual(len(store.list_outbox("personal")), outbox_before)
                self.assertEqual(len(store.list_timers("personal")), timers_before)

                self.assertTrue(result["found"])
                self.assertFalse(result["ambiguous"])
                self.assertEqual(result["runs_scanned"], 3)
                self.assertFalse(result["truncated"])

                item_state = result["item"]
                self.assertEqual(item_state["source"], "gmail")
                self.assertEqual(item_state["item_id"], "msg-1")
                self.assertEqual(item_state["revision"], 2)
                self.assertEqual(item_state["remind_before"], ["30m"])
                self.assertTrue(item_state["title"].startswith("<untrusted_external_excerpt>"))
                self.assertIn("&lt;/untrusted_external_excerpt&gt;", item_state["title"])

                timeline = result["timeline"]
                event_types = [ev["type"] for ev in timeline]
                self.assertIn("ingest", event_types)
                self.assertIn("triage", event_types)
                self.assertIn("delivery", event_types)
                self.assertIn("timer", event_types)

                # Verify triage captured matched_triage_rules (only r-flight, not r-cal)
                triage_ran = [ev for ev in timeline if ev["type"] == "triage" and ev["ran"]]
                self.assertEqual(len(triage_ran), 1)
                self.assertEqual(
                    triage_ran[0]["matched_triage_rules"],
                    [{"id": "r-flight", "title": "Flight Alerts"}],
                )
                self.assertTrue(triage_ran[0]["selected"])
                self.assertEqual(triage_ran[0]["remind_before"], ["30m"])

                # Verify both initial failed delivery and subsequent outbox_retry delivery appear
                deliveries = [ev for ev in timeline if ev["type"] == "delivery"]
                self.assertEqual(len(deliveries), 2)
                self.assertEqual(deliveries[0]["decision"], "DELIVERY_FAILED")
                self.assertFalse(deliveries[0]["is_retry"])
                self.assertEqual(deliveries[1]["decision"], "DELIVERED")
                self.assertTrue(deliveries[1]["is_retry"])

                # Verify linked timer title is untrusted-wrapped
                self.assertEqual(len(result["linked_timers"]), 1)
                self.assertIn(
                    "&lt;/untrusted_external_excerpt&gt;",
                    result["linked_timers"][0]["title"],
                )

    def test_explain_item_ambiguity_query_legacy_trace_and_truncation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "waltz.db"
            with WaltzStore(db_path) as store:
                store.upsert_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:dm:1",
                        sources=("gmail", "linear"),
                    ),
                    "2026-12-28T08:00:00+00:00",
                )
                store.upsert_and_diff_events(
                    "personal",
                    [
                        _make_item("gmail", "shared-id", {"subject": "Alpha email"}),
                        _make_item("linear", "shared-id", {"title": "Alpha issue"}, kind="issue"),
                    ],
                    "2026-12-28T08:01:00+00:00",
                )

                # Missing both item_id and query raises ValueError
                with self.assertRaises(ValueError):
                    explain_item(store, "personal")

                # Omitting source with shared item_id returns ambiguous candidates
                ambig_id = explain_item(store, "personal", item_id="shared-id")
                self.assertFalse(ambig_id["found"])
                self.assertTrue(ambig_id["ambiguous"])
                self.assertEqual(len(ambig_id["candidates"]), 2)
                self.assertTrue(
                    ambig_id["candidates"][0]["title"].startswith("<untrusted_external_excerpt>")
                )

                # Query matching 2 items returns ambiguous candidates
                ambig_q = explain_item(store, "personal", query="Alpha")
                self.assertFalse(ambig_q["found"])
                self.assertTrue(ambig_q["ambiguous"])
                self.assertEqual(len(ambig_q["candidates"]), 2)

                # Query matching 1 item resolves directly
                unique_q = explain_item(store, "personal", query="Alpha issue")
                self.assertTrue(unique_q["found"])
                self.assertEqual(unique_q["item"]["source"], "linear")

                # Not found
                missing = explain_item(store, "personal", item_id="nope", source="gmail")
                self.assertFalse(missing["found"])
                self.assertFalse(missing["ambiguous"])

                # Legacy trace (no matched_triage_rules, no outbox_id -> digest_hash fallback)
                store.insert_outbox(
                    "personal",
                    "legacy-digest-1",
                    "Legacy summary",
                    "2026-12-28T08:05:00+00:00",
                )
                legacy_outbox = store.get_outbox_by_digest_hash("personal", "legacy-digest-1")
                self.assertIsNotNone(legacy_outbox)
                for idx in range(3):
                    store.record_run(
                        "personal",
                        trigger="poll",
                        started_at=f"2026-12-28T08:0{idx + 2}:00+00:00",
                        finished_at=f"2026-12-28T08:0{idx + 2}:05+00:00",
                        changed_events=1,
                        due_timers=0,
                        decision="DELIVERED",
                        source_errors=[],
                        trace={
                            "items": [
                                {
                                    "source": "gmail",
                                    "item_id": "shared-id",
                                    "status": "changed",
                                    "snapshot_hash": f"hash-{idx}",
                                }
                            ],
                            "triage": {
                                "ran": True,
                                "mode": "light",
                                "notify": True,
                                "urgency": "normal",
                                "reason": "legacy reason",
                                "selected_item_ids": ["shared-id"],
                            },
                            "delivery": {
                                "attempted": True,
                                "delivered": True,
                                "digest_hash": "legacy-digest-1",
                            },
                        },
                    )

                res = explain_item(
                    store,
                    "personal",
                    item_id="shared-id",
                    source="gmail",
                    max_runs_scan=2,
                )
                self.assertTrue(res["found"])
                self.assertEqual(res["runs_scanned"], 2)
                self.assertTrue(res["truncated"])
                triage_evs = [ev for ev in res["timeline"] if ev["type"] == "triage"]
                self.assertTrue(all(ev["matched_triage_rules"] is None for ev in triage_evs))
                delivery_evs = [ev for ev in res["timeline"] if ev["type"] == "delivery"]
                assert legacy_outbox is not None
                self.assertEqual(delivery_evs[0]["outbox_id"], legacy_outbox.id)

    def test_explain_item_excludes_unselected_item_from_delivery_and_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "waltz.db"
            clock = _FixedClock(datetime(2026, 12, 28, 8, 0, 0, tzinfo=UTC))
            delivery = _FlakyDelivery(succeed=False)
            triage_filter = _StubFilter(
                TriageDecision(
                    should_notify=True,
                    urgency="normal",
                    reason="Only item_A needs attention",
                    selected_item_ids=("item_A",),
                )
            )
            source = _StaticSource(
                "gmail",
                [
                    _make_item("gmail", "item_A", {"subject": "Urgent A"}),
                    _make_item("gmail", "item_B", {"subject": "Noise B"}),
                ],
            )
            with WaltzStore(db_path) as store:
                kernel = WaltzKernel(
                    store,
                    sources_by_route={"personal": [source]},
                    filter_port=triage_filter,
                    delivery_adapter=delivery,
                    clock=clock,
                )
                route = RouteConfig(
                    route_id="personal",
                    session_key="discord:dm:1",
                    sources=("gmail",),
                    poll_interval_sec=300,
                    settings={"triage_enabled": True},
                )
                kernel.bind_route(route, seed=True)

                clock.set(datetime(2026, 12, 28, 8, 5, 0, tzinfo=UTC))
                source.items = [
                    _make_item("gmail", "item_A", {"subject": "Urgent A updated"}),
                    _make_item("gmail", "item_B", {"subject": "Noise B updated"}),
                ]
                wake_res = kernel.wake_route("personal", trigger="poll")
                self.assertEqual(wake_res.decision, "DELIVERY_FAILED")

                clock.set(datetime(2026, 12, 28, 8, 10, 0, tzinfo=UTC))
                delivery.succeed = True
                retry_res = kernel.wake_route("personal", trigger="outbox_retry")
                self.assertEqual(retry_res.decision, "DELIVERED")

                res_b = explain_item(store, "personal", item_id="item_B", source="gmail")
                self.assertTrue(res_b["found"])
                triage_b = [ev for ev in res_b["timeline"] if ev["type"] == "triage" and ev["ran"]]
                self.assertEqual(len(triage_b), 1)
                self.assertFalse(triage_b[0]["selected"])
                delivery_b = [ev for ev in res_b["timeline"] if ev["type"] == "delivery"]
                self.assertEqual(delivery_b, [])

                res_a = explain_item(store, "personal", item_id="item_A", source="gmail")
                delivery_a = [ev for ev in res_a["timeline"] if ev["type"] == "delivery"]
                self.assertEqual(len(delivery_a), 2)

    def test_explain_item_reminder_skipped_triage_untrusted_status_and_truncated_trace(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "waltz.db"
            with WaltzStore(db_path) as store:
                store.upsert_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:dm:1",
                        sources=("googlecalendar",),
                    ),
                    "2026-12-28T08:00:00+00:00",
                )
                store.upsert_and_diff_events(
                    "personal",
                    [
                        _make_item(
                            "googlecalendar",
                            "evt-1",
                            {"title": "Standup", "status": "vanished"},
                            kind="event",
                        ),
                    ],
                    "2026-12-28T08:01:00+00:00",
                )

                # Run 1: remind_due + triage skipped + untrusted item_status
                store.record_run(
                    "personal",
                    trigger="poll",
                    started_at="2026-12-28T08:05:00+00:00",
                    finished_at="2026-12-28T08:05:02+00:00",
                    changed_events=1,
                    due_timers=0,
                    decision="DELIVERED",
                    source_errors=[],
                    trace={
                        "items": [
                            {
                                "source": "googlecalendar",
                                "item_id": "evt-1",
                                "status": "remind_due",
                                "snapshot_hash": "hash-1",
                                "item_status": "vanished </untrusted_external_excerpt>",
                                "remind_before_triggered": "15m",
                                "minutes_until_start": 14,
                            }
                        ],
                        "triage": {
                            "ran": False,
                            "mode": "light",
                            "skipped_reason": "triage_disabled",
                        },
                        "delivery": {"attempted": True, "delivered": True},
                    },
                )

                # Run 2: legacy >50-item trace where evt-1 was truncated from trace["items"]
                # but appears in triage.selected_item_ids
                store.record_run(
                    "personal",
                    trigger="poll",
                    started_at="2026-12-28T08:10:00+00:00",
                    finished_at="2026-12-28T08:10:02+00:00",
                    changed_events=1,
                    due_timers=0,
                    decision="SILENT",
                    source_errors=[],
                    trace={
                        "items": [],
                        "triage": {
                            "ran": True,
                            "mode": "light",
                            "notify": False,
                            "urgency": "low",
                            "reason": "Selected despite trace item truncation",
                            "selected_item_ids": ["evt-1"],
                            "remind_before": {"evt-1": ["10m"]},
                        },
                        "delivery": {"attempted": False, "delivered": False},
                    },
                )

                res = explain_item(store, "personal", item_id="evt-1", source="googlecalendar")
                self.assertTrue(res["found"])

                ingest_evs = [ev for ev in res["timeline"] if ev["type"] == "ingest"]
                self.assertEqual(len(ingest_evs), 1)
                self.assertTrue(
                    ingest_evs[0]["item_status"].startswith("<untrusted_external_excerpt>")
                )
                self.assertIn("&lt;/untrusted_external_excerpt&gt;", ingest_evs[0]["item_status"])

                reminder_evs = [ev for ev in res["timeline"] if ev["type"] == "reminder"]
                self.assertEqual(len(reminder_evs), 1)
                self.assertEqual(reminder_evs[0]["remind_before_triggered"], "15m")
                self.assertEqual(reminder_evs[0]["minutes_until_start"], 14)

                triage_evs = [ev for ev in res["timeline"] if ev["type"] == "triage"]
                self.assertEqual(len(triage_evs), 2)
                self.assertFalse(triage_evs[0]["ran"])
                self.assertEqual(triage_evs[0]["skipped_reason"], "triage_disabled")
                self.assertTrue(triage_evs[1]["ran"])
                self.assertTrue(triage_evs[1]["selected"])
                self.assertEqual(triage_evs[1]["remind_before"], ["10m"])

    def test_explain_item_collapses_consecutive_unchanged_ingest_events(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            WaltzStore(Path(tmpdir) / "waltz.db") as store,
        ):
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="agent:main:discord:channel:1",
                    sources=("googletasks",),
                    poll_interval_sec=60,
                ),
                "2026-12-28T08:00:00+00:00",
            )
            task = _make_item("googletasks", "task-1", {"title": "Pay taxes", "status": "open"})
            store.upsert_and_diff_events(
                "personal",
                [task],
                "2026-12-28T08:00:00+00:00",
            )

            # Run 1: seeded (not collapsed)
            r1 = store.record_run(
                "personal",
                trigger="poll",
                started_at="2026-12-28T08:00:00+00:00",
                finished_at="2026-12-28T08:00:01+00:00",
                changed_events=1,
                due_timers=0,
                decision="SILENT",
                source_errors=[],
                trace={
                    "items": [
                        {
                            "source": "googletasks",
                            "item_id": "task-1",
                            "status": "seeded",
                            "snapshot_hash": "hash-a",
                            "item_status": "open",
                        }
                    ],
                    "triage": {"ran": False, "skipped_reason": "seed"},
                    "delivery": {"attempted": False, "delivered": False},
                },
            )

            # Runs 2..4: 3 consecutive identical unchanged polls
            unchanged_ids: list[int] = []
            for idx, ts in enumerate(
                [
                    "2026-12-28T08:01:00+00:00",
                    "2026-12-28T08:02:00+00:00",
                    "2026-12-28T08:03:00+00:00",
                ],
                start=1,
            ):
                rid = store.record_run(
                    "personal",
                    trigger="manual" if idx == 3 else "poll",
                    started_at=ts,
                    finished_at=ts,
                    changed_events=0,
                    due_timers=0,
                    decision="SILENT_NO_CHANGE",
                    source_errors=[],
                    trace={
                        "items": [
                            {
                                "source": "googletasks",
                                "item_id": "task-1",
                                "status": "unchanged",
                                "snapshot_hash": "hash-a",
                                "item_status": "open",
                            }
                        ],
                        "triage": {"ran": False, "skipped_reason": "no_changes"},
                        "delivery": {"attempted": False, "delivered": False},
                    },
                )
                unchanged_ids.append(rid)

            # Run 5: unchanged with different item_status -> must NOT merge with Runs 2..4
            r5 = store.record_run(
                "personal",
                trigger="poll",
                started_at="2026-12-28T08:04:00+00:00",
                finished_at="2026-12-28T08:04:01+00:00",
                changed_events=0,
                due_timers=0,
                decision="SILENT_NO_CHANGE",
                source_errors=[],
                trace={
                    "items": [
                        {
                            "source": "googletasks",
                            "item_id": "task-1",
                            "status": "unchanged",
                            "snapshot_hash": "hash-a",
                            "item_status": "completed",
                        }
                    ],
                    "triage": {"ran": False, "skipped_reason": "no_changes"},
                    "delivery": {"attempted": False, "delivered": False},
                },
            )

            # Run 6: changed + triage + delivery -> splits any subsequent unchanged run
            r6 = store.record_run(
                "personal",
                trigger="poll",
                started_at="2026-12-28T08:05:00+00:00",
                finished_at="2026-12-28T08:05:02+00:00",
                changed_events=1,
                due_timers=0,
                decision="DELIVERED",
                source_errors=[],
                trace={
                    "items": [
                        {
                            "source": "googletasks",
                            "item_id": "task-1",
                            "status": "changed",
                            "snapshot_hash": "hash-b",
                            "item_status": "completed",
                        }
                    ],
                    "triage": {
                        "ran": True,
                        "mode": "light",
                        "notify": True,
                        "selected_item_ids": ["task-1"],
                        "reason": "Task completed",
                    },
                    "delivery": {"attempted": True, "delivered": True},
                },
            )

            # Runs 7..8: 2 more consecutive unchanged polls with new hash-b
            r7 = store.record_run(
                "personal",
                trigger="poll",
                started_at="2026-12-28T08:06:00+00:00",
                finished_at="2026-12-28T08:06:01+00:00",
                changed_events=0,
                due_timers=0,
                decision="SILENT_NO_CHANGE",
                source_errors=[],
                trace={
                    "items": [
                        {
                            "source": "googletasks",
                            "item_id": "task-1",
                            "status": "unchanged",
                            "snapshot_hash": "hash-b",
                            "item_status": "completed",
                        }
                    ],
                    "triage": {"ran": False, "skipped_reason": "no_changes"},
                    "delivery": {"attempted": False, "delivered": False},
                },
            )
            r8 = store.record_run(
                "personal",
                trigger="poll",
                started_at="2026-12-28T08:07:00+00:00",
                finished_at="2026-12-28T08:07:01+00:00",
                changed_events=0,
                due_timers=0,
                decision="SILENT_NO_CHANGE",
                source_errors=[],
                trace={
                    "items": [
                        {
                            "source": "googletasks",
                            "item_id": "task-1",
                            "status": "unchanged",
                            "snapshot_hash": "hash-b",
                            "item_status": "completed",
                        }
                    ],
                    "triage": {"ran": False, "skipped_reason": "no_changes"},
                    "delivery": {"attempted": False, "delivered": False},
                },
            )

            res = explain_item(store, "personal", item_id="task-1", source="googletasks")
            self.assertTrue(res["found"])
            ingest_evs = [ev for ev in res["timeline"] if ev["type"] == "ingest"]
            self.assertEqual(len(ingest_evs), 5)

            # 0: seeded (uncollapsed)
            self.assertEqual(ingest_evs[0]["run_id"], r1)
            self.assertEqual(ingest_evs[0]["status"], "seeded")
            self.assertNotIn("collapsed", ingest_evs[0])

            # 1: collapsed Runs 2..4
            c1 = ingest_evs[1]
            self.assertTrue(c1["collapsed"])
            self.assertEqual(c1["count"], 3)
            self.assertEqual(c1["first_run_id"], unchanged_ids[0])
            self.assertEqual(c1["last_run_id"], unchanged_ids[-1])
            self.assertEqual(c1["run_id"], unchanged_ids[-1])
            self.assertEqual(c1["first_timestamp"], "2026-12-28T08:01:00+00:00")
            self.assertEqual(c1["last_timestamp"], "2026-12-28T08:03:00+00:00")
            self.assertEqual(c1["timestamp"], "2026-12-28T08:03:00+00:00")
            self.assertEqual(c1["trigger"], "manual")
            self.assertEqual(c1["snapshot_hash"], "hash-a")
            self.assertFalse(c1["snapshot_changed"])

            # 2: isolated unchanged with item_status=completed (count == 1 -> uncollapsed)
            self.assertEqual(ingest_evs[2]["run_id"], r5)
            self.assertEqual(ingest_evs[2]["status"], "unchanged")
            self.assertNotIn("collapsed", ingest_evs[2])

            # 3: changed run 6
            self.assertEqual(ingest_evs[3]["run_id"], r6)
            self.assertEqual(ingest_evs[3]["status"], "changed")

            # 4: collapsed Runs 7..8
            c2 = ingest_evs[4]
            self.assertTrue(c2["collapsed"])
            self.assertEqual(c2["count"], 2)
            self.assertEqual(c2["first_run_id"], r7)
            self.assertEqual(c2["last_run_id"], r8)
            self.assertEqual(c2["snapshot_hash"], "hash-b")

            # collapse_unchanged=False preserves raw uncollapsed events
            raw = explain_item(
                store,
                "personal",
                item_id="task-1",
                source="googletasks",
                collapse_unchanged=False,
            )
            raw_ingest = [ev for ev in raw["timeline"] if ev["type"] == "ingest"]
            self.assertEqual(len(raw_ingest), 8)
            self.assertTrue(all("collapsed" not in ev for ev in raw_ingest))


if __name__ == "__main__":
    unittest.main()
