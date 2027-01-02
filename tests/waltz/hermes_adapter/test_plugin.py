"""Offline unit tests for waltz.hermes_adapter and root plugin entrypoint."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import sys
import tempfile
import time
import types
import unittest
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

from dashboard.plugin_api import WaltzDashboardService
from tests.waltz.hermes_adapter._fakes import (
    FakeClock,
    FakeSource,
    StubLLM,
    StubLLMResponse,
    StubPluginContext,
    _make_item,
)
from waltz.hermes_adapter import (
    WaltzPluginRuntime,
    register,
)
from waltz.hermes_adapter.redaction import sanitize_error_detail
from waltz.kernel.models import InboxItem, RouteConfig, compute_snapshot_hash
from waltz.kernel.store import WaltzStore
from waltz.sources.connector_port import ConnectorPort
from waltz.sources.registry import SourceRegistry


class TestWaltzPluginEndToEnd(unittest.TestCase):
    def test_register_reexport_and_cleanup(self) -> None:
        root_init = Path(__file__).resolve().parents[3] / "__init__.py"
        spec = importlib.util.spec_from_file_location("hermes_waltz_root_plugin", root_init)
        assert spec is not None and spec.loader is not None
        root_plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(root_plugin)
        self.assertIs(root_plugin.register, register)
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            runtime = register(ctx)
            self.assertIsInstance(runtime, WaltzPluginRuntime)
            self.assertEqual(
                set(ctx.tools.keys()),
                {
                    "waltz_bind",
                    "waltz_status",
                    "waltz_followup",
                    "waltz_wake_now",
                    "waltz_configure",
                    "waltz_record_triage",
                    "waltz_get_wake_payload",
                    "waltz_list_inbox",
                    "waltz_preview_triage",
                    "waltz_health",
                    "waltz_explain_item",
                },
            )
            for tool in ctx.tools.values():
                self.assertEqual(tool["toolset"], "waltz")
            self.assertTrue((Path(tmpdir) / "waltz.db").exists())
            self.assertEqual(len(ctx.unload_callbacks), 1)

            ctx.trigger_unload()
            self.assertTrue(runtime._stopped)

    def test_root_init_bootstraps_sys_path_when_repo_root_absent(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        root_init = repo_root / "__init__.py"
        filtered_path = [entry for entry in sys.path if Path(entry or ".").resolve() != repo_root]
        with (
            mock.patch.object(sys, "path", filtered_path),
            mock.patch.dict(sys.modules),
        ):
            for mod_name in [
                name for name in sys.modules if name == "waltz" or name.startswith("waltz.")
            ]:
                sys.modules.pop(mod_name, None)
            spec = importlib.util.spec_from_file_location("hermes_waltz_isolated_plugin", root_init)
            assert spec is not None and spec.loader is not None
            root_plugin = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(root_plugin)
            self.assertIn(str(repo_root), sys.path)
            self.assertTrue(callable(root_plugin.register))

    def test_async_scheduler_spawns_and_cancels_on_unload(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                ctx = StubPluginContext(
                    Path(tmpdir),
                    config={"tick_interval_sec": 60.0},
                )
                runtime = register(ctx)
                self.assertEqual(len(ctx.spawned_tasks), 1)
                task = ctx.spawned_tasks[0]
                self.assertEqual(task.get_name(), "waltz-scheduler")
                await asyncio.sleep(0)
                ctx.trigger_unload()
                await asyncio.gather(task, return_exceptions=True)
                self.assertTrue(task.done())
                self.assertTrue(runtime._stopped)

        asyncio.run(_run())

    def test_thread_scheduler_fallback_runs_due_wake_and_stops_on_close(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(
                Path(tmpdir),
                config={"tick_interval_sec": 0.05},
                allow_gateway_injection=True,
            )
            runtime = register(ctx)
            thread = runtime._scheduler_thread
            try:
                self.assertEqual(ctx.spawned_tasks, [])
                self.assertIsNotNone(thread)
                assert thread is not None
                self.assertTrue(thread.is_alive())
                self.assertTrue(thread.daemon)
                self.assertEqual(thread.name, "waltz-scheduler")

                bind_resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {"route_id": "personal", "session_key": "discord:dm:42", "seed": False}
                    )
                )
                self.assertTrue(bind_resp["ok"])

                fu_resp = json.loads(
                    ctx.tools["waltz_followup"]["handler"](
                        {
                            "route_id": "personal",
                            "title": "Thread fallback reminder",
                            "delay_minutes": 0,
                        }
                    )
                )
                self.assertTrue(fu_resp["ok"])

                fu_delay_resp = json.loads(
                    ctx.tools["waltz_followup"]["handler"](
                        {
                            "route_id": "personal",
                            "title": "Human delay reminder",
                            "delay": "1h30m",
                        }
                    )
                )
                self.assertTrue(fu_delay_resp["ok"])
                self.assertIn("timer_id", fu_delay_resp)

                fu_bad_delay = json.loads(
                    ctx.tools["waltz_followup"]["handler"](
                        {
                            "route_id": "personal",
                            "title": "Invalid delay reminder",
                            "delay": "not-a-duration",
                        }
                    )
                )
                self.assertFalse(fu_bad_delay["ok"])
                self.assertEqual(fu_bad_delay["error"], "INVALID_ARGUMENT")

                deadline = time.monotonic() + 2.0
                while not ctx.injected_messages and time.monotonic() < deadline:
                    time.sleep(0.02)

                self.assertGreaterEqual(len(ctx.injected_messages), 1)
                self.assertEqual(ctx.injected_messages[0]["session_key"], "discord:dm:42")
                injected_content = ctx.injected_messages[0]["content"]
                self.assertIn(
                    "[hermes-waltz] route=personal trigger=followup outbox_id=", injected_content
                )
                self.assertIn("waltz_get_wake_payload(outbox_id=", injected_content)
                self.assertNotIn("Thread fallback reminder", injected_content)
                match = re.search(r"\boutbox_id=(\d+)\b", injected_content)
                self.assertIsNotNone(match)
                assert match is not None
                with mock.patch(
                    "waltz.hermes_adapter.tools.resolve_bound_session_key",
                    return_value="discord:dm:42",
                ):
                    fetched = json.loads(
                        ctx.tools["waltz_get_wake_payload"]["handler"](
                            {"outbox_id": int(match.group(1))}
                        )
                    )
                self.assertTrue(fetched["ok"])
                self.assertIn("Thread fallback reminder", fetched["payload"])
            finally:
                ctx.trigger_unload()

            self.assertTrue(runtime._stopped)
            self.assertIsNone(runtime._scheduler_thread)
            assert thread is not None
            self.assertFalse(thread.is_alive())

    def test_bind_seed_status_followup_and_wake_now_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 14, 9, 0, tzinfo=UTC))
            llm = StubLLM(
                StubLLMResponse(
                    parsed={
                        "should_notify": True,
                        "urgency": "high",
                        "reason": "urgent_email",
                        "brief_hint": "Flight gate changed",
                    }
                )
            )
            ctx = StubPluginContext(
                Path(tmpdir),
                config={
                    "routes": {
                        "personal": {
                            "sources": ["fake_inbox"],
                            "poll_interval_sec": 300,
                            "daily_brief_time": "08:00",
                            "timezone": "UTC",
                        }
                    }
                },
                llm=llm,
                allow_gateway_injection=True,
            )
            fake_source = FakeSource(
                "fake_inbox",
                items=[_make_item("fake_inbox", "old-1", "Pre-existing email")],
            )
            registry = SourceRegistry()

            def _build_fake(
                cfg: dict[str, Any],
                connector: ConnectorPort | None,
                src_clock: Any,
            ) -> FakeSource:
                del cfg, connector, src_clock
                return fake_source

            registry.register("fake_inbox", _build_fake)
            runtime = WaltzPluginRuntime(ctx, clock=clock, registry=registry)
            runtime.register_tools()
            ctx.on_unload(runtime.close)

            try:
                # 1. Bind with baseline seed: no delivery spam, records existing item
                bind_resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {"route_id": "personal", "session_key": "discord:dm:42"}
                    )
                )
                self.assertTrue(bind_resp["ok"])
                self.assertEqual(bind_resp["wake"]["decision"], "SEEDED")
                self.assertEqual(bind_resp["sources"], ["fake_inbox"])
                self.assertEqual(ctx.injected_messages, [])

                # 2. Immediate wake with unchanged inbox -> SILENT, zero LLM & delivery calls
                wake1 = json.loads(ctx.tools["waltz_wake_now"]["handler"]({"route_id": "personal"}))
                self.assertTrue(wake1["ok"])
                self.assertEqual(wake1["decision"], "SILENT")
                self.assertEqual(len(llm.calls), 0)
                self.assertEqual(len(ctx.injected_messages), 0)

                # 3. New inbox item arrives while gateway injection is disabled -> DELIVERY_FAILED
                fake_source.items.append(_make_item("fake_inbox", "new-1", "Gate changed to B12"))
                ctx.allow_gateway_injection = False
                wake2 = json.loads(ctx.tools["waltz_wake_now"]["handler"]({"route_id": "personal"}))
                self.assertTrue(wake2["ok"])
                self.assertEqual(wake2["decision"], "DELIVERY_FAILED")
                self.assertFalse(wake2["delivered"])
                self.assertEqual(len(llm.calls), 1)

                # 4. Re-enable gateway injection -> uncommitted item retries and delivers
                ctx.allow_gateway_injection = True
                wake3 = json.loads(ctx.tools["waltz_wake_now"]["handler"]({"route_id": "personal"}))
                self.assertTrue(wake3["ok"])
                self.assertEqual(wake3["decision"], "DELIVERED")
                self.assertTrue(wake3["delivered"])

                # 5. Repeat wake settles back to SILENT
                wake4 = json.loads(ctx.tools["waltz_wake_now"]["handler"]({"route_id": "personal"}))
                self.assertEqual(wake4["decision"], "SILENT")

                # 6. Schedule 1-shot follow-up via waltz_followup and verify via waltz_status
                fu_resp = json.loads(
                    ctx.tools["waltz_followup"]["handler"](
                        {
                            "route_id": "personal",
                            "title": "Confirm flight boarding",
                            "delay_minutes": 30,
                        }
                    )
                )
                self.assertTrue(fu_resp["ok"])
                self.assertEqual(fu_resp["route_id"], "personal")
                self.assertEqual(fu_resp["title"], "Confirm flight boarding")
                self.assertEqual(fu_resp["due_at"], "2026-12-14T09:30:00+00:00")

                status_one = json.loads(
                    ctx.tools["waltz_status"]["handler"]({"route_id": "personal"})
                )
                self.assertTrue(status_one["ok"])
                self.assertEqual(len(status_one["active_timers"]), 1)
                self.assertEqual(status_one["tracked_events_count"], 2)
                self.assertGreaterEqual(len(status_one["recent_runs"]), 4)
                self.assertEqual(status_one["source_errors"], [])

                status_all = json.loads(ctx.tools["waltz_status"]["handler"]({}))
                self.assertTrue(status_all["ok"])
                self.assertIn("personal", status_all["routes"])

                # 7. Advance clock past follow-up due_at -> fires without calling LLM triage
                llm_calls_before = len(llm.calls)
                clock.advance(minutes=31)
                wake5 = json.loads(ctx.tools["waltz_wake_now"]["handler"]({"route_id": "personal"}))
                self.assertEqual(wake5["decision"], "DELIVERED")
                self.assertEqual(wake5["due_timers"], 1)
                self.assertEqual(len(llm.calls), llm_calls_before)
            finally:
                ctx.trigger_unload()

    def test_bind_resolves_bound_session_key_lazily(self) -> None:
        fake_gateway: Any = types.ModuleType("gateway")
        fake_session_ctx: Any = types.ModuleType("gateway.session_context")
        fake_session_ctx.get_session_env = lambda name, default="": (
            "telegram:chat:999" if name == "HERMES_SESSION_KEY" else default
        )
        fake_gateway.session_context = fake_session_ctx

        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            register(ctx)
            try:
                with mock.patch.dict(
                    sys.modules,
                    {
                        "gateway": fake_gateway,
                        "gateway.session_context": fake_session_ctx,
                    },
                ):
                    resp = json.loads(
                        ctx.tools["waltz_bind"]["handler"]({"route_id": "work", "seed": False})
                    )
                self.assertTrue(resp["ok"])
                self.assertEqual(resp["session_key"], "telegram:chat:999")
                self.assertEqual(resp["wake"]["decision"], "BOUND")
            finally:
                ctx.trigger_unload()

    def test_bind_uses_config_schema_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(
                Path(tmpdir),
                config={
                    "default_poll_interval_sec": 900,
                    "default_timezone": "Asia/Tokyo",
                },
            )
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {"route_id": "personal", "session_key": "discord:dm:1", "seed": False}
                    )
                )
                self.assertTrue(resp["ok"])
                self.assertEqual(resp["poll_interval_sec"], 900)
                self.assertEqual(resp["timezone"], "Asia/Tokyo")
                stored = runtime.store.get_route("personal")
                self.assertIsNotNone(stored)
                assert stored is not None
                self.assertEqual(stored.poll_interval_sec, 900)
                self.assertEqual(stored.timezone, "Asia/Tokyo")
            finally:
                runtime.close()

    def test_dynamic_source_refresh_on_scheduler_tick_and_wake_now(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 14, 9, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)

            source_a = FakeSource("source_a", items=[_make_item("source_a", "a1", "Alpha")])
            source_b = FakeSource("source_b", items=[_make_item("source_b", "b1", "Beta")])
            registry = SourceRegistry()
            registry.register("source_a", lambda _cfg, _conn, _clk: source_a)
            registry.register("source_b", lambda _cfg, _conn, _clk: source_b)

            runtime = WaltzPluginRuntime(ctx, clock=clock, registry=registry)
            runtime.register_tools()
            try:
                bind_resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:99",
                            "sources": ["source_a"],
                            "poll_interval_sec": 60,
                            "seed": True,
                        }
                    )
                )
                self.assertTrue(bind_resp["ok"])
                self.assertEqual(runtime._configured_source_names["personal"], ("source_a",))

                # Simulate an external Dashboard SQLite edit adding source_b.
                runtime.store.upsert_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:dm:99",
                        sources=("source_a", "source_b"),
                        poll_interval_sec=60,
                    ),
                    "2026-12-14T09:00:30+00:00",
                )

                clock.advance(seconds=65)
                results = runtime.run_scheduler_tick_sync()
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0].decision, "DELIVERED")
                self.assertEqual(results[0].changed_events, 1)
                self.assertEqual(
                    runtime._configured_source_names["personal"],
                    ("source_a", "source_b"),
                )

                # Simulate another external edit removing source_a before waltz_wake_now.
                source_a.items.append(_make_item("source_a", "a2", "Should not be polled"))
                runtime.store.upsert_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:dm:99",
                        sources=("source_b",),
                        poll_interval_sec=60,
                    ),
                    "2026-12-14T09:02:00+00:00",
                )
                wake_resp = json.loads(
                    ctx.tools["waltz_wake_now"]["handler"]({"route_id": "personal"})
                )
                self.assertTrue(wake_resp["ok"])
                self.assertEqual(wake_resp["decision"], "SILENT")
                self.assertEqual(runtime._configured_source_names["personal"], ("source_b",))
            finally:
                runtime.close()

    def test_waltz_followup_tool_links_inbox_item_and_warns_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 19, 9, 0, tzinfo=UTC))
            gmail_src = FakeSource(
                "gmail",
                items=[_make_item("gmail", "m-linked", "Vendor quote")],
            )
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            registry = SourceRegistry()
            registry.register("gmail", lambda _cfg, _conn, _clk: gmail_src)
            runtime = WaltzPluginRuntime(ctx, clock=clock, registry=registry)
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

                # Valid link -> snapshot attached, no warning
                linked_resp = json.loads(
                    ctx.tools["waltz_followup"]["handler"](
                        {
                            "route_id": "personal",
                            "title": "Follow up on vendor quote",
                            "delay": "1h",
                            "source": "gmail",
                            "item_id": "m-linked",
                        }
                    )
                )
                self.assertTrue(linked_resp["ok"])
                self.assertEqual(linked_resp["item_source"], "gmail")
                self.assertEqual(linked_resp["item_id"], "m-linked")
                self.assertTrue(linked_resp["item_snapshot"]["found"])
                self.assertEqual(
                    linked_resp["item_snapshot"]["metadata"]["title"],
                    "Vendor quote",
                )
                self.assertNotIn("warning", linked_resp)

                # Missing item -> reference-only + warning
                missing_resp = json.loads(
                    ctx.tools["waltz_followup"]["handler"](
                        {
                            "route_id": "personal",
                            "title": "Check missing item",
                            "delay": "2h",
                            "source": "gmail",
                            "item_id": "m-absent",
                        }
                    )
                )
                self.assertTrue(missing_resp["ok"])
                self.assertEqual(missing_resp["item_source"], "gmail")
                self.assertEqual(missing_resp["item_id"], "m-absent")
                self.assertFalse(missing_resp["item_snapshot"]["found"])
                self.assertIn("warning", missing_resp)

                # Partial link -> INVALID_ARGUMENT
                bad_resp = json.loads(
                    ctx.tools["waltz_followup"]["handler"](
                        {
                            "route_id": "personal",
                            "title": "Broken link",
                            "delay": "30m",
                            "source": "gmail",
                        }
                    )
                )
                self.assertFalse(bad_resp["ok"])
                self.assertEqual(bad_resp["error"], "INVALID_ARGUMENT")

                # waltz_status exposes item columns on active_timers
                status = json.loads(ctx.tools["waltz_status"]["handler"]({"route_id": "personal"}))
                self.assertTrue(status["ok"])
                self.assertEqual(len(status["active_timers"]), 2)
                self.assertEqual(status["active_timers"][0]["item_source"], "gmail")
                self.assertEqual(status["active_timers"][0]["item_id"], "m-linked")
                self.assertTrue(status["active_timers"][0]["item_snapshot"]["found"])
            finally:
                runtime.close()


class TestPluginRuntimeWiring(unittest.TestCase):
    def test_register_calls_register_skill_when_available(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            runtime = register(ctx)
            try:
                self.assertIn("operator", ctx.skills)
                skill_entry = ctx.skills["operator"]
                self.assertTrue(skill_entry["path"].is_file())
                self.assertEqual(skill_entry["path"].name, "SKILL.md")
                self.assertTrue(skill_entry["description"])
            finally:
                runtime.close()

    def test_runtime_passes_source_configs_and_consumes_pending_manual_wake(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 14, 17, 0, 0, tzinfo=UTC))  # 02:00 JST
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            built_configs: list[tuple[str, dict[str, Any]]] = []
            items_by_source: dict[str, list[InboxItem]] = {"gmail": [], "googlecalendar": []}

            class RecordingSource:
                def __init__(self, name: str) -> None:
                    self.name = name

                def poll(self) -> tuple[list[InboxItem], str | None]:
                    return list(items_by_source.get(self.name, [])), None

            registry = SourceRegistry(register_builtins=False)

            def _make_factory(src_name: str) -> Callable[..., Any]:
                def _factory(
                    cfg: dict[str, Any],
                    connector: ConnectorPort | None,
                    src_clock: Any,
                ) -> RecordingSource:
                    del connector, src_clock
                    built_configs.append((src_name, dict(cfg)))
                    return RecordingSource(src_name)

                return _factory

            registry.register("gmail", _make_factory("gmail"))
            registry.register("googlecalendar", _make_factory("googlecalendar"))

            runtime = WaltzPluginRuntime(ctx, clock=clock, registry=registry)
            try:
                runtime.store.upsert_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="telegram:dm:1",
                        sources=("gmail", "googlecalendar"),
                        poll_interval_sec=600,
                        timezone="Asia/Tokyo",
                        settings={
                            "source_configs": {
                                "gmail": {"query": "from:boss@acme.com", "max_results": 5},
                                "googlecalendar": {
                                    "calendar_id": "work",
                                    "lookahead_hours": 12,
                                },
                            },
                            "quiet_hours": {"enabled": True, "start": "23:00", "end": "07:00"},
                            "triage_enabled": False,
                            "triage_instructions": "Be concise.",
                        },
                    ),
                    "2026-12-14T16:00:00+00:00",
                )
                runtime.store.mark_seeded("personal", "2026-12-14T16:00:00+00:00")

                # During quiet hours (02:00 JST), normal tick does not poll.
                self.assertEqual(runtime.run_scheduler_tick_sync(), [])

                # Queue a manual wake and add a new item -> tick consumes flag and delivers!
                items_by_source["gmail"] = [
                    InboxItem(
                        source="gmail",
                        item_id="msg-manual",
                        kind="email",
                        snapshot_hash=compute_snapshot_hash({"id": "msg-manual"}),
                        metadata={"subject": "Manual check"},
                    )
                ]
                self.assertTrue(runtime.store.request_manual_wake("personal"))
                results = runtime.run_scheduler_tick_sync()
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0].trigger, "manual")
                self.assertEqual(results[0].decision, "DELIVERED")
                self.assertFalse(runtime.store.consume_manual_wake("personal"))

                # Verify source_configs were passed to SourceRegistry.
                self.assertIn(
                    (
                        "gmail",
                        {
                            "query": "from:boss@acme.com",
                            "max_results": 5,
                            "max_snippet_length": 400,
                        },
                    ),
                    built_configs,
                )
                self.assertIn(
                    (
                        "googlecalendar",
                        {
                            "calendar_id": "work",
                            "lookahead_hours": 12,
                            "max_snippet_length": 400,
                        },
                    ),
                    built_configs,
                )

                # Updating source_configs in SQLite triggers a refresh on next wake.
                built_configs.clear()
                runtime.store.upsert_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="telegram:dm:1",
                        sources=("gmail", "googlecalendar"),
                        poll_interval_sec=600,
                        timezone="Asia/Tokyo",
                        settings={
                            "source_configs": {
                                "gmail": {"query": "label:vip", "max_results": 20},
                                "googlecalendar": {
                                    "calendar_id": "primary",
                                    "lookahead_hours": 24,
                                },
                            },
                        },
                    ),
                    "2026-12-14T17:05:00+00:00",
                )
                runtime.handle_wake_now({"route_id": "personal"})
                self.assertIn(
                    ("gmail", {"query": "label:vip", "max_results": 20, "max_snippet_length": 400}),
                    built_configs,
                )
                self.assertIn(
                    (
                        "googlecalendar",
                        {
                            "calendar_id": "primary",
                            "lookahead_hours": 24,
                            "max_snippet_length": 400,
                        },
                    ),
                    built_configs,
                )
            finally:
                runtime.close()

    def test_persisted_retired_source_is_skipped_and_pruned_on_configure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            db_path = Path(tmpdir) / "waltz.db"

            # Seed a legacy DB row containing a retired built-in source ("weather").
            with WaltzStore(db_path) as store:
                store.upsert_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="telegram:dm:1",
                        sources=("gmail", "weather"),
                        poll_interval_sec=600,
                        timezone="UTC",
                        settings={
                            "source_configs": {
                                "gmail": {"query": "is:unread"},
                                "weather": {"latitude": 37.5665, "longitude": 126.978},
                            },
                            "triage_enabled": False,
                        },
                    ),
                    "2026-12-14T08:00:00+00:00",
                )
                store.mark_seeded("personal", "2026-12-14T08:00:00+00:00")

            polled: list[str] = []

            class StubSource:
                def __init__(self, name: str) -> None:
                    self.name = name

                def poll(self) -> tuple[list[InboxItem], str | None]:
                    polled.append(self.name)
                    return [], None

            registry = SourceRegistry(register_builtins=False)
            registry.register("gmail", lambda cfg, conn, clk: StubSource("gmail"))

            runtime = WaltzPluginRuntime(ctx, clock=clock, registry=registry)
            try:
                # Startup restores the valid sibling ("gmail") while skipping retired "weather".
                self.assertEqual(runtime._configured_source_names.get("personal"), ("gmail",))
                runtime.handle_wake_now({"route_id": "personal"})
                self.assertEqual(polled, ["gmail"])

                # Updating via waltz_configure prunes stale "weather" from source_configs.
                res = json.loads(
                    runtime.handle_configure(
                        {
                            "route_id": "personal",
                            "sources": ["gmail"],
                            "source_configs": {"gmail": {"max_results": 15}},
                        }
                    )
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["route"]["sources"], ["gmail"])
                self.assertEqual(
                    res["route"]["settings"]["source_configs"],
                    {"gmail": {"query": "is:unread", "max_results": 15}},
                )
            finally:
                runtime.close()

    def test_plugin_yaml_declares_llm_override_capabilities(self) -> None:
        plugin_yaml_text = (Path(__file__).resolve().parents[3] / "plugin.yaml").read_text(
            encoding="utf-8"
        )
        match = re.search(
            r"^capabilities:\s*\n((?:[ \t]+-[ \t]+.+\n?)+)",
            plugin_yaml_text,
            flags=re.MULTILINE,
        )
        self.assertIsNotNone(match, "plugin.yaml must declare a capabilities list")
        capabilities = [
            line.strip().lstrip("-").strip() for line in match.group(1).splitlines() if line.strip()
        ]
        self.assertIn("llm.model_override", capabilities)
        self.assertIn("llm.provider_override", capabilities)


class _ToolAdapterFakeClock:
    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or datetime(2026, 12, 19, 10, 0, 0, tzinfo=UTC)

    def now_utc(self) -> datetime:
        return self._now


class FakeState:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = str(data_dir)


class FakeCtx:
    def __init__(
        self,
        data_dir: Path,
        owner_home: Path,
        *,
        call_mcp_fn: Any = None,
        dispatch_tool_fn: Any = None,
    ) -> None:
        self.state = FakeState(data_dir)
        self._owner_home = owner_home
        self._call_mcp_fn = call_mcp_fn
        self._dispatch_tool_fn = dispatch_tool_fn
        self.injected: list[dict[str, Any]] = []
        self.llm = None

    def get_config(self, key: str, default: Any = None) -> Any:
        if key == "owner_home":
            return str(self._owner_home)
        return default

    def call_mcp(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        if self._call_mcp_fn is None:
            raise PermissionError(f"Server {server!r} not in mcp_allowlist")
        return self._call_mcp_fn(server, tool, arguments or {}, timeout)

    def dispatch_tool(self, tool: str, arguments: dict[str, Any]) -> Any:
        if self._dispatch_tool_fn is None:
            raise RuntimeError(f"Unknown tool {tool}")
        return self._dispatch_tool_fn(tool, arguments)

    def inject_message(self, content: str, role: str = "user", **kwargs: Any) -> bool:
        self.injected.append({"content": content, "role": role, **kwargs})
        return True


class FakeConnector:
    def __init__(self, messages: list[dict[str, Any]] | None = None) -> None:
        self.messages = messages or []

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        del tool_name, arguments, call_id
        return {"response": {"successful": True, "data": {"messages": list(self.messages)}}}


class TestRuntimeAndDashboardM3Wiring(unittest.TestCase):
    def test_configure_seed_poll_revoke_and_sibling_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            owner_home = Path(tmp) / "home"
            data_dir = owner_home / "plugin-data" / "hermes-waltz"
            data_dir.mkdir(parents=True)

            allow_github = True
            mcp_items = [
                {
                    "id": "notif-1",
                    "subject": {"title": "Initial PR"},
                    "updated_at": "2026-12-19T10:05:00Z",
                    "repository": {"full_name": "org/repo"},
                }
            ]

            def fake_call_mcp(
                server: str,
                tool: str,
                arguments: dict[str, Any],
                timeout: float,
            ) -> dict[str, Any]:
                del tool, arguments, timeout
                if not allow_github or server != "github":
                    raise PermissionError(f"Server {server!r} not in mcp_allowlist")
                return {"ok": True, "result": json.dumps(mcp_items)}

            def fake_dispatch_tool(tool: str, arguments: dict[str, Any]) -> str:
                del tool, arguments
                return json.dumps(
                    {
                        "items": [
                            {
                                "id": "t1",
                                "title": "Plugin task",
                                "updated": "2026-12-19T10:05:00Z",
                            }
                        ]
                    }
                )

            ctx = FakeCtx(
                data_dir,
                owner_home,
                call_mcp_fn=fake_call_mcp,
                dispatch_tool_fn=fake_dispatch_tool,
            )
            connector = FakeConnector(
                messages=[
                    {
                        "messageId": "m1",
                        "subject": "Hello",
                        "messageTimestamp": "2026-12-19T09:00:00Z",
                    }
                ]
            )
            runtime = WaltzPluginRuntime(
                ctx,
                clock=_ToolAdapterFakeClock(),
                connector=connector,
            )
            try:
                bind_res = json.loads(
                    runtime.handle_bind(
                        {
                            "route_id": "personal",
                            "session_key": "discord:123",
                            "sources": ["gmail"],
                            "seed": True,
                        }
                    )
                )
                self.assertTrue(bind_res["ok"])

                # Reject unsafe MCP tool via waltz_configure.
                bad_cfg = json.loads(
                    runtime.handle_configure(
                        {
                            "route_id": "personal",
                            "custom_sources": [
                                {
                                    "name": "bad",
                                    "kind": "mcp",
                                    "server": "github",
                                    "tool": "mark_all_notifications_read",
                                }
                            ],
                        }
                    )
                )
                self.assertFalse(bad_cfg["ok"])

                # Configure valid MCP and plugin custom sources via waltz_configure.
                ok_cfg = json.loads(
                    runtime.handle_configure(
                        {
                            "route_id": "personal",
                            "triage_enabled": False,
                            "custom_sources": [
                                {
                                    "name": "github_notifications",
                                    "kind": "mcp",
                                    "server": "github",
                                    "tool": "list_notifications",
                                    "id_field": "id",
                                    "title_field": "subject.title",
                                    "timestamp_field": "updated_at",
                                    "snippet_field": "repository.full_name",
                                },
                                {
                                    "name": "custom_tasks",
                                    "kind": "plugin",
                                    "tool": "custom_list_tasks",
                                },
                            ],
                        }
                    )
                )
                self.assertTrue(ok_cfg["ok"])

                # First non-seed wake detects new MCP + plugin items.
                wake1 = json.loads(runtime.handle_wake_now({"route_id": "personal"}))
                self.assertTrue(wake1["ok"])
                self.assertEqual(wake1["decision"], "DELIVERED")
                self.assertEqual(wake1["changed_events"], 2)

                # Unchanged poll stays silent.
                wake2 = json.loads(runtime.handle_wake_now({"route_id": "personal"}))
                self.assertEqual(wake2["decision"], "SILENT")

                # Revoke github from mcp_allowlist without restarting runtime.
                allow_github = False
                connector.messages.append(
                    {
                        "messageId": "m2",
                        "subject": "New Gmail",
                        "messageTimestamp": "2026-12-19T10:10:00Z",
                    }
                )
                wake3 = json.loads(runtime.handle_wake_now({"route_id": "personal"}))
                self.assertEqual(wake3["decision"], "DELIVERED")
                # Sibling Gmail still delivered despite revoked MCP source error.
                self.assertEqual(wake3["changed_events"], 1)
                errors_by_source = {
                    entry["source"]: entry["error"] for entry in wake3["source_errors"]
                }
                self.assertIn("github_notifications", errors_by_source)
                self.assertIn("POLICY_DENIED", errors_by_source["github_notifications"])

                # Dashboard API shares the same save-time validation.
                svc = WaltzDashboardService(db_path=runtime.db_path)
                with self.assertRaises(ValueError):
                    svc.update_route(
                        "personal",
                        {
                            "custom_sources": [
                                {
                                    "name": "bad_plugin",
                                    "kind": "plugin",
                                    "tool": "mcp_github_list_notifications",
                                }
                            ]
                        },
                    )
                dash_ok = svc.update_route(
                    "personal",
                    {
                        "custom_sources": [
                            {
                                "name": "github_notifications",
                                "kind": "mcp",
                                "server": "github",
                                "tool": "list_notifications",
                            }
                        ]
                    },
                )
                self.assertTrue(dash_ok["ok"])
            finally:
                runtime.close()

    def test_builtin_phone_calendar_works_while_custom_plugin_rejects_mobile_calendar_events(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            owner_home = Path(tmp) / "home"
            data_dir = owner_home / "plugin-data" / "hermes-waltz"
            data_dir.mkdir(parents=True)

            def fake_dispatch(tool: str, arguments: dict[str, Any]) -> str:
                del arguments
                if tool == "mobile_calendar_events":
                    return json.dumps(
                        {
                            "status": "succeeded",
                            "result": {
                                "status": "succeeded",
                                "data": {
                                    "events": [
                                        {
                                            "id": "ev-1",
                                            "summary": "Dentist",
                                            "start": "2026-12-19T12:00:00Z",
                                        }
                                    ]
                                },
                            },
                        }
                    )
                return json.dumps({"items": []})

            ctx = FakeCtx(data_dir, owner_home, dispatch_tool_fn=fake_dispatch)
            runtime = WaltzPluginRuntime(
                ctx, clock=_ToolAdapterFakeClock(), connector=FakeConnector()
            )
            try:
                bind_res = json.loads(
                    runtime.handle_bind(
                        {
                            "route_id": "personal",
                            "session_key": "discord:123",
                            "sources": ["phone_calendar"],
                            "seed": True,
                        }
                    )
                )
                self.assertTrue(bind_res["ok"])
                self.assertEqual(bind_res["wake"]["source_errors"], [])

                bad_custom = json.loads(
                    runtime.handle_configure(
                        {
                            "route_id": "personal",
                            "custom_sources": [
                                {
                                    "name": "sneaky_cal",
                                    "kind": "plugin",
                                    "tool": "mobile_calendar_events",
                                }
                            ],
                        }
                    )
                )
                self.assertFalse(bad_custom["ok"])
            finally:
                runtime.close()

    def test_sanitize_error_detail_redacts_github_pat(self) -> None:
        out = sanitize_error_detail("token=github_pat_11AA22BB33CC44DD55EE")
        self.assertEqual(out, "token=[REDACTED]")


if __name__ == "__main__":
    unittest.main()
