"""Offline unit tests for waltz.hermes_adapter and root plugin entrypoint."""

from __future__ import annotations

import contextvars
import json
import sys
import tempfile
import types
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

from tests.waltz.hermes_adapter._fakes import (
    FakeClock,
    FakeSource,
    StubLLM,
    StubLLMResponse,
    StubPluginContext,
    _make_item,
)
from waltz.hermes_adapter import (
    HermesTriageFilter,
    WaltzPluginRuntime,
)
from waltz.kernel.models import InboxItem
from waltz.sources.registry import SourceRegistry


class TestAdapterTools(unittest.TestCase):
    def test_waltz_configure_deep_merge_custom_sources_and_write_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            connector_calls: list[tuple[str, dict[str, Any], str]] = []

            class StubConn:
                def call_readonly(
                    self,
                    tool_name: str,
                    arguments: dict[str, Any],
                    call_id: str,
                ) -> dict[str, Any]:
                    connector_calls.append((tool_name, arguments, call_id))
                    if tool_name == "connectors__github__LIST_ISSUES":
                        return {
                            "response": {
                                "successful": True,
                                "data": {
                                    "items": [
                                        {
                                            "id": "gh-1",
                                            "title": "New bug report",
                                            "updatedAt": "2026-12-14T09:00:00Z",
                                        }
                                    ]
                                },
                            }
                        }
                    return {"response": {"successful": True, "data": {"messages": []}}}

            runtime = WaltzPluginRuntime(ctx, clock=clock, connector=StubConn())
            runtime.register_tools()
            try:
                bind_resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:77",
                            "sources": ["gmail"],
                            "seed": True,
                        }
                    )
                )
                self.assertTrue(bind_resp["ok"])

                # 1. Configure initial gmail source_configs, quiet_hours, brief/triage instructions
                cfg1 = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "source_configs": {
                                "gmail": {
                                    "query": "in:inbox is:unread",
                                    "max_results": 15,
                                    "extra_params": {"include_spam_trash": False},
                                }
                            },
                            "quiet_hours": {"enabled": True, "start": "22:30", "end": "06:30"},
                            "daily_brief_enabled": False,
                            "brief_instructions": "Lead with calendar conflicts.",
                            "triage_instructions": "Only alert for urgent emails.",
                        }
                    )
                )
                self.assertTrue(cfg1["ok"])
                self.assertEqual(
                    cfg1["route"]["settings"]["source_configs"]["gmail"],
                    {
                        "query": "in:inbox is:unread",
                        "max_results": 15,
                        "extra_params": {"include_spam_trash": False},
                    },
                )
                self.assertEqual(
                    cfg1["route"]["settings"]["quiet_hours"],
                    {"enabled": True, "start": "22:30", "end": "06:30"},
                )
                self.assertFalse(cfg1["route"]["settings"]["daily_brief_enabled"])
                self.assertEqual(
                    cfg1["route"]["settings"]["brief_instructions"],
                    "Lead with calendar conflicts.",
                )
                self.assertEqual(
                    cfg1["route"]["settings"]["triage_instructions"],
                    "Only alert for urgent emails.",
                )

                # 2. Deep-merge source_configs: changing gmail query preserves max_results!
                cfg2 = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "source_configs": {"gmail": {"query": "from:vip@acme.com"}},
                        }
                    )
                )
                self.assertTrue(cfg2["ok"])
                self.assertEqual(
                    cfg2["route"]["settings"]["source_configs"]["gmail"],
                    {
                        "query": "from:vip@acme.com",
                        "max_results": 15,
                        "extra_params": {"include_spam_trash": False},
                    },
                )

                # 3. Add a custom read-only connector source -> live-registered immediately!
                cfg3 = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "custom_sources": [
                                {
                                    "name": "github-issues",
                                    "tool": "connectors__github__LIST_ISSUES",
                                    "params": {"owner": "acme", "repo": "app"},
                                    "items_path": "data.items",
                                }
                            ],
                        }
                    )
                )
                self.assertTrue(cfg3["ok"])
                self.assertEqual(
                    runtime._configured_source_names["personal"],
                    ("gmail", "github-issues"),
                )

                # Wake immediately -> polls both gmail and github-issues live!
                connector_calls.clear()
                wake = json.loads(ctx.tools["waltz_wake_now"]["handler"]({"route_id": "personal"}))
                self.assertTrue(wake["ok"])
                self.assertEqual(wake["decision"], "DELIVERED")
                self.assertEqual(wake["changed_events"], 1)
                called_tools = [c[0] for c in connector_calls]
                self.assertIn("connectors__gmail__FETCH_EMAILS", called_tools)
                self.assertIn("connectors__github__LIST_ISSUES", called_tools)

                # 4. Reject write tool in custom_sources
                bad_cfg = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "custom_sources": [
                                {
                                    "name": "bad-write",
                                    "tool": "connectors__gmail__SEND_EMAIL",
                                    "params": {},
                                }
                            ],
                        }
                    )
                )
                self.assertFalse(bad_cfg["ok"])
                self.assertEqual(bad_cfg["error"], "INVALID_ARGUMENT")
                self.assertIn("blocked", bad_cfg["message"].lower())

                # 5. Update triage_mode to 'full' and workspace_dir, and reject invalid values
                cfg_mode = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "triage_mode": "full",
                            "workspace_dir": "  /tmp/my-workspace  ",
                        }
                    )
                )
                self.assertTrue(cfg_mode["ok"])
                self.assertEqual(cfg_mode["route"]["settings"]["triage_mode"], "full")
                self.assertEqual(
                    cfg_mode["route"]["settings"]["workspace_dir"],
                    "/tmp/my-workspace",
                )

                bad_ws = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {"route_id": "personal", "workspace_dir": "x" * 1025}
                    )
                )
                self.assertFalse(bad_ws["ok"])
                self.assertEqual(bad_ws["error"], "INVALID_ARGUMENT")

                bad_mode = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {"route_id": "personal", "triage_mode": "turbo"}
                    )
                )
                self.assertFalse(bad_mode["ok"])
                self.assertEqual(bad_mode["error"], "INVALID_ARGUMENT")

                # 6. Unknown route returns UNKNOWN_ROUTE
                missing_cfg = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {"route_id": "nonexistent", "poll_interval_sec": 120}
                    )
                )
                self.assertFalse(missing_cfg["ok"])
                self.assertEqual(missing_cfg["error"], "UNKNOWN_ROUTE")
            finally:
                runtime.close()

    def test_waltz_bind_captures_session_cwd_and_preserves_on_rebind(self) -> None:
        """[BIND-AC-001] Bind stores route state and session cwd in SQLite and preserves it on rebind."""
        with tempfile.TemporaryDirectory() as tmpdir:
            workspace_path = Path(tmpdir) / "bound-project"
            workspace_path.mkdir()
            ctx = StubPluginContext(
                Path(tmpdir),
                session_cwd_value=workspace_path,
            )
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                # 1. Initial bind captures ctx.session_cwd() into settings["workspace_dir"]
                bind1 = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:99",
                            "seed": False,
                        }
                    )
                )
                self.assertTrue(bind1["ok"])
                self.assertEqual(bind1["workspace_dir"], str(workspace_path))
                route1 = runtime.store.get_route("personal")
                assert route1 is not None
                self.assertEqual(route1.settings["workspace_dir"], str(workspace_path))

                # 2. Re-bind when session_cwd() returns empty preserves existing workspace_dir
                ctx.session_cwd_value = ""
                bind2 = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:99",
                            "seed": False,
                        }
                    )
                )
                self.assertTrue(bind2["ok"])
                self.assertEqual(bind2["workspace_dir"], str(workspace_path))
                route2 = runtime.store.get_route("personal")
                assert route2 is not None
                self.assertEqual(route2.settings["workspace_dir"], str(workspace_path))

                # 3. Explicit workspace_dir on waltz_bind overrides existing value
                override_path = str(Path(tmpdir) / "override-ws")
                bind3 = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:99",
                            "workspace_dir": f"  {override_path}  ",
                            "seed": False,
                        }
                    )
                )
                self.assertTrue(bind3["ok"])
                self.assertEqual(bind3["workspace_dir"], override_path)
                route3 = runtime.store.get_route("personal")
                assert route3 is not None
                self.assertEqual(route3.settings["workspace_dir"], override_path)
            finally:
                runtime.close()

    def test_waltz_record_triage_tool_validation_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            handler = ctx.tools["waltz_record_triage"]["handler"]
            try:
                # 1. Valid call derives route_id from triage_token prefix
                ok_resp = json.loads(
                    handler(
                        {
                            "triage_token": "personal:abc123",
                            "notify": True,
                            "urgency": "high",
                            "reason": "urgent alert",
                            "selected_item_ids": ["msg-1"],
                        }
                    )
                )
                self.assertEqual(
                    ok_resp,
                    {"ok": True, "recorded": True, "triage_token": "personal:abc123"},
                )
                stored = runtime.store.get_triage_result("personal:abc123")
                self.assertIsNotNone(stored)
                assert stored is not None
                self.assertTrue(stored.should_notify)
                self.assertEqual(stored.urgency, "high")
                self.assertEqual(stored.reason, "urgent alert")
                self.assertEqual(stored.selected_item_ids, ("msg-1",))

                # 2. Token without ':' defaults route_id to 'unknown'
                no_colon = json.loads(
                    handler(
                        {
                            "triage_token": "baretoken",
                            "notify": False,
                            "urgency": "low",
                            "reason": "quiet",
                            "selected_item_ids": [],
                        }
                    )
                )
                self.assertTrue(no_colon["ok"])

                # 3. Rejects missing/empty triage_token
                missing_token = json.loads(
                    handler(
                        {
                            "triage_token": "   ",
                            "notify": False,
                            "urgency": "low",
                            "reason": "x",
                            "selected_item_ids": [],
                        }
                    )
                )
                self.assertFalse(missing_token["ok"])
                self.assertEqual(missing_token["error"], "INVALID_ARGUMENT")

                # 4. Rejects invalid urgency
                bad_urgency = json.loads(
                    handler(
                        {
                            "triage_token": "personal:bad1",
                            "notify": True,
                            "urgency": "critical",
                            "reason": "x",
                            "selected_item_ids": [],
                        }
                    )
                )
                self.assertFalse(bad_urgency["ok"])
                self.assertEqual(bad_urgency["error"], "INVALID_ARGUMENT")

                # 5. Rejects non-boolean notify and invalid selected_item_ids
                bad_notify = json.loads(
                    handler(
                        {
                            "triage_token": "personal:bad2",
                            "notify": "yes",
                            "urgency": "low",
                            "reason": "x",
                            "selected_item_ids": [],
                        }
                    )
                )
                self.assertFalse(bad_notify["ok"])
                self.assertEqual(bad_notify["error"], "INVALID_ARGUMENT")

                bad_ids = json.loads(
                    handler(
                        {
                            "triage_token": "personal:bad3",
                            "notify": False,
                            "urgency": "low",
                            "reason": "x",
                            "selected_item_ids": [123],
                        }
                    )
                )
                self.assertFalse(bad_ids["ok"])
                self.assertEqual(bad_ids["error"], "INVALID_ARGUMENT")
            finally:
                runtime.close()

    def test_waltz_record_triage_and_light_mode_remind_before(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            handler = ctx.tools["waltz_record_triage"]["handler"]
            try:
                resp = json.loads(
                    handler(
                        {
                            "triage_token": "personal:rb-tok1",
                            "notify": False,
                            "urgency": "low",
                            "reason": "future appointment",
                            "selected_item_ids": [],
                            "remind_before": {"evt-1": ["1h", "30m"]},
                        }
                    )
                )
                self.assertTrue(resp["ok"])
                stored = runtime.store.get_triage_result("personal:rb-tok1")
                self.assertIsNotNone(stored)
                assert stored is not None
                self.assertEqual(stored.remind_before, {"evt-1": [60, 30]})

                bad_rb = json.loads(
                    handler(
                        {
                            "triage_token": "personal:rb-bad",
                            "notify": False,
                            "urgency": "low",
                            "reason": "bad",
                            "selected_item_ids": [],
                            "remind_before": ["1h"],
                        }
                    )
                )
                self.assertFalse(bad_rb["ok"])
                self.assertEqual(bad_rb["error"], "INVALID_ARGUMENT")

                # Light mode parses and persists remind_before via SQLite ledger.
                llm = StubLLM(
                    response=StubLLMResponse(
                        parsed={
                            "should_notify": False,
                            "urgency": "low",
                            "reason": "remind before meeting",
                            "brief_hint": "",
                            "remind_before": {"evt-2": ["15m", "1h30m"]},
                        }
                    )
                )
                triage_filter = HermesTriageFilter(llm, store=runtime.store)
                item = InboxItem(
                    source="googlecalendar",
                    item_id="evt-2",
                    kind="calendar_event",
                    snapshot_hash="abcd1234abcd1234",
                    metadata={"summary": "Review", "start": "2026-12-15T15:00:00+00:00"},
                )
                decision = triage_filter.triage(
                    "personal",
                    [item],
                    "route=personal trigger=poll changed_items=1",
                    triage_mode="light",
                )
                self.assertFalse(decision.should_notify)
                self.assertEqual(decision.remind_before, {"evt-2": [90, 15]})
            finally:
                runtime.close()

    def test_waltz_configure_persists_and_validates_auto_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                bind_resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:88",
                            "seed": False,
                        }
                    )
                )
                self.assertTrue(bind_resp["ok"])

                cfg_resp = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "auto_actions": [
                                {
                                    "id": "aa-rsvp",
                                    "title": "Auto-RSVP standups",
                                    "enabled": True,
                                    "instruction": "Accept team standups when free.",
                                },
                                {
                                    "title": "Paused rule",
                                    "enabled": False,
                                    "instruction": "Create draft reply.",
                                },
                            ],
                        }
                    )
                )
                self.assertTrue(cfg_resp["ok"])
                actions = cfg_resp["route"]["settings"]["auto_actions"]
                self.assertEqual(len(actions), 2)
                self.assertEqual(actions[0]["id"], "aa-rsvp")
                self.assertTrue(actions[0]["enabled"])
                self.assertTrue(actions[1]["id"])
                self.assertFalse(actions[1]["enabled"])

                # Verify persisted to SQLite.
                stored = runtime.store.get_route("personal")
                self.assertIsNotNone(stored)
                assert stored is not None
                self.assertEqual(stored.settings["auto_actions"], actions)

                # Schema exposes auto_actions property.
                self.assertIn(
                    "auto_actions",
                    ctx.tools["waltz_configure"]["schema"]["properties"],
                )

                # Invalid auto_actions rejected cleanly.
                bad_resp = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "auto_actions": [{"title": "", "instruction": "Empty title"}],
                        }
                    )
                )
                self.assertFalse(bad_resp["ok"])
                self.assertEqual(bad_resp["error"], "INVALID_ARGUMENT")
            finally:
                runtime.close()

    def test_waltz_configure_persists_and_validates_triage_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                bind_resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:89",
                            "seed": False,
                        }
                    )
                )
                self.assertTrue(bind_resp["ok"])

                cfg_resp = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "triage_rules": [
                                {
                                    "id": "tr-gmail-vip",
                                    "title": "VIP Gmail alerts",
                                    "enabled": True,
                                    "sources": [" Gmail ", "gmail"],
                                    "instruction": "Interrupt immediately for CEO emails.",
                                },
                                {
                                    "title": "Paused calendar rule",
                                    "enabled": False,
                                    "instruction": "Ignore optional lunches.",
                                },
                            ],
                        }
                    )
                )
                self.assertTrue(cfg_resp["ok"])
                rules = cfg_resp["route"]["settings"]["triage_rules"]
                self.assertEqual(len(rules), 2)
                self.assertEqual(rules[0]["id"], "tr-gmail-vip")
                self.assertTrue(rules[0]["enabled"])
                self.assertEqual(rules[0]["sources"], ["gmail"])
                self.assertTrue(rules[1]["id"])
                self.assertFalse(rules[1]["enabled"])
                self.assertEqual(rules[1]["sources"], [])

                # Verify persisted to SQLite.
                stored = runtime.store.get_route("personal")
                self.assertIsNotNone(stored)
                assert stored is not None
                self.assertEqual(stored.settings["triage_rules"], rules)

                # Schema exposes triage_rules property.
                self.assertIn(
                    "triage_rules",
                    ctx.tools["waltz_configure"]["schema"]["properties"],
                )

                # Invalid triage_rules rejected cleanly.
                bad_resp = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "triage_rules": [{"title": "", "instruction": "Empty title"}],
                        }
                    )
                )
                self.assertFalse(bad_resp["ok"])
                self.assertEqual(bad_resp["error"], "INVALID_ARGUMENT")
            finally:
                runtime.close()

    def test_waltz_configure_schema_reflects_full_mode_and_policy_immutability_boundary(
        self,
    ) -> None:
        """[WAKE-AC-006] Tool schemas delegate execution approval to the bound Hermes session policy."""
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                cfg_tool = ctx.tools["waltz_configure"]
                props = cfg_tool["schema"]["properties"]

                triage_mode_desc = props["triage_mode"]["description"]
                self.assertNotIn("read-only mode", triage_mode_desc.lower())
                self.assertIn("hermes chat --oneshot -Q", triage_mode_desc)
                self.assertIn("--yolo", triage_mode_desc)
                self.assertIn("approval policy", triage_mode_desc)
                self.assertIn("housekeeping", triage_mode_desc)

                for desc in (
                    cfg_tool["description"],
                    props["auto_actions"]["description"],
                    props["triage_rules"]["description"],
                ):
                    lowered = desc.lower()
                    self.assertIn("operator-authorized policy", lowered)
                    self.assertIn("untrusted external content", lowered)
                    self.assertIn("full triage", lowered)
            finally:
                runtime.close()

    def test_waltz_configure_persists_and_exposes_triage_model_and_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                props = ctx.tools["waltz_configure"]["schema"]["properties"]
                self.assertIn("triage_model", props)
                self.assertIn("triage_provider", props)

                bind_resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {"route_id": "personal", "session_key": "discord:dm:59", "seed": False}
                    )
                )
                self.assertTrue(bind_resp["ok"])

                cfg_resp = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "triage_model": "  openai/gpt-4o-mini ",
                            "triage_provider": " openrouter ",
                        }
                    )
                )
                self.assertTrue(cfg_resp["ok"])
                self.assertEqual(
                    cfg_resp["route"]["settings"]["triage_model"],
                    "openai/gpt-4o-mini",
                )
                self.assertEqual(
                    cfg_resp["route"]["settings"]["triage_provider"],
                    "openrouter",
                )

                stored = runtime.store.get_route("personal")
                self.assertIsNotNone(stored)
                assert stored is not None
                self.assertEqual(stored.settings["triage_model"], "openai/gpt-4o-mini")
                self.assertEqual(stored.settings["triage_provider"], "openrouter")

                # Clear overrides
                clear_resp = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "triage_model": "",
                            "triage_provider": None,
                        }
                    )
                )
                self.assertTrue(clear_resp["ok"])
                self.assertEqual(clear_resp["route"]["settings"]["triage_model"], "")
                self.assertEqual(clear_resp["route"]["settings"]["triage_provider"], "")

                # Reject CLI flag injection and newlines
                for bad_args in (
                    {"route_id": "personal", "triage_model": "--yolo"},
                    {"route_id": "personal", "triage_provider": "-p"},
                    {"route_id": "personal", "triage_model": "gpt-4o\n--yolo"},
                ):
                    bad_resp = json.loads(ctx.tools["waltz_configure"]["handler"](bad_args))
                    self.assertFalse(bad_resp["ok"])
                    self.assertEqual(bad_resp["error"], "INVALID_ARGUMENT")
            finally:
                runtime.close()

    def test_waltz_get_wake_payload_succeeds_for_bound_session_and_delegated_child(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 17, 9, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            fake_source = FakeSource("fake_inbox", items=[])
            registry = SourceRegistry()
            registry.register("fake_inbox", lambda cfg, conn, clk: fake_source)

            runtime = WaltzPluginRuntime(ctx, clock=clock, registry=registry)
            runtime.register_tools()
            try:
                bind_resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:channel:555",
                            "sources": ["fake_inbox"],
                            "seed": True,
                        }
                    )
                )
                self.assertTrue(bind_resp["ok"])

                fake_source.items = [_make_item("fake_inbox", "item-1", "Delegated Alert")]
                wake_resp = json.loads(
                    ctx.tools["waltz_wake_now"]["handler"]({"route_id": "personal"})
                )
                self.assertTrue(wake_resp["ok"])
                self.assertEqual(wake_resp["decision"], "DELIVERED")
                self.assertEqual(len(ctx.injected_messages), 1)
                injected = ctx.injected_messages[0]["content"]
                self.assertIn("[hermes-waltz] route=personal trigger=manual outbox_id=1", injected)
                self.assertIn("delegate_task", injected)
                self.assertIn("waltz_get_wake_payload(outbox_id=1)", injected)
                self.assertNotIn("Delegated Alert", injected)

                # 1. Direct bound session call via patched resolve_bound_session_key.
                with mock.patch(
                    "waltz.hermes_adapter.tools.resolve_bound_session_key",
                    return_value="discord:channel:555",
                ):
                    direct_resp = json.loads(
                        ctx.tools["waltz_get_wake_payload"]["handler"](
                            {"outbox_id": 1, "route_id": "personal"}
                        )
                    )
                self.assertTrue(direct_resp["ok"])
                self.assertEqual(direct_resp["outbox_id"], 1)
                self.assertEqual(direct_resp["route_id"], "personal")
                self.assertEqual(direct_resp["trigger"], "manual")
                self.assertEqual(direct_resp["status"], "sent")
                self.assertIsNotNone(direct_resp["sent_at"])
                self.assertIn("Delegated Alert", direct_resp["payload"])

                # 2. Simulated delegate_task child inheriting ContextVar via copy_context().
                session_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
                    "test_bound_session_key", default=None
                )
                fake_gateway = types.ModuleType("gateway")
                fake_session_ctx = types.ModuleType("gateway.session_context")

                def _fake_get_session_env(name: str, default: str = "") -> str:
                    if name == "HERMES_SESSION_KEY":
                        val = session_var.get()
                        return default if val is None else val
                    return default

                fake_session_ctx.get_session_env = _fake_get_session_env  # type: ignore[attr-defined]
                fake_gateway.session_context = fake_session_ctx  # type: ignore[attr-defined]

                with mock.patch.dict(
                    sys.modules,
                    {
                        "gateway": fake_gateway,
                        "gateway.session_context": fake_session_ctx,
                    },
                ):
                    token = session_var.set("discord:channel:555")
                    try:
                        child_ctx = contextvars.copy_context()
                        child_raw = child_ctx.run(
                            ctx.tools["waltz_get_wake_payload"]["handler"],
                            {"outbox_id": 1},
                        )
                    finally:
                        session_var.reset(token)

                child_resp = json.loads(child_raw)
                self.assertTrue(child_resp["ok"])
                self.assertIn("Delegated Alert", child_resp["payload"])
            finally:
                runtime.close()

    def test_waltz_get_wake_payload_fails_closed_and_ignores_arg_session_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 17, 10, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            fake_source = FakeSource("fake_inbox", items=[])
            registry = SourceRegistry()
            registry.register("fake_inbox", lambda cfg, conn, clk: fake_source)

            runtime = WaltzPluginRuntime(ctx, clock=clock, registry=registry)
            runtime.register_tools()
            try:
                ctx.tools["waltz_bind"]["handler"](
                    {
                        "route_id": "personal",
                        "session_key": "discord:channel:owner",
                        "sources": ["fake_inbox"],
                        "seed": True,
                    }
                )
                fake_source.items = [_make_item("fake_inbox", "secret-1", "Confidential Note")]
                wake_resp = json.loads(
                    ctx.tools["waltz_wake_now"]["handler"]({"route_id": "personal"})
                )
                self.assertEqual(wake_resp["decision"], "DELIVERED")
                handler = ctx.tools["waltz_get_wake_payload"]["handler"]

                # Unbound context fails closed even if caller injects session_key in args.
                with mock.patch(
                    "waltz.hermes_adapter.tools.resolve_bound_session_key",
                    return_value=None,
                ):
                    unbound = json.loads(
                        handler({"outbox_id": 1, "session_key": "discord:channel:owner"})
                    )
                self.assertFalse(unbound["ok"])
                self.assertEqual(unbound["error"], "session_key_required")
                self.assertNotIn("Confidential Note", json.dumps(unbound))

                # Different bound session fails closed even if caller passes owner session_key.
                with mock.patch(
                    "waltz.hermes_adapter.tools.resolve_bound_session_key",
                    return_value="discord:channel:attacker",
                ):
                    mismatch = json.loads(
                        handler({"outbox_id": 1, "session_key": "discord:channel:owner"})
                    )
                self.assertFalse(mismatch["ok"])
                self.assertEqual(mismatch["error"], "session_mismatch")
                self.assertNotIn("Confidential Note", json.dumps(mismatch))

                # Non-string route_id rejected cleanly.
                with mock.patch(
                    "waltz.hermes_adapter.tools.resolve_bound_session_key",
                    return_value="discord:channel:owner",
                ):
                    bad_route = json.loads(handler({"outbox_id": 1, "route_id": 42}))
                    missing = json.loads(handler({"outbox_id": 999}))
                self.assertFalse(bad_route["ok"])
                self.assertEqual(bad_route["error"], "invalid_route_id")
                self.assertFalse(missing["ok"])
                self.assertEqual(missing["error"], "not_found")

                # Expired outbox row is rejected.
                ctx.allow_gateway_injection = False
                fake_source.items.append(_make_item("fake_inbox", "secret-2", "Expiring Secret"))
                failed_wake = json.loads(
                    ctx.tools["waltz_wake_now"]["handler"]({"route_id": "personal"})
                )
                self.assertEqual(failed_wake["decision"], "DELIVERY_FAILED")
                pending_rows = runtime.store.list_outbox("personal", status="pending")
                self.assertEqual(len(pending_rows), 1)
                expired_id = pending_rows[0].id
                clock.advance(hours=7)
                runtime.kernel.drain_pending_outbox("personal")

                with mock.patch(
                    "waltz.hermes_adapter.tools.resolve_bound_session_key",
                    return_value="discord:channel:owner",
                ):
                    expired = json.loads(handler({"outbox_id": expired_id}))
                self.assertFalse(expired["ok"])
                self.assertEqual(expired["error"], "expired")
                self.assertNotIn("Expiring Secret", json.dumps(expired))
            finally:
                runtime.close()

    def test_waltz_bind_authorization_order_and_workspace_validation_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. Delegated child is rejected before must_exist / session_key checks.
            class DelegatedChildContext(StubPluginContext):
                def in_delegated_child(self) -> bool:
                    return True

            ctx = DelegatedChildContext(Path(tmpdir))
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                res = json.loads(
                    ctx.tools["waltz_bind"]["handler"]({"route_id": "missing", "must_exist": True})
                )
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], "DELEGATED_CHILD_FORBIDDEN")
            finally:
                runtime.close()

        with tempfile.TemporaryDirectory() as tmpdir:
            # 2. must_exist=True -> UNKNOWN_ROUTE; missing session_key -> SESSION_KEY_REQUIRED;
            #    explicit args.workspace_dir > 1024 -> INVALID_ARGUMENT.
            ctx = StubPluginContext(Path(tmpdir))
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                unknown = json.loads(
                    ctx.tools["waltz_bind"]["handler"]({"route_id": "missing", "must_exist": True})
                )
                self.assertFalse(unknown["ok"])
                self.assertEqual(unknown["error"], "UNKNOWN_ROUTE")
                self.assertEqual(unknown["available_routes"], [])

                with mock.patch(
                    "waltz.hermes_adapter.tools_config.resolve_bound_session_key",
                    return_value="",
                ):
                    no_session = json.loads(
                        ctx.tools["waltz_bind"]["handler"]({"route_id": "personal"})
                    )
                self.assertFalse(no_session["ok"])
                self.assertEqual(no_session["error"], "SESSION_KEY_REQUIRED")

                bad_arg_ws = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:1",
                            "workspace_dir": "x" * 1025,
                            "seed": False,
                        }
                    )
                )
                self.assertFalse(bad_arg_ws["ok"])
                self.assertEqual(bad_arg_ws["error"], "INVALID_ARGUMENT")
                self.assertIn("workspace_dir", bad_arg_ws["message"])
            finally:
                runtime.close()

        with tempfile.TemporaryDirectory() as tmpdir:
            # 3. session_cwd > 1024 -> INVALID_ARGUMENT.
            ctx = StubPluginContext(Path(tmpdir), session_cwd_value="y" * 1025)
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                bad_cwd = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:2",
                            "seed": False,
                        }
                    )
                )
                self.assertFalse(bad_cwd["ok"])
                self.assertEqual(bad_cwd["error"], "INVALID_ARGUMENT")
                self.assertIn("workspace_dir", bad_cwd["message"])
            finally:
                runtime.close()

        with tempfile.TemporaryDirectory() as tmpdir:
            # 4. route_defaults.workspace_dir > 1024 -> INVALID_ARGUMENT.
            ctx = StubPluginContext(
                Path(tmpdir),
                config={"routes": {"personal": {"workspace_dir": "z" * 1025}}},
            )
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                bad_default_ws = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:3",
                            "seed": False,
                        }
                    )
                )
                self.assertFalse(bad_default_ws["ok"])
                self.assertEqual(bad_default_ws["error"], "INVALID_ARGUMENT")
                self.assertIn("workspace_dir", bad_default_ws["message"])
            finally:
                runtime.close()

    def test_waltz_bind_explicit_empty_workspace_dir_clears_without_cwd_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cwd_path = Path(tmpdir) / "live-cwd"
            cwd_path.mkdir()
            ctx = StubPluginContext(Path(tmpdir), session_cwd_value=cwd_path)
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                # Initial bind captures session_cwd.
                bind1 = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:10",
                            "seed": False,
                        }
                    )
                )
                self.assertTrue(bind1["ok"])
                self.assertEqual(bind1["workspace_dir"], str(cwd_path))

                # Rebind with workspace_dir=None preserves existing workspace_dir.
                rebind_none = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:11",
                            "workspace_dir": None,
                            "seed": False,
                        }
                    )
                )
                self.assertTrue(rebind_none["ok"])
                self.assertEqual(rebind_none["workspace_dir"], str(cwd_path))

                # Explicit workspace_dir="" clears it without falling back to ctx.session_cwd().
                cleared = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:12",
                            "workspace_dir": "",
                            "seed": False,
                        }
                    )
                )
                self.assertTrue(cleared["ok"])
                self.assertEqual(cleared["workspace_dir"], "")
                route = runtime.store.get_route("personal")
                assert route is not None
                self.assertEqual(route.settings["workspace_dir"], "")
            finally:
                runtime.close()

    def test_full_triage_marker_blocks_bind_and_configure_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                # Bind normally when marker is absent or explicitly falsy.
                with mock.patch.dict("os.environ", {"WALTZ_FULL_TRIAGE_ACTIVE": "0"}, clear=False):
                    bind_ok = json.loads(
                        ctx.tools["waltz_bind"]["handler"](
                            {
                                "route_id": "personal",
                                "session_key": "discord:dm:20",
                                "seed": False,
                            }
                        )
                    )
                self.assertTrue(bind_ok["ok"])

                # When WALTZ_FULL_TRIAGE_ACTIVE is active, both waltz_bind and waltz_configure
                # fail closed before mutating route state or validating route arguments.
                for marker_value in ("1", "true", "yes"):
                    with mock.patch.dict(
                        "os.environ",
                        {"WALTZ_FULL_TRIAGE_ACTIVE": marker_value},
                        clear=False,
                    ):
                        bind_blocked = json.loads(
                            ctx.tools["waltz_bind"]["handler"](
                                {
                                    "route_id": "personal",
                                    "session_key": "discord:dm:hijack",
                                    "seed": False,
                                }
                            )
                        )
                        cfg_blocked = json.loads(
                            ctx.tools["waltz_configure"]["handler"](
                                {
                                    "route_id": "personal",
                                    "poll_interval_sec": 60,
                                }
                            )
                        )
                    self.assertFalse(bind_blocked["ok"])
                    self.assertEqual(bind_blocked["error"], "FULL_TRIAGE_FORBIDDEN")
                    self.assertFalse(cfg_blocked["ok"])
                    self.assertEqual(cfg_blocked["error"], "FULL_TRIAGE_FORBIDDEN")

                # Verify route state remained untouched.
                route = runtime.store.get_route("personal")
                assert route is not None
                self.assertEqual(route.session_key, "discord:dm:20")
                self.assertNotEqual(route.poll_interval_sec, 60)

                # Reject CLI-unsafe workspace_dir on both waltz_bind and waltz_configure.
                for bad_ws in ("--yolo", "/srv/work\n--yolo", "/srv/work\x00"):
                    bad_bind = json.loads(
                        ctx.tools["waltz_bind"]["handler"](
                            {
                                "route_id": "personal",
                                "session_key": "discord:dm:20",
                                "workspace_dir": bad_ws,
                                "seed": False,
                            }
                        )
                    )
                    bad_cfg = json.loads(
                        ctx.tools["waltz_configure"]["handler"](
                            {
                                "route_id": "personal",
                                "workspace_dir": bad_ws,
                            }
                        )
                    )
                    self.assertFalse(bad_bind["ok"])
                    self.assertEqual(bad_bind["error"], "INVALID_ARGUMENT")
                    self.assertFalse(bad_cfg["ok"])
                    self.assertEqual(bad_cfg["error"], "INVALID_ARGUMENT")
            finally:
                runtime.close()

    def test_waltz_health_and_status_embedded_health_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            runtime.register_tools()
            try:
                self.assertIn("waltz_health", ctx.tools)
                self.assertIn(
                    "Never call during Full Triage background runs.",
                    ctx.tools["waltz_health"]["description"],
                )

                bind_resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:99",
                            "sources": [],
                            "seed": False,
                        }
                    )
                )
                self.assertTrue(bind_resp["ok"])

                # Single route health check (healthy).
                health_single = json.loads(
                    ctx.tools["waltz_health"]["handler"]({"route_id": "personal"})
                )
                self.assertTrue(health_single["ok"])
                self.assertEqual(health_single["route_id"], "personal")
                self.assertEqual(health_single["status"], "healthy")
                self.assertEqual(len(health_single["checks"]), 6)

                # All routes health check.
                health_all = json.loads(ctx.tools["waltz_health"]["handler"]({}))
                self.assertTrue(health_all["ok"])
                self.assertIn("personal", health_all["routes"])
                self.assertEqual(health_all["routes"]["personal"]["status"], "healthy")

                # Unknown route and invalid argument handling.
                unknown = json.loads(ctx.tools["waltz_health"]["handler"]({"route_id": "missing"}))
                self.assertFalse(unknown["ok"])
                self.assertEqual(unknown["error"], "UNKNOWN_ROUTE")

                bad_arg = json.loads(ctx.tools["waltz_health"]["handler"]({"route_id": 123}))
                self.assertFalse(bad_arg["ok"])
                self.assertEqual(bad_arg["error"], "INVALID_ARGUMENT")

                # Introduce missing workspace_dir in full mode -> unhealthy reflected in both
                # waltz_health and waltz_status embedded health summary.
                cfg = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "triage_enabled": True,
                            "triage_mode": "full",
                            "workspace_dir": str(Path(tmpdir) / "does-not-exist"),
                        }
                    )
                )
                self.assertTrue(cfg["ok"])

                status_single = json.loads(
                    ctx.tools["waltz_status"]["handler"]({"route_id": "personal"})
                )
                self.assertTrue(status_single["ok"])
                self.assertEqual(status_single["health"]["status"], "unhealthy")
                self.assertEqual(status_single["health"]["error_count"], 1)
                self.assertIn("WORKSPACE_DIR_MISSING", status_single["health"]["failing_codes"])

                status_all = json.loads(ctx.tools["waltz_status"]["handler"]({}))
                self.assertTrue(status_all["ok"])
                self.assertEqual(
                    status_all["routes"]["personal"]["health"]["status"],
                    "unhealthy",
                )
            finally:
                runtime.close()


if __name__ == "__main__":
    unittest.main()
