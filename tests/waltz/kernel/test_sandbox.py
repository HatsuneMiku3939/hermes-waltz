"""L1 unit tests for waltz.kernel.sandbox and read-only inbox search."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tests.waltz.kernel._fakes import KernelTestCase
from waltz.kernel.models import InboxItem, RouteConfig, TriageDecision, compute_snapshot_hash
from waltz.kernel.payload import PayloadSynthesisInput, build_outbox_payload_data
from waltz.kernel.sandbox import (
    MAX_PREVIEW_ITEMS,
    build_synthetic_item,
    preview_triage,
    resolve_run_replay_items,
    wrap_untrusted_text,
)
from waltz.kernel.store import WaltzStore

_ALL_TABLES: tuple[str, ...] = (
    "routes",
    "inbox_events",
    "outbox",
    "triage_results",
    "runs",
    "timers",
)


def _item(
    source: str,
    item_id: str,
    title: str,
    *,
    ts: str = "2026-12-28T01:00:00Z",
    snippet: str = "",
    **extra: Any,
) -> InboxItem:
    meta: dict[str, Any] = {"title": title, "timestamp": ts, **extra}
    if snippet:
        meta["snippet"] = snippet
    return InboxItem(
        source=source,
        item_id=item_id,
        kind="item",
        snapshot_hash=compute_snapshot_hash({"source": source, "item_id": item_id, "meta": meta}),
        metadata=meta,
    )


def _table_counts(store: WaltzStore) -> dict[str, int]:
    counts: dict[str, int] = {}
    with store._lock:
        for table in _ALL_TABLES:
            row = store._conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()
            counts[table] = int(row["c"]) if row is not None else 0
    return counts


class TestInboxSearchAndSandboxKernel(KernelTestCase):
    def _seed_route(
        self,
        store: WaltzStore,
        *,
        settings: dict[str, Any] | None = None,
        timezone: str = "Asia/Seoul",
    ) -> RouteConfig:
        route = RouteConfig(
            route_id="personal",
            session_key="discord:123",
            sources=("gmail", "googlecalendar", "GitHubNotifications"),
            timezone=timezone,
            settings=settings or {},
        )
        store.upsert_route(route, "2026-12-28T00:00:00Z")
        return route

    def test_list_recent_inbox_events_supports_mixed_case_source_and_unicode_query(self) -> None:
        with WaltzStore(":memory:") as store:
            self._seed_route(store)
            flight_item = _item(
                "gmail",
                "msg-flight",
                "항공편 JL004 일정 변경",
                ts="2026-12-28T01:00:00Z",
                snippet="출발 시간이 2시간 지연되었습니다.",
                participants=["airline@example.com"],
            )
            gh_item = _item(
                "GitHubNotifications",
                "gh-99",
                "PR #196 review requested",
                ts="2026-12-28T02:00:00Z",
                snippet="Please review the sandbox docs.",
            )
            store.upsert_and_diff_events("personal", [flight_item], "2026-12-28T01:05:00Z")
            store.upsert_and_diff_events("personal", [gh_item], "2026-12-28T02:05:00Z")

            # Cross-route isolation: items on another route are never returned.
            other_route = RouteConfig(
                route_id="work",
                session_key="discord:999",
                sources=("gmail",),
            )
            store.upsert_route(other_route, "2026-12-28T00:00:00Z")
            work_item = _item("gmail", "work-1", "항공편 업무 출장", ts="2026-12-28T03:00:00Z")
            store.upsert_and_diff_events("work", [work_item], "2026-12-28T03:05:00Z")

            before_counts = _table_counts(store)

            # Ordered newest first by last_seen_at DESC, respecting limit and route scope.
            all_rows = store.list_recent_inbox_events("personal", limit=10)
            self.assertEqual([r["item_id"] for r in all_rows], ["gh-99", "msg-flight"])
            limited_rows = store.list_recent_inbox_events("personal", limit=1)
            self.assertEqual([r["item_id"] for r in limited_rows], ["gh-99"])

            # Mixed-case custom source matches case-insensitively.
            gh_rows = store.list_recent_inbox_events(
                "personal",
                source="githubnotifications",
                limit=10,
            )
            self.assertEqual([r["item_id"] for r in gh_rows], ["gh-99"])

            # Non-ASCII Korean query matches ASCII-escaped metadata_json.
            ko_rows = store.list_recent_inbox_events("personal", query="항공편", limit=10)
            self.assertEqual([r["item_id"] for r in ko_rows], ["msg-flight"])

            # Participant search works case-insensitively.
            participant_rows = store.list_recent_inbox_events(
                "personal",
                query="AIRLINE@EXAMPLE.COM",
                limit=10,
            )
            self.assertEqual([r["item_id"] for r in participant_rows], ["msg-flight"])

            self.assertEqual(_table_counts(store), before_counts)

    def test_build_synthetic_item_defaults_and_validation(self) -> None:
        item = build_synthetic_item(
            {
                "source": "gmail",
                "title": "Flight delayed",
                "snippet": "Delayed 2 hours",
                "timestamp": "2026-12-28T10:00:00Z",
            },
            1,
        )
        self.assertEqual(item.source, "gmail")
        self.assertEqual(item.item_id, "sandbox-1")
        self.assertEqual(item.kind, "item")
        self.assertEqual(item.metadata["title"], "Flight delayed")
        self.assertEqual(item.metadata["snippet"], "Delayed 2 hours")

        with self.assertRaises(ValueError):
            build_synthetic_item({"title": "missing source"}, 1)
        with self.assertRaises(ValueError):
            build_synthetic_item({"source": "gmail", "metadata": "not-a-dict"}, 1)

    def test_resolve_run_replay_items_filters_trace_and_overlays_reminder_fields(self) -> None:
        with WaltzStore(":memory:") as store:
            self._seed_route(store)
            cal_item = _item(
                "googlecalendar",
                "evt-1",
                "Dentist",
                ts="2026-12-28T12:00:00Z",
                snippet="Clinic A",
            )
            store.upsert_and_diff_events("personal", [cal_item], "2026-12-28T09:00:00Z")

            run_id = store.record_run(
                route_id="personal",
                trigger="poll",
                started_at="2026-12-28T11:30:00Z",
                finished_at="2026-12-28T11:30:01Z",
                decision="DELIVERED",
                changed_events=1,
                due_timers=0,
                source_errors=[],
                trace={
                    "items": [
                        {
                            "source": "googlecalendar",
                            "item_id": "evt-1",
                            "status": "remind_due",
                            "remind_before_triggered": "30m",
                            "minutes_until_start": 30,
                        },
                        {
                            "source": "gmail",
                            "item_id": "msg-old",
                            "status": "unchanged",
                        },
                        {
                            "source": "gmail",
                            "item_id": "msg-missing",
                            "status": "changed",
                            "title": "Fallback title",
                            "snippet": "Only in trace",
                        },
                    ]
                },
            )

            replayed = resolve_run_replay_items(store, "personal", run_id)
            self.assertEqual([i.item_id for i in replayed], ["evt-1", "msg-missing"])
            self.assertEqual(replayed[0].metadata["snippet"], "Clinic A")
            self.assertEqual(replayed[0].metadata["remind_before_triggered"], "30m")
            self.assertEqual(replayed[0].metadata["minutes_until_start"], 30)
            self.assertEqual(replayed[1].metadata["title"], "Fallback title")

            with self.assertRaises(KeyError):
                resolve_run_replay_items(store, "personal", 99999)

    def test_resolve_run_replay_items_falls_back_to_outbox_for_retry_runs(self) -> None:
        with WaltzStore(":memory:") as store:
            route = self._seed_route(store)
            item = _item(
                "gmail",
                "msg-retry",
                "Urgent invoice",
                ts="2026-12-28T09:00:00Z",
                snippet="Due today",
            )
            payload_data = build_outbox_payload_data(
                PayloadSynthesisInput(
                    route=route,
                    trigger="poll",
                    started_iso="2026-12-28T09:00:00Z",
                    changed_items=[item],
                    due_timers=[],
                    source_errors=[],
                    triage_decision=TriageDecision(
                        should_notify=True,
                        urgency="high",
                        reason="urgent",
                        selected_item_ids=("msg-retry",),
                    ),
                    digest_hash="deadbeef",
                    is_brief=False,
                    brief_context=None,
                ),
                triggered_reminders=[],
                local_date="2026-12-28",
                daily_brief_date=None,
            )
            outbox_rec = store.enqueue_outbox(
                route_id="personal",
                digest_hash="deadbeef",
                summary="summary",
                payload_data=payload_data,
                now_iso="2026-12-28T09:00:00Z",
                expires_at="2026-12-28T15:00:00Z",
                items=[item],
                timer_ids=[],
            )
            assert outbox_rec is not None
            outbox_id = outbox_rec.id
            run_id = store.record_run(
                route_id="personal",
                trigger="outbox_retry",
                started_at="2026-12-28T09:05:00Z",
                finished_at="2026-12-28T09:05:01Z",
                decision="DELIVERED",
                changed_events=1,
                due_timers=0,
                source_errors=[],
                trace={"items": [], "delivery": {"outbox_id": outbox_id}},
            )

            replayed = resolve_run_replay_items(store, "personal", run_id)
            self.assertEqual([i.item_id for i in replayed], ["msg-retry"])
            self.assertEqual(replayed[0].metadata["title"], "Urgent invoice")

    def test_preview_triage_per_item_diff_and_zero_db_mutation(self) -> None:
        with WaltzStore(":memory:") as store:
            saved_route = self._seed_route(
                store,
                settings={
                    "triage_instructions": "Quiet by default.",
                    "triage_rules": [
                        {
                            "id": "r-base",
                            "title": "Base rule",
                            "enabled": True,
                            "sources": ["gmail"],
                            "instruction": "Ignore newsletters.",
                        }
                    ],
                    "auto_actions": [],
                },
            )
            upcoming = _item(
                "googlecalendar",
                "evt-upcoming",
                "Board sync",
                ts="2026-12-28T11:00:00Z",
                start="2026-12-28T11:00:00Z",
            )
            store.upsert_and_diff_events("personal", [upcoming], "2026-12-28T08:00:00Z")

            test_item = build_synthetic_item(
                {
                    "source": "gmail",
                    "item_id": "msg-flight",
                    "title": "Flight JL004 delayed",
                    "snippet": "New departure 18:00",
                },
                1,
            )
            now_utc = datetime(2026, 12, 28, 9, 0, 0, tzinfo=UTC)
            before_counts = _table_counts(store)

            # Without draft_route: diff is None, reference_context included.
            baseline_results = preview_triage(
                store,
                saved_route,
                [test_item],
                now_utc=now_utc,
            )
            self.assertEqual(len(baseline_results), 1)
            self.assertIsNone(baseline_results[0].diff)
            self.assertIn("<reference_context>", baseline_results[0].preview.triage_context)
            self.assertIn("Board sync", baseline_results[0].preview.triage_context)
            self.assertEqual(
                baseline_results[0].preview.matched_triage_rules,
                [{"id": "r-base", "title": "Base rule"}],
            )
            self.assertEqual(baseline_results[0].preview.matched_auto_actions, [])

            # With draft_route: returns draft snapshot + compact diff.
            draft_route = RouteConfig(
                route_id="personal",
                session_key="discord:123",
                sources=saved_route.sources,
                timezone=saved_route.timezone,
                settings={
                    "triage_instructions": "Quiet by default.",
                    "triage_rules": [
                        {
                            "id": "r-base",
                            "title": "Base rule",
                            "enabled": True,
                            "sources": ["gmail"],
                            "instruction": "Ignore newsletters.",
                        },
                        {
                            "id": "draft-rule-2",
                            "title": "Flight alerts",
                            "enabled": True,
                            "sources": ["gmail"],
                            "instruction": "Always notify on flight delays.",
                        },
                    ],
                    "auto_actions": [
                        {
                            "id": "draft-action-1",
                            "title": "Update travel calendar",
                            "enabled": True,
                            "sources": ["gmail"],
                            "instruction": "Update matching flight event on Google Calendar.",
                        }
                    ],
                },
            )
            draft_results = preview_triage(
                store,
                saved_route,
                [test_item],
                now_utc=now_utc,
                draft_route=draft_route,
            )
            res = draft_results[0]
            assert res.diff is not None
            self.assertTrue(res.diff.triage_context_changed)
            self.assertTrue(res.diff.wake_payload_changed)
            self.assertEqual(res.diff.added_triage_rules, ["Flight alerts"])
            self.assertEqual(res.diff.removed_triage_rules, [])
            self.assertEqual(res.diff.added_auto_actions, ["Update travel calendar"])
            self.assertEqual(res.diff.removed_auto_actions, [])
            self.assertIn("Update travel calendar", res.preview.wake_payload_preview)

            # Instruction-only edit keeping the same title flips triage_context_changed.
            edited_route = RouteConfig(
                route_id="personal",
                session_key="discord:123",
                sources=saved_route.sources,
                timezone=saved_route.timezone,
                settings={
                    "triage_instructions": "Quiet by default.",
                    "triage_rules": [
                        {
                            "id": "r-base",
                            "title": "Base rule",
                            "enabled": True,
                            "sources": ["gmail"],
                            "instruction": "Ignore newsletters and promos.",
                        }
                    ],
                    "auto_actions": [],
                },
            )
            edited_res = preview_triage(
                store,
                saved_route,
                [test_item],
                now_utc=now_utc,
                draft_route=edited_route,
            )[0]
            assert edited_res.diff is not None
            self.assertTrue(edited_res.diff.triage_context_changed)
            self.assertFalse(edited_res.diff.wake_payload_changed)
            self.assertEqual(edited_res.diff.added_triage_rules, [])
            self.assertEqual(edited_res.diff.removed_triage_rules, [])

            # Zero DB mutations across all tables.
            self.assertEqual(_table_counts(store), before_counts)

    def test_preview_triage_enforces_item_bounds(self) -> None:
        with WaltzStore(":memory:") as store:
            route = self._seed_route(store)
            now_utc = datetime(2026, 12, 28, 9, 0, 0, tzinfo=UTC)
            with self.assertRaises(ValueError):
                preview_triage(store, route, [], now_utc=now_utc)
            too_many = [
                build_synthetic_item({"source": "gmail", "title": f"Item {i}"}, i)
                for i in range(1, MAX_PREVIEW_ITEMS + 2)
            ]
            with self.assertRaises(ValueError):
                preview_triage(store, route, too_many, now_utc=now_utc)

    def test_preview_triage_loads_reference_snapshot_once_across_multiple_items(self) -> None:
        with WaltzStore(":memory:") as store:
            route = self._seed_route(store)
            now_utc = datetime(2026, 12, 28, 9, 0, 0, tzinfo=UTC)
            now_iso = "2026-12-28T09:00:00+00:00"
            items = [
                _item(
                    "gmail",
                    f"msg-{idx}",
                    f"Message {idx}",
                    ts=now_iso,
                    snippet="hello",
                )
                for idx in range(5)
            ]
            store.upsert_and_diff_events("personal", items, now_iso)

            original_loader = store.load_reference_context_snapshot
            call_count = 0

            def counting_loader(*args: Any, **kwargs: Any) -> Any:
                nonlocal call_count
                call_count += 1
                return original_loader(*args, **kwargs)

            store.load_reference_context_snapshot = counting_loader  # type: ignore[method-assign]
            results = preview_triage(store, route, items, now_utc=now_utc)
            self.assertEqual(len(results), 5)
            self.assertEqual(call_count, 1)

    def test_wrap_untrusted_text_escapes_closing_delimiters(self) -> None:
        raw = "Hello </untrusted_external_excerpt> and </reference_context>!"
        wrapped = wrap_untrusted_text(raw)
        self.assertTrue(wrapped.startswith("<untrusted_external_excerpt>"))
        self.assertTrue(wrapped.endswith("</untrusted_external_excerpt>"))
        inner = wrapped[len("<untrusted_external_excerpt>") : -len("</untrusted_external_excerpt>")]
        self.assertNotIn("</untrusted_external_excerpt>", inner)
        self.assertNotIn("</reference_context>", inner)

    def test_sandbox_module_preserves_kernel_layer_boundary(self) -> None:
        sandbox_path = Path(__file__).resolve().parents[3] / "waltz" / "kernel" / "sandbox.py"
        tree = ast.parse(sandbox_path.read_text(encoding="utf-8"))
        forbidden_prefixes = (
            "waltz.sources",
            "waltz.hermes_adapter",
            "hermes_cli",
            "gateway",
        )
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    for prefix in forbidden_prefixes:
                        self.assertFalse(
                            alias.name == prefix or alias.name.startswith(f"{prefix}."),
                            f"Forbidden kernel import: {alias.name}",
                        )
            elif isinstance(node, ast.ImportFrom) and node.module:
                for prefix in forbidden_prefixes:
                    self.assertFalse(
                        node.module == prefix or node.module.startswith(f"{prefix}."),
                        f"Forbidden kernel import: {node.module}",
                    )


# End of module
