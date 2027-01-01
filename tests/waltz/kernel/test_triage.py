"""Offline unit tests for waltz.kernel.engine (five-stage wake pipeline)."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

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
    InboxItem,
    RouteConfig,
    TriageDecision,
    compute_rule_content_hash,
    compute_snapshot_hash,
)
from waltz.kernel.store import WaltzStore


class TestKernelTriage(KernelTestCase):
    def test_triage_silent_suppresses_repeat_filter_calls_until_hash_changes(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=False, reason="low priority promo"))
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
                seed=True,
            )

            # New item arrives -> FilterPort says should_notify=False.
            src.items = [_make_item("gmail", "m2", "v1", "Promo email")]
            r1 = kernel.wake_route("personal")
            self.assertEqual(r1.decision, "TRIAGED_SILENT")
            self.assertFalse(r1.delivered)
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(len(dlv.deliveries), 0)

            # Subsequent wake with same unchanged item -> SILENT, FilterPort NOT re-called.
            r2 = kernel.wake_route("personal")
            self.assertEqual(r2.decision, "SILENT")
            self.assertEqual(len(flt.calls), 1)
            self.assertEqual(len(dlv.deliveries), 0)

            # Item changes snapshot_hash -> FilterPort IS called again.
            src.items = [_make_item("gmail", "m2", "v2", "Urgent follow-up")]
            flt.decision = TriageDecision(should_notify=True, urgency="high", reason="urgent")
            r3 = kernel.wake_route("personal")
            self.assertEqual(r3.decision, "DELIVERED")
            self.assertTrue(r3.delivered)
            self.assertEqual(len(flt.calls), 2)
            self.assertEqual(len(dlv.deliveries), 1)

    def test_triage_exception_fails_closed_and_retries_cleanly(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        item = _make_item("gmail", "m1", "v1", "Urgent invoice")
        src = FakeSource("gmail", [])
        flt = FakeFilter(
            TriageDecision(should_notify=True, urgency="high", reason="Important"),
            exc=RuntimeError("triage timeout"),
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
            kernel.bind_route(
                RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",)),
                seed=True,
            )

            src.items = [item]
            err_res = kernel.wake_route("personal")
            self.assertEqual(err_res.decision, "TRIAGE_ERROR")
            self.assertFalse(err_res.delivered)
            self.assertEqual(err_res.changed_events, 1)
            self.assertEqual(err_res.due_timers, 0)
            self.assertEqual(len(dlv.deliveries), 0)

            status = kernel.route_status("personal")
            self.assertEqual(status["recent_runs"][0]["decision"], "TRIAGE_ERROR")
            err_run_id = status["recent_runs"][0]["id"]
            err_detail = store.get_run_detail("personal", err_run_id)
            self.assertIsNotNone(err_detail)
            assert err_detail is not None
            self.assertIn("RuntimeError: triage timeout", err_detail["trace"]["triage"]["reason"])

            # Filter recovers -> next wake retries cleanly and delivers.
            flt.exc = None
            clock.advance(minutes=5)
            ok_res = kernel.wake_route("personal")
            self.assertEqual(ok_res.decision, "DELIVERED")
            self.assertTrue(ok_res.delivered)
            self.assertEqual(ok_res.changed_events, 1)
            self.assertEqual(len(dlv.deliveries), 1)
            self.assertEqual(len(flt.calls), 2)

    def test_triage_disabled_bypasses_filter_and_triage_instructions_in_payload(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=False, reason="would suppress"))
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
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("gmail",),
                    settings={
                        "triage_enabled": False,
                        "triage_instructions": "Summarize in bullet points in Korean.",
                    },
                ),
                seed=True,
            )

            src.items = [_make_item("gmail", "m-direct", "v1", "Direct alert")]
            res = kernel.wake_route("personal")
            self.assertEqual(res.decision, "DELIVERED")
            self.assertTrue(res.delivered)
            self.assertEqual(len(flt.calls), 0)
            self.assertEqual(len(dlv.deliveries), 1)
            payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[0], expected_retry=False
            )
            self.assertIn(
                "Triage instructions: Summarize in bullet points in Korean.",
                payload,
            )
            self.assertNotIn("Briefing instructions:", payload)

    def test_triage_instructions_passed_to_triage_and_delivered_payload(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="vip"))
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
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("gmail",),
                    settings={
                        "triage_enabled": True,
                        "triage_instructions": "Always alert for emails from boss@acme.com.",
                    },
                ),
                seed=True,
            )

            src.items = [_make_item("gmail", "m-vip", "v1", "Urgent from boss")]
            res = kernel.wake_route("personal")
            self.assertEqual(res.decision, "DELIVERED")
            self.assertEqual(len(flt.calls), 1)
            self.assertIn(
                "triage_instructions: Always alert for emails from boss@acme.com.",
                flt.calls[0][2],
            )
            self.assertEqual(len(dlv.deliveries), 1)
            payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[0], expected_retry=False
            )
            self.assertIn(
                "Triage instructions: Always alert for emails from boss@acme.com.",
                payload,
            )
            self.assertNotIn("Briefing instructions:", payload)

    def test_triage_mode_forwarded_to_filter_and_recorded_in_trace(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        dlv = FakeDelivery(accept=True)
        recorded_calls: list[tuple[str, str]] = []

        class ModeAwareFilter:
            def triage(
                self,
                route_id: str,
                items: list[InboxItem],
                context_summary: str,
                *,
                triage_mode: str = "light",
                workspace_dir: str = "",
            ) -> TriageDecision:
                del route_id, context_summary
                recorded_calls.append((triage_mode, workspace_dir))
                return TriageDecision(
                    should_notify=True,
                    urgency="high",
                    reason=f"triaged in {triage_mode} mode",
                    selected_item_ids=(items[0].item_id,),
                )

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=ModeAwareFilter(),
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("gmail",),
                    settings={
                        "triage_mode": "full",
                        "workspace_dir": "/tmp/waltz-workspace",
                    },
                ),
                seed=True,
            )

            src.items = [_make_item("gmail", "m-full", "v1", "Urgent calendar shift")]
            res = kernel.wake_route("personal")
            self.assertEqual(res.decision, "DELIVERED")
            self.assertEqual(recorded_calls, [("full", "/tmp/waltz-workspace")])

            run_id = store.route_status("personal")["recent_runs"][0]["id"]
            detail = store.get_run_detail("personal", run_id)
            assert detail is not None
            self.assertEqual(detail["trace"]["triage"]["mode"], "full")
            self.assertEqual(detail["trace"]["triage"]["workspace_dir"], "/tmp/waltz-workspace")
            self.assertEqual(detail["trace"]["triage"]["selected_item_ids"], ["m-full"])

        with self.assertRaises(ValueError):
            RouteConfig(
                route_id="bad",
                session_key="discord:1",
                settings={"triage_mode": "invalid_mode"},
            )

    def test_triage_timeout_sec_default_and_forwarded_to_filter(self) -> None:
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        dlv = FakeDelivery(accept=True)
        recorded_timeouts: list[int] = []

        class TimeoutAwareFilter:
            def triage(
                self,
                route_id: str,
                items: list[InboxItem],
                context_summary: str,
                *,
                triage_mode: str = "light",
                workspace_dir: str = "",
                triage_timeout_sec: int = 300,
            ) -> TriageDecision:
                del route_id, context_summary, triage_mode, workspace_dir
                recorded_timeouts.append(triage_timeout_sec)
                return TriageDecision(
                    should_notify=True,
                    urgency="normal",
                    reason="ok",
                    selected_item_ids=(items[0].item_id,),
                )

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src], "default_route": [src]},
                filter_port=TimeoutAwareFilter(),
                delivery_adapter=dlv,
                clock=clock,
            )
            default_cfg = RouteConfig(
                route_id="default_route",
                session_key="discord:1",
                sources=("gmail",),
            )
            self.assertEqual(default_cfg.settings["triage_timeout_sec"], 300)
            kernel.bind_route(default_cfg, seed=True)

            custom_cfg = RouteConfig(
                route_id="personal",
                session_key="discord:1",
                sources=("gmail",),
                settings={"triage_timeout_sec": 600},
            )
            kernel.bind_route(custom_cfg, seed=True)

            src.items = [_make_item("gmail", "m-timeout", "v1", "Urgent")]
            kernel.wake_route("default_route")
            kernel.wake_route("personal")
            self.assertEqual(recorded_timeouts, [300, 600])

    def test_triage_rules_source_scoped_filtering(self) -> None:
        """[TRG-AC-004] Triage context injects only enabled rules matching changed sources."""
        clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
        gmail_src = FakeSource("gmail", [])
        gcal_src = FakeSource("googlecalendar", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="high", reason="matched"))
        dlv = FakeDelivery(accept=True)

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
                daily_brief_time="08:00",
                timezone="UTC",
                settings={
                    "triage_instructions": "Common triage baseline rule.",
                    "triage_rules": [
                        {
                            "id": "tr-gmail",
                            "title": "Gmail VIP Rule",
                            "enabled": True,
                            "sources": [" Gmail ", "gmail"],
                            "instruction": "Always notify for CEO emails.",
                        },
                        {
                            "id": "tr-all",
                            "title": "Unscoped Urgency Rule",
                            "enabled": True,
                            "sources": [],
                            "instruction": "Notify for urgent deadlines across all sources.",
                        },
                        {
                            "id": "tr-disabled",
                            "title": "Disabled Rule",
                            "enabled": False,
                            "sources": [],
                            "instruction": "Never inject disabled triage rule.",
                        },
                        "malformed-entry",
                    ],
                },
            )
            self.assertEqual(len(cfg.settings["triage_rules"]), 3)
            self.assertEqual(cfg.settings["triage_rules"][0]["sources"], ["gmail"])
            self.assertEqual(cfg.settings["triage_rules"][1]["sources"], [])
            kernel.bind_route(cfg, seed=True)

            # 1. Gmail item: injects common triage_instructions + gmail rule + unscoped rule; excludes disabled rule.
            gmail_src.items = [_make_item("gmail", "m-ceo", "v1", "Urgent from CEO")]
            res1 = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res1.decision, "DELIVERED")
            self.assertEqual(len(flt.calls), 1)
            ctx1 = flt.calls[0][2]
            self.assertIn("triage_instructions: Common triage baseline rule.", ctx1)
            self.assertIn("Source-Scoped Triage Rules:", ctx1)
            self.assertIn("- [Gmail VIP Rule]: Always notify for CEO emails.", ctx1)
            self.assertIn(
                "- [Unscoped Urgency Rule]: Notify for urgent deadlines across all sources.",
                ctx1,
            )
            self.assertNotIn("Disabled Rule", ctx1)
            self.assertNotIn("Never inject disabled triage rule.", ctx1)

            # 2. Google Calendar-only item: injects common triage_instructions + unscoped rule; excludes gmail-only & disabled rules.
            gcal_src.items = [_make_item("googlecalendar", "ev-1", "v1", "Board Review")]
            res2 = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res2.decision, "DELIVERED")
            self.assertEqual(len(flt.calls), 2)
            ctx2 = flt.calls[1][2]
            self.assertIn("triage_instructions: Common triage baseline rule.", ctx2)
            self.assertIn("Source-Scoped Triage Rules:", ctx2)
            self.assertIn(
                "- [Unscoped Urgency Rule]: Notify for urgent deadlines across all sources.",
                ctx2,
            )
            self.assertNotIn("Gmail VIP Rule", ctx2)
            self.assertNotIn("Always notify for CEO emails.", ctx2)
            self.assertNotIn("Disabled Rule", ctx2)

            # 3. daily_brief never injects triage_rules.
            res_brief = kernel.wake_route("personal", trigger="daily_brief", force_brief=True)
            self.assertEqual(res_brief.decision, "DELIVERED")
            brief_payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[-1], expected_retry=False
            )
            self.assertNotIn("Source-Scoped Triage Rules:", brief_payload)
            self.assertNotIn("Gmail VIP Rule", brief_payload)
            self.assertNotIn("Unscoped Urgency Rule", brief_payload)

    def test_compute_rule_content_hash_and_legacy_duplicate_id_disambiguation(self) -> None:
        base_rule = {
            "id": "rule-1",
            "title": "Draft VIP reply",
            "enabled": True,
            "sources": ["googlecalendar", "gmail"],
            "instruction": "Draft a reply to VIP emails.",
        }
        h1 = compute_rule_content_hash(base_rule)
        self.assertEqual(len(h1), 16)
        self.assertEqual(h1, h1.lower())
        self.assertTrue(all(ch in "0123456789abcdef" for ch in h1))

        # Deterministic across source order, casing, whitespace, id, and enabled changes.
        same_content = {
            "id": "rule-renamed",
            "title": "  Draft VIP reply  ",
            "enabled": False,
            "sources": [" Gmail ", "GOOGLECALENDAR", "gmail"],
            "instruction": "  Draft a reply to VIP emails.  ",
        }
        self.assertEqual(compute_rule_content_hash(same_content), h1)

        # Changes when title, instruction, or sources change.
        self.assertNotEqual(
            compute_rule_content_hash({**base_rule, "title": "Different title"}),
            h1,
        )
        self.assertNotEqual(
            compute_rule_content_hash({**base_rule, "instruction": "Different instruction."}),
            h1,
        )
        self.assertNotEqual(
            compute_rule_content_hash({**base_rule, "sources": ["gmail"]}),
            h1,
        )

        # Legacy duplicate IDs in stored route settings are deterministically disambiguated on read.
        cfg = RouteConfig(
            route_id="legacy",
            session_key="discord:1",
            settings={
                "auto_actions": [
                    {"id": "dup", "title": "First", "instruction": "Do first."},
                    {"id": "dup", "title": "Second", "instruction": "Do second."},
                    {"id": "dup-2", "title": "Third", "instruction": "Do third."},
                    {"id": "dup", "title": "Fourth", "instruction": "Do fourth."},
                ],
                "triage_rules": [
                    {"id": "tr-dup", "title": "T1", "instruction": "Check 1."},
                    {"id": "tr-dup", "title": "T2", "instruction": "Check 2."},
                ],
            },
        )
        self.assertEqual(
            [r["id"] for r in cfg.settings["auto_actions"]],
            ["dup", "dup-2", "dup-2-2", "dup-3"],
        )
        self.assertEqual(
            [r["id"] for r in cfg.settings["triage_rules"]],
            ["tr-dup", "tr-dup-2"],
        )

    def test_cross_source_reference_context_passed_to_triage_and_strictly_separated(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        upcoming_meeting = InboxItem(
            source="googlecalendar",
            item_id="evt-sync-1",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-sync-1", "status": "confirmed"}),
            metadata={
                "summary": "Design Review with Alice",
                "start": "2026-12-16T11:00:00Z",
                "end": "2026-12-16T12:00:00Z",
                "organizer": "alice@example.com",
                "attendees": ["alice@example.com", "me@example.com"],
                "participants": ["alice@example.com", "me@example.com"],
            },
        )
        removed_meeting = InboxItem(
            source="googlecalendar",
            item_id="evt-removed-1",
            kind="calendar_event",
            snapshot_hash=compute_snapshot_hash({"id": "evt-removed-1", "status": "removed"}),
            metadata={
                "summary": "Cancelled Lunch",
                "start": "2026-12-16T12:30:00Z",
                "status": "removed",
                "participants": ["alice@example.com"],
            },
        )
        prior_thread_mail = InboxItem(
            source="gmail",
            item_id="msg-old-1",
            kind="email_message",
            snapshot_hash=compute_snapshot_hash({"id": "msg-old-1", "threadId": "thr-42"}),
            metadata={
                "subject": "Design doc draft",
                "sender": "Alice <alice@example.com>",
                "thread_id": "thr-42",
                "participants": ["Alice <alice@example.com>"],
                "timestamp": "2026-12-16T08:00:00Z",
                "snippet": "Here is the draft before our review.",
            },
        )
        gmail = FakeSource("gmail", [prior_thread_mail])
        cal = FakeSource("googlecalendar", [upcoming_meeting, removed_meeting], lookahead_hours=24)
        flt = FakeFilter(
            TriageDecision(should_notify=True, urgency="high", reason="related to upcoming meeting")
        )
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [gmail, cal]},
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
            kernel.add_followup(
                "personal",
                "Send slides to Alice",
                "2026-12-16T10:30:00+00:00",
            )

            # 1. Unchanged poll -> SILENT with 0 LLM calls.
            clock.advance(minutes=10)
            r_quiet = kernel.wake_route("personal")
            self.assertEqual(r_quiet.decision, "SILENT")
            self.assertEqual(len(flt.calls), 0)

            # 2. New email from Alice on same thread -> triage gets ONLY new email in changed_items,
            #    and receives unchanged upcoming meeting + prior thread mail + timer in
            #    <reference_context>.
            clock.advance(minutes=10)
            new_mail = InboxItem(
                source="gmail",
                item_id="msg-new-2",
                kind="email_message",
                snapshot_hash=compute_snapshot_hash({"id": "msg-new-2", "threadId": "thr-42"}),
                metadata={
                    "subject": "Running 15m late",
                    "sender": "Alice <alice@example.com>",
                    "thread_id": "thr-42",
                    "participants": ["Alice <alice@example.com>"],
                    "timestamp": "2026-12-16T09:19:00Z",
                    "snippet": "Can we push the review by 15 minutes?",
                },
            )
            gmail.items = [prior_thread_mail, new_mail]
            r_wake = kernel.wake_route("personal")
            self.assertEqual(r_wake.decision, "DELIVERED")
            self.assertEqual(len(flt.calls), 1)

            _route_id, triaged_items, context_summary = flt.calls[0]
            self.assertEqual([item.item_id for item in triaged_items], ["msg-new-2"])
            self.assertIn("<reference_context>", context_summary)
            self.assertIn("</reference_context>", context_summary)
            self.assertIn("Design Review with Alice", context_summary)
            self.assertIn("Design doc draft", context_summary)
            self.assertIn("Send slides to Alice", context_summary)
            self.assertNotIn("Cancelled Lunch", context_summary)

            run_id = store.route_status("personal")["recent_runs"][0]["id"]
            detail = store.get_run_detail("personal", run_id)
            assert detail is not None
            self.assertEqual(
                detail["trace"]["triage"]["reference_context_counts"],
                {"upcoming": 1, "related": 1, "pending_timers": 1},
            )

    def test_custom_source_metadata_participates_in_reference_context_without_hardcoding(
        self,
    ) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        due_task = InboxItem(
            source="linear-tasks",
            item_id="LIN-100",
            kind="connector_item",
            snapshot_hash=compute_snapshot_hash({"id": "LIN-100", "status": "open"}),
            metadata={
                "title": "Release cut deadline",
                "due_at": "2026-12-16T14:00:00Z",
                "participants": ["bob@acme.io"],
            },
        )
        related_ticket = InboxItem(
            source="linear-tasks",
            item_id="LIN-101",
            kind="connector_item",
            snapshot_hash=compute_snapshot_hash({"id": "LIN-101", "status": "open"}),
            metadata={
                "title": "Auth refactor thread",
                "thread_id": "epic-auth",
                "participants": ["bob@acme.io"],
            },
        )
        linear_src = FakeSource("linear-tasks", [due_task, related_ticket])
        github_src = FakeSource("github-prs", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="normal", reason="pr review"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [linear_src, github_src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                ),
                seed=True,
            )

            clock.advance(minutes=15)
            github_src.items = [
                InboxItem(
                    source="github-prs",
                    item_id="PR-55",
                    kind="connector_item",
                    snapshot_hash=compute_snapshot_hash({"id": "PR-55", "status": "open"}),
                    metadata={
                        "title": "Fix auth token refresh",
                        "thread_id": "epic-auth",
                        "participants": ["Bob <bob@acme.io>"],
                    },
                )
            ]
            res = kernel.wake_route("personal")
            self.assertEqual(res.decision, "DELIVERED")
            self.assertEqual(len(flt.calls), 1)
            _route_id, triaged_items, context_summary = flt.calls[0]
            self.assertEqual([item.item_id for item in triaged_items], ["PR-55"])
            self.assertIn("<reference_context>", context_summary)
            self.assertIn("Release cut deadline", context_summary)
            self.assertIn("Auth refactor thread", context_summary)

            run_id = store.route_status("personal")["recent_runs"][0]["id"]
            detail = store.get_run_detail("personal", run_id)
            assert detail is not None
            self.assertEqual(
                detail["trace"]["triage"]["reference_context_counts"],
                {"upcoming": 1, "related": 1, "pending_timers": 0},
            )

    def test_triage_context_includes_only_matching_enabled_auto_actions_and_bounds_output(
        self,
    ) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        gmail_src = FakeSource("gmail", [])
        gcal_src = FakeSource("googlecalendar", [])
        flt = FakeFilter(TriageDecision(should_notify=False, urgency="low", reason="quiet"))
        dlv = FakeDelivery(accept=True)

        long_instruction = "Draft a polite VIP reply and tag it. " + ("X" * 400)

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
                            "instruction": long_instruction,
                        },
                        {
                            "id": "aa-gcal",
                            "title": "Auto-RSVP standups",
                            "enabled": True,
                            "sources": ["googlecalendar"],
                            "instruction": "Accept standup invites.",
                        },
                        {
                            "id": "aa-all",
                            "title": "Log urgent items",
                            "enabled": True,
                            "sources": [],
                            "instruction": "Append urgent items to daily notes.",
                        },
                        {
                            "id": "aa-disabled",
                            "title": "Disabled Auto-Action",
                            "enabled": False,
                            "sources": ["gmail"],
                            "instruction": "Never surface disabled auto-actions.",
                        },
                    ]
                },
            )
            kernel.bind_route(cfg, seed=True)

            # 1. Gmail-only change: triage context gets gmail + unscoped rules, not gcal/disabled.
            gmail_src.items = [_make_item("gmail", "msg-1", "v1", "VIP Email")]
            res1 = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res1.decision, "TRIAGED_SILENT")
            self.assertEqual(len(flt.calls), 1)
            ctx1 = flt.calls[0][2]
            self.assertIn("Enabled Pre-authorized Auto-Actions", ctx1)
            self.assertIn("id=aa-gmail", ctx1)
            self.assertIn("sources=gmail", ctx1)
            self.assertIn("Draft VIP reply", ctx1)
            self.assertIn("id=aa-all", ctx1)
            self.assertIn("sources=all sources", ctx1)
            self.assertNotIn("aa-gcal", ctx1)
            self.assertNotIn("Auto-RSVP standups", ctx1)
            self.assertNotIn("aa-disabled", ctx1)
            self.assertNotIn("Disabled Auto-Action", ctx1)
            # Instruction preview is bounded at the medium preset's 300 chars.
            self.assertNotIn("X" * 310, ctx1)

            # 2. Unchanged poll remains 0-call Quiet Gate.
            res2 = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res2.decision, "SILENT")
            self.assertEqual(len(flt.calls), 1)

            # 3. Daily brief still excludes auto_actions and does not call triage.
            res_brief = kernel.wake_route("personal", trigger="daily_brief", force_brief=True)
            self.assertEqual(res_brief.decision, "DELIVERED")
            self.assertEqual(len(flt.calls), 1)
            brief_payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[-1], expected_retry=False
            )
            self.assertNotIn("Pre-authorized Auto-Actions", brief_payload)
            self.assertNotIn("Draft VIP reply", brief_payload)

    def test_selected_item_ids_scopes_changed_events_and_auto_actions(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC))
        gmail_src = FakeSource("gmail", [])
        gcal_src = FakeSource("googlecalendar", [])
        flt = FakeFilter(
            TriageDecision(
                should_notify=True,
                urgency="high",
                reason="only msg-1 needs action",
                selected_item_ids=("msg-1",),
            )
        )
        dlv = FakeDelivery(accept=True)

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
                            "instruction": "Draft a reply to VIP emails.",
                        },
                        {
                            "id": "aa-gcal",
                            "title": "Auto-RSVP standups",
                            "enabled": True,
                            "sources": ["googlecalendar"],
                            "instruction": "Accept standup invites.",
                        },
                        {
                            "id": "aa-all",
                            "title": "Log urgent items",
                            "enabled": True,
                            "sources": [],
                            "instruction": "Log urgent items.",
                        },
                    ]
                },
            )
            kernel.bind_route(cfg, seed=True)

            gmail_src.items = [_make_item("gmail", "msg-1", "v1", "Urgent VIP Email")]
            gcal_src.items = [_make_item("googlecalendar", "evt-2", "v1", "Optional FYI Sync")]
            res = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res.decision, "DELIVERED")
            self.assertEqual(len(dlv.deliveries), 1)
            payload = self._assert_compact_trigger_and_render_payload(
                kernel, dlv.deliveries[0], expected_retry=False
            )

            # changed_events contains ONLY msg-1, not evt-2.
            self.assertIn("changed_events:", payload)
            self.assertIn('"item_id": "msg-1"', payload)
            self.assertNotIn('"item_id": "evt-2"', payload)
            self.assertNotIn("Optional FYI Sync", payload)

            # Auto-Actions scoped to selected item's source (gmail + unscoped only; no gcal).
            self.assertIn("Draft VIP reply", payload)
            self.assertIn("Log urgent items", payload)
            self.assertNotIn("Auto-RSVP standups", payload)

            run_id = store.route_status("personal")["recent_runs"][0]["id"]
            detail = store.get_run_detail("personal", run_id)
            assert detail is not None
            injected_ids = [
                entry["id"] for entry in detail["trace"]["delivery"]["injected_auto_actions"]
            ]
            self.assertEqual(injected_ids, ["aa-gmail", "aa-all"])
            self.assertEqual(detail["trace"]["delivery"]["selected_event_count"], 1)
            self.assertEqual(detail["trace"]["delivery"]["unselected_event_count"], 1)

    def test_selected_item_ids_unknown_or_empty_falls_back_to_all_changed_items(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 11, 0, 0, tzinfo=UTC))
        gmail_src = FakeSource("gmail", [])
        gcal_src = FakeSource("googlecalendar", [])
        dlv = FakeDelivery(accept=True)

        for idx, selected_ids in enumerate((("nonexistent",), ())):
            flt = FakeFilter(
                TriageDecision(
                    should_notify=True,
                    urgency="normal",
                    reason="fallback test",
                    selected_item_ids=selected_ids,
                )
            )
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
                gmail_src.items = []
                gcal_src.items = []
                kernel.bind_route(cfg, seed=True)

                gmail_src.items = [_make_item("gmail", f"msg-{idx}", "v1", "Email Alert")]
                gcal_src.items = [
                    _make_item("googlecalendar", f"evt-{idx}", "v1", "Calendar Alert")
                ]
                res = kernel.wake_route("personal", trigger="poll")
                self.assertEqual(res.decision, "DELIVERED")
                payload = self._assert_compact_trigger_and_render_payload(
                    kernel, dlv.deliveries[-1], expected_retry=False
                )
                self.assertIn(f'"item_id": "msg-{idx}"', payload)
                self.assertIn(f'"item_id": "evt-{idx}"', payload)
                self.assertIn("Draft VIP reply", payload)
                self.assertIn("Auto-RSVP standups", payload)

    def test_triage_model_and_provider_forwarded_and_recorded_in_trace(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 13, 0, 0, tzinfo=UTC))
        gmail_src = FakeSource("gmail", [])
        dlv = FakeDelivery(accept=True)
        filter_calls: list[dict[str, str]] = []
        should_fail = {"value": False}

        class ModelAwareFilter:
            def triage(
                self,
                route_id: str,
                items: list[InboxItem],
                context_summary: str,
                *,
                triage_mode: str = "light",
                workspace_dir: str = "",
                triage_timeout_sec: int = 300,
                model: str = "",
                provider: str = "",
            ) -> TriageDecision:
                filter_calls.append(
                    {
                        "route_id": route_id,
                        "triage_mode": triage_mode,
                        "model": model,
                        "provider": provider,
                    }
                )
                if should_fail["value"]:
                    raise RuntimeError("provider unavailable")
                return TriageDecision(
                    should_notify=False,
                    urgency="low",
                    reason="routine",
                )

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [gmail_src]},
                filter_port=ModelAwareFilter(),
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("gmail",),
                    settings={
                        "triage_enabled": True,
                        "triage_mode": "light",
                        "triage_model": "openai/gpt-4o-mini",
                        "triage_provider": "openrouter",
                    },
                ),
                seed=True,
            )

            gmail_src.items = [_make_item("gmail", "msg-1", "v1", "FYI")]
            res = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res.decision, "TRIAGED_SILENT")
            self.assertEqual(len(filter_calls), 1)
            self.assertEqual(filter_calls[0]["model"], "openai/gpt-4o-mini")
            self.assertEqual(filter_calls[0]["provider"], "openrouter")

            run_id = store.route_status("personal")["recent_runs"][0]["id"]
            detail = store.get_run_detail("personal", run_id)
            assert detail is not None
            self.assertEqual(detail["trace"]["triage"]["model"], "openai/gpt-4o-mini")
            self.assertEqual(detail["trace"]["triage"]["provider"], "openrouter")

            # Error path also records configured model/provider in trace["triage"]
            should_fail["value"] = True
            gmail_src.items = [_make_item("gmail", "msg-2", "v1", "Another FYI")]
            err_res = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(err_res.decision, "TRIAGE_ERROR")
            err_run_id = store.route_status("personal")["recent_runs"][0]["id"]
            err_detail = store.get_run_detail("personal", err_run_id)
            assert err_detail is not None
            self.assertEqual(err_detail["trace"]["triage"]["model"], "openai/gpt-4o-mini")
            self.assertEqual(err_detail["trace"]["triage"]["provider"], "openrouter")

            # Empty overrides record None in trace["triage"]
            should_fail["value"] = False
            store.upsert_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("gmail",),
                    settings={
                        "triage_enabled": True,
                        "triage_mode": "light",
                        "triage_model": "",
                        "triage_provider": "",
                    },
                ),
                now_iso=clock.now_utc().isoformat(),
            )
            res_default = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res_default.decision, "TRIAGED_SILENT")
            self.assertEqual(filter_calls[-1]["model"], "")
            self.assertEqual(filter_calls[-1]["provider"], "")
            def_run_id = store.route_status("personal")["recent_runs"][0]["id"]
            def_detail = store.get_run_detail("personal", def_run_id)
            assert def_detail is not None
            self.assertIsNone(def_detail["trace"]["triage"]["model"])
            self.assertIsNone(def_detail["trace"]["triage"]["provider"])

    def test_triage_stage_four_way_outcomes_characterization(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC))
        cal_src = FakeSource("googlecalendar", [])
        flt = FakeFilter(TriageDecision(should_notify=True, urgency="normal", reason="init"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [cal_src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:1",
                    sources=("googlecalendar",),
                    daily_brief_time="08:00",
                    timezone="UTC",
                ),
                seed=True,
            )

            # 1. Bypassed (daily_brief / followup): filter not called, skipped_reason="bypass_trigger"
            res_brief = kernel.wake_route("personal", trigger="daily_brief", force_brief=True)
            self.assertEqual(res_brief.decision, "DELIVERED")
            self.assertEqual(len(flt.calls), 0)
            brief_run = store.get_run_detail(
                "personal", store.route_status("personal")["recent_runs"][0]["id"]
            )
            assert brief_run is not None
            self.assertFalse(brief_run["trace"]["triage"]["ran"])
            self.assertEqual(brief_run["trace"]["triage"]["skipped_reason"], "bypass_trigger")

            kernel.add_followup("personal", "Check contract", "2026-12-16T09:05:00+00:00")
            clock.advance(minutes=10)
            res_fu = kernel.wake_route("personal", trigger="followup")
            self.assertEqual(res_fu.decision, "DELIVERED")
            self.assertEqual(len(flt.calls), 0)
            fu_run = store.get_run_detail(
                "personal", store.route_status("personal")["recent_runs"][0]["id"]
            )
            assert fu_run is not None
            self.assertEqual(fu_run["trace"]["triage"]["skipped_reason"], "bypass_trigger")

            # 2. Notify with remind_before persistence and trace["triage"] fields
            ev_notify = InboxItem(
                source="googlecalendar",
                item_id="ev-notify",
                kind="calendar_event",
                snapshot_hash=compute_snapshot_hash({"id": "ev-notify", "v": 1}),
                metadata={"summary": "Board Call", "start": "2026-12-16T14:00:00+00:00"},
            )
            cal_src.items = [ev_notify]
            flt.decision = TriageDecision(
                should_notify=True,
                urgency="high",
                reason="important call",
                selected_item_ids=("ev-notify",),
                remind_before={"ev-notify": [30]},
            )
            res_notify = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res_notify.decision, "DELIVERED")
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "ev-notify"),
                ([30], []),
            )
            notify_run = store.get_run_detail(
                "personal", store.route_status("personal")["recent_runs"][0]["id"]
            )
            assert notify_run is not None
            self.assertTrue(notify_run["trace"]["triage"]["ran"])
            self.assertTrue(notify_run["trace"]["triage"]["notify"])
            self.assertEqual(notify_run["trace"]["triage"]["urgency"], "high")
            self.assertEqual(notify_run["trace"]["triage"]["remind_before"], {"ev-notify": ["30m"]})

            # 3. Silent commits triaged_silent while still persisting remind_before
            ev_silent = InboxItem(
                source="googlecalendar",
                item_id="ev-silent",
                kind="calendar_event",
                snapshot_hash=compute_snapshot_hash({"id": "ev-silent", "v": 1}),
                metadata={"summary": "Dentist", "start": "2026-12-16T16:00:00+00:00"},
            )
            cal_src.items = [ev_notify, ev_silent]
            flt.decision = TriageDecision(
                should_notify=False,
                urgency="low",
                reason="remind later",
                remind_before={"ev-silent": [60]},
            )
            res_silent = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res_silent.decision, "TRIAGED_SILENT")
            self.assertEqual(
                store.get_item_reminder_state("personal", "googlecalendar", "ev-silent"),
                ([60], []),
            )
            # Re-polling unchanged silent item stays SILENT (triaged_silent was committed).
            self.assertEqual(kernel.wake_route("personal", trigger="poll").decision, "SILENT")

            # 4. Error records TRIAGE_ERROR without committing items
            ev_err = InboxItem(
                source="googlecalendar",
                item_id="ev-err",
                kind="calendar_event",
                snapshot_hash=compute_snapshot_hash({"id": "ev-err", "v": 1}),
                metadata={"summary": "Flight", "start": "2026-12-16T18:00:00+00:00"},
            )
            cal_src.items = [ev_notify, ev_silent, ev_err]
            flt.exc = RuntimeError("backend down")
            res_err = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res_err.decision, "TRIAGE_ERROR")
            # Next poll after recovery still sees ev-err as uncommitted changed item.
            flt.exc = None
            flt.decision = TriageDecision(should_notify=True, urgency="high", reason="recovered")
            res_rec = kernel.wake_route("personal", trigger="poll")
            self.assertEqual(res_rec.decision, "DELIVERED")
            self.assertEqual(res_rec.changed_events, 1)

    def test_run_triage_stage_direct_outcomes(self) -> None:
        from waltz.kernel.ingestion import IngestStageResult
        from waltz.kernel.triage import TriageStageOutcome, run_triage_stage
        from waltz.kernel.wake_trace import build_initial_wake_trace

        now = datetime(2026, 12, 16, 9, 0, 0, tzinfo=UTC)
        route = RouteConfig(route_id="personal", session_key="discord:1", sources=("gmail",))
        item = _make_item("gmail", "m-direct-1", "v1", "Direct unit test")

        def _make_ingest() -> IngestStageResult:
            return IngestStageResult(
                polled_items=[item],
                poll_outcomes=[],
                changed_items=[item],
                due_timers=[],
                source_errors=[],
                triggered_reminders=[],
                trace=build_initial_wake_trace(
                    sources_polled=["gmail"],
                    polled_items=[item],
                    due_timers=[],
                    seed=False,
                    item_statuses={("gmail", "m-direct-1"): "changed"},
                    remind_due_meta={},
                    vanished_diagnostics={},
                    triage_mode="light",
                    workspace_dir="",
                ),
            )

        with WaltzStore(":memory:") as store:
            store.upsert_route(route, now.isoformat())
            store.upsert_and_diff_events("personal", [item], now.isoformat())

            # Bypassed when filter_port is None.
            ing_none = _make_ingest()
            out_none = run_triage_stage(
                store,
                None,
                route,
                ing_none,
                trigger="poll",
                started_dt=now,
                effective_force_brief=False,
            )
            self.assertEqual(out_none, TriageStageOutcome(status="bypassed"))
            self.assertEqual(ing_none.trace["triage"]["skipped_reason"], "no_filter")

            # Error path returns error outcome with formatted error_detail.
            ing_err = _make_ingest()
            out_err = run_triage_stage(
                store,
                FakeFilter(TriageDecision(should_notify=True), exc=ValueError("bad json")),
                route,
                ing_err,
                trigger="poll",
                started_dt=now,
                effective_force_brief=False,
            )
            self.assertEqual(out_err.status, "error")
            self.assertIn("ValueError: bad json", out_err.error_detail)
            self.assertIsNone(out_err.decision)


if __name__ == "__main__":
    unittest.main()
