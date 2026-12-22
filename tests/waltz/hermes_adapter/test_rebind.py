"""Offline unit tests for lossless route re-binding via waltz_bind and security boundaries."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from tests.waltz.hermes_adapter._fakes import (
    FakeClock,
    FakeSource,
    StubPluginContext,
    _make_item,
)
from waltz.hermes_adapter import WaltzPluginRuntime
from waltz.hermes_adapter.filter_port import _FULL_TRIAGE_PREAMBLE
from waltz.kernel.store import format_utc_timestamp
from waltz.sources.registry import SourceRegistry


class _SelectiveInjectContext(StubPluginContext):
    """StubPluginContext that accepts or rejects inject_message per session_key."""

    def __init__(
        self,
        data_dir: Path,
        *,
        allowed_sessions: set[str],
        config: dict[str, Any] | None = None,
        cwd: str = "",
        delegated_child: bool = False,
    ) -> None:
        super().__init__(data_dir, config=config, allow_gateway_injection=True)
        self.allowed_sessions = set(allowed_sessions)
        self.injected: list[tuple[str, str, str]] = []
        self._cwd = cwd
        self._delegated_child = delegated_child

    def session_cwd(self) -> str:
        return self._cwd

    def in_delegated_child(self) -> bool:
        return self._delegated_child

    def inject_message(self, content: str, *, role: str = "user", session_key: str = "") -> bool:
        self.injected.append((session_key, role, content))
        return session_key in self.allowed_sessions


class TestLosslessRebind(unittest.TestCase):
    def test_waltz_bind_rebind_preserves_settings_baseline_timers_and_skips_seed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 20, 8, 0, 0, tzinfo=UTC))
            # Static route_defaults intentionally differ from live SQLite config to verify
            # existing SQLite settings take precedence over route_defaults on re-bind.
            ctx = _SelectiveInjectContext(
                Path(tmpdir),
                allowed_sessions={"discord:old", "discord:new"},
                config={
                    "routes": {
                        "personal": {
                            "sources": ["googlecalendar"],
                            "poll_interval_sec": 999,
                            "daily_brief_time": "06:00",
                            "timezone": "UTC",
                        }
                    }
                },
                cwd="/tmp/initial-cwd",
            )
            fake_gmail = FakeSource("gmail", items=[_make_item("gmail", "m-1", "Old mail")])
            registry = SourceRegistry()
            registry.register("gmail", lambda *args, **kwargs: fake_gmail)
            registry.register(
                "googlecalendar", lambda *args, **kwargs: FakeSource("googlecalendar", items=[])
            )

            runtime = WaltzPluginRuntime(ctx, registry=registry, clock=clock)
            runtime.register_tools()
            try:
                # 1. Initial bind (new route -> seed defaults to True).
                bind1 = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:old",
                            "sources": ["gmail"],
                            "poll_interval_sec": 300,
                            "daily_brief_time": "08:30",
                            "timezone": "Asia/Seoul",
                            "workspace_dir": "/workspace/custom",
                        }
                    )
                )
                self.assertTrue(bind1["ok"])
                self.assertFalse(bind1["rebound"])
                self.assertTrue(bind1["seeded"])
                self.assertEqual(bind1["wake"]["decision"], "SEEDED")

                # Customize rules, source_configs, and add a follow-up timer.
                cfg_resp = json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {
                            "route_id": "personal",
                            "source_configs": {"gmail": {"query": "is:unread label:vip"}},
                            "triage_rules": [
                                {"title": "VIP", "instruction": "Always notify VIP mail"}
                            ],
                            "auto_actions": [
                                {"title": "Archive", "instruction": "Archive receipts"}
                            ],
                        }
                    )
                )
                self.assertTrue(cfg_resp["ok"])

                timer_resp = json.loads(
                    ctx.tools["waltz_followup"]["handler"](
                        {"route_id": "personal", "title": "Check reply", "delay": "2h"}
                    )
                )
                self.assertTrue(timer_resp["ok"])
                original_meta = runtime.store.get_route_meta("personal")
                assert original_meta is not None
                original_seeded_at = original_meta["seeded_at"]

                # Add a new unread item before re-bind; because re-bind must NOT re-seed by default,
                # this item must remain unseen until the next real wake.
                fake_gmail.items.append(_make_item("gmail", "m-2", "New unread alert"))
                ctx._cwd = "/tmp/different-chat-cwd"
                clock.advance(minutes=10)

                # 2. Re-bind to a new session with must_exist=True (omitting seed & settings).
                rebind = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:new",
                            "must_exist": True,
                        }
                    )
                )
                self.assertTrue(rebind["ok"])
                self.assertTrue(rebind["rebound"])
                self.assertTrue(rebind["session_key_changed"])
                self.assertEqual(rebind["previous_session_key"], "discord:old")
                self.assertEqual(rebind["session_key"], "discord:new")
                self.assertFalse(rebind["seeded"])
                self.assertEqual(rebind["wake"]["decision"], "BOUND")

                # Verify all settings, workspace_dir, rules, baseline, and timers were preserved.
                status = runtime.kernel.route_status("personal")
                route_meta = status["route"]
                self.assertEqual(route_meta["session_key"], "discord:new")
                self.assertEqual(route_meta["sources"], ["gmail"])
                self.assertEqual(route_meta["poll_interval_sec"], 300)
                self.assertEqual(route_meta["daily_brief_time"], "08:30")
                self.assertEqual(route_meta["timezone"], "Asia/Seoul")
                self.assertEqual(route_meta["seeded_at"], original_seeded_at)
                self.assertEqual(route_meta["settings"]["workspace_dir"], "/workspace/custom")
                self.assertEqual(
                    route_meta["settings"]["source_configs"]["gmail"]["query"],
                    "is:unread label:vip",
                )
                self.assertEqual(len(route_meta["settings"]["triage_rules"]), 1)
                self.assertEqual(len(route_meta["settings"]["auto_actions"]), 1)
                self.assertEqual(len(status["active_timers"]), 1)
                # Only m-1 was seeded; m-2 was NOT swallowed by a re-seed.
                self.assertEqual(status["tracked_events_count"], 1)
            finally:
                runtime.close()

    def test_must_exist_fails_closed_for_unknown_route(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = _SelectiveInjectContext(Path(tmpdir), allowed_sessions={"discord:1"})
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {"route_id": "personal", "session_key": "discord:1", "seed": False}
                    )
                )
                resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {"route_id": "persnoal", "session_key": "discord:2", "must_exist": True}
                    )
                )
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["error"], "UNKNOWN_ROUTE")
                self.assertEqual(resp["available_routes"], ["personal"])
                self.assertIsNone(runtime.store.get_route("persnoal"))
            finally:
                runtime.close()

    def test_rebind_drains_pending_outbox_and_clears_unreachable_warning(self) -> None:
        """[BIND-AC-003] Lossless re-bind drains pending outbox and clears delivery health warning."""
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
            # Old session fails; new session succeeds.
            ctx = _SelectiveInjectContext(Path(tmpdir), allowed_sessions={"telegram:new"})
            fake_gmail = FakeSource("gmail", items=[_make_item("gmail", "m-alert", "Urgent")])
            registry = SourceRegistry()
            registry.register("gmail", lambda *args, **kwargs: fake_gmail)

            runtime = WaltzPluginRuntime(ctx, registry=registry, clock=clock)
            runtime.register_tools()
            try:
                json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "telegram:dead",
                            "sources": ["gmail"],
                            "seed": False,
                        }
                    )
                )
                json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {"route_id": "personal", "triage_enabled": False}
                    )
                )

                # Fail 3 times -> unreachable warning active, pending outbox in backoff.
                r1 = runtime.kernel.wake_route("personal", trigger="poll")
                self.assertEqual(r1.decision, "DELIVERY_FAILED")
                clock.advance(seconds=60)
                runtime.kernel.drain_pending_outbox("personal")
                clock.advance(seconds=120)
                runtime.kernel.drain_pending_outbox("personal")

                health_before = runtime.kernel.route_status("personal")["delivery_health"]
                self.assertEqual(health_before["status"], "unreachable")
                self.assertTrue(health_before["warning"])
                self.assertEqual(health_before["pending_outbox_count"], 1)

                # Re-bind to telegram:new (still inside backoff window!) -> drains immediately & clears!
                clock.advance(seconds=10)
                rebind = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "telegram:new",
                            "must_exist": True,
                        }
                    )
                )
                self.assertTrue(rebind["ok"])
                self.assertEqual(rebind["delivery_health"]["status"], "healthy")
                self.assertFalse(rebind["delivery_health"]["warning"])
                self.assertEqual(rebind["delivery_health"]["pending_outbox_count"], 0)
                # Confirm the last inject_message targeted telegram:new.
                self.assertEqual(ctx.injected[-1][0], "telegram:new")
            finally:
                runtime.close()

    def test_rebind_with_expired_outbox_sets_awaiting_verification_until_delivery_succeeds(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
            ctx = _SelectiveInjectContext(Path(tmpdir), allowed_sessions={"slack:new"})
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            runtime.register_tools()
            try:
                json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {"route_id": "work", "session_key": "slack:dead", "seed": False}
                    )
                )
                # Enqueue an outbox row that is already past TTL when re-bind runs.
                runtime.store.enqueue_outbox(
                    "work",
                    digest_hash="expired-hash",
                    summary="old",
                    payload_data={"trigger": "poll"},
                    now_iso=format_utc_timestamp(clock.now_utc()),
                    expires_at=format_utc_timestamp(clock.now_utc() + timedelta(hours=1)),
                    items=[],
                    timer_ids=[],
                )
                clock.advance(hours=2)

                # Re-bind expires stale outbox first, stamps rebound_at, leaves awaiting_verification=True.
                rebind = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {"route_id": "work", "session_key": "slack:new", "must_exist": True}
                    )
                )
                self.assertTrue(rebind["ok"])
                health = rebind["delivery_health"]
                self.assertEqual(health["status"], "unreachable")
                self.assertTrue(health["warning"])
                self.assertTrue(health["awaiting_verification"])
                self.assertEqual(health["expired_outbox_count"], 1)

                # One successful manual wake on the new channel clears the warning automatically.
                wake = runtime.kernel.wake_route("work", trigger="manual", force_brief=True)
                self.assertEqual(wake.decision, "DELIVERED")
                cleared = runtime.kernel.route_status("work")["delivery_health"]
                self.assertEqual(cleared["status"], "healthy")
                self.assertFalse(cleared["warning"])
                self.assertFalse(cleared["awaiting_verification"])
            finally:
                runtime.close()

    def test_same_session_rebind_drains_pending_outbox_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
            ctx = _SelectiveInjectContext(Path(tmpdir), allowed_sessions=set())
            fake_gmail = FakeSource("gmail", items=[_make_item("gmail", "m-local", "Local alert")])
            registry = SourceRegistry()
            registry.register("gmail", lambda *args, **kwargs: fake_gmail)

            runtime = WaltzPluginRuntime(ctx, registry=registry, clock=clock)
            runtime.register_tools()
            try:
                json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "local:session-1",
                            "sources": ["gmail"],
                            "seed": False,
                        }
                    )
                )
                json.loads(
                    ctx.tools["waltz_configure"]["handler"](
                        {"route_id": "personal", "triage_enabled": False}
                    )
                )
                r1 = runtime.kernel.wake_route("personal", trigger="poll")
                self.assertEqual(r1.decision, "DELIVERY_FAILED")

                # Local session is reopened (same session_key now accepts delivery).
                ctx.allowed_sessions.add("local:session-1")
                clock.advance(seconds=5)  # still inside 60s backoff
                rebind = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "local:session-1",
                            "must_exist": True,
                        }
                    )
                )
                self.assertTrue(rebind["ok"])
                self.assertFalse(rebind["session_key_changed"])
                self.assertEqual(rebind["delivery_health"]["status"], "healthy")
                self.assertEqual(rebind["delivery_health"]["pending_outbox_count"], 0)
            finally:
                runtime.close()

    def test_delegated_child_cannot_call_waltz_bind_and_full_triage_blocks_bind(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = _SelectiveInjectContext(
                Path(tmpdir),
                allowed_sessions={"discord:1"},
                delegated_child=True,
            )
            runtime = WaltzPluginRuntime(ctx)
            runtime.register_tools()
            try:
                resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {"route_id": "personal", "session_key": "discord:attacker"}
                    )
                )
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["error"], "DELEGATED_CHILD_FORBIDDEN")
                self.assertIsNone(runtime.store.get_route("personal"))
            finally:
                runtime.close()

        self.assertIn("waltz_bind", _FULL_TRIAGE_PREAMBLE)
        self.assertIn("POLICY IMMUTABILITY BOUNDARY", _FULL_TRIAGE_PREAMBLE)

    def test_rebind_preserves_unavailable_sources_falsy_settings_and_records_outbox_expired(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
            ctx = _SelectiveInjectContext(
                Path(tmpdir),
                allowed_sessions={"discord:new"},
                config={
                    "routes": {
                        "legacy": {
                            "sources": ["gmail"],
                            "poll_interval_sec": 600,
                            "daily_brief_time": "08:00",
                        }
                    }
                },
            )
            registry = SourceRegistry()
            registry.register("gmail", lambda *args, **kwargs: FakeSource("gmail", items=[]))
            runtime = WaltzPluginRuntime(ctx, registry=registry, clock=clock)
            runtime.register_tools()
            try:
                # Seed a route directly with an unavailable source and falsy poll_interval_sec=0.
                from waltz.kernel.models import RouteConfig

                runtime.store.upsert_route(
                    RouteConfig(
                        route_id="legacy",
                        session_key="discord:dead",
                        sources=("gmail", "removed_legacy_source"),
                        poll_interval_sec=0,
                        daily_brief_time=None,
                        timezone="UTC",
                        settings={"workspace_dir": "/keep/me"},
                    ),
                    format_utc_timestamp(clock.now_utc()),
                )
                # Enqueue an expired outbox row and a live pending outbox row with TTL.
                runtime.store.enqueue_outbox(
                    "legacy",
                    digest_hash="h-expired",
                    summary="expired",
                    payload_data={"trigger": "poll"},
                    now_iso=format_utc_timestamp(clock.now_utc()),
                    expires_at=format_utc_timestamp(clock.now_utc() + timedelta(minutes=30)),
                    items=[],
                    timer_ids=[],
                )
                live_expires = format_utc_timestamp(clock.now_utc() + timedelta(hours=6))
                live_rec = runtime.store.enqueue_outbox(
                    "legacy",
                    digest_hash="h-live",
                    summary="live",
                    payload_data={"trigger": "poll"},
                    now_iso=format_utc_timestamp(clock.now_utc()),
                    expires_at=live_expires,
                    items=[],
                    timer_ids=[],
                )
                assert live_rec is not None
                runtime.store.mark_outbox_retry(
                    "legacy",
                    live_rec.id,
                    next_retry_at=format_utc_timestamp(clock.now_utc() + timedelta(hours=2)),
                    last_error="old dead",
                    now_iso=format_utc_timestamp(clock.now_utc()),
                )

                # Reset backoff directly check: preserves expires_at and clears next_retry_at/attempts.
                updated_rows = runtime.store.reset_pending_outbox_backoff(
                    "legacy", format_utc_timestamp(clock.now_utc())
                )
                self.assertEqual(updated_rows, 2)
                refreshed_live = runtime.store.get_outbox_by_id(live_rec.id)
                assert refreshed_live is not None
                self.assertIsNone(refreshed_live.next_retry_at)
                self.assertEqual(refreshed_live.attempts, 0)
                self.assertEqual(refreshed_live.expires_at, live_expires)

                clock.advance(hours=1)
                # Re-bind omitting sources (and passing workspace_dir=None) -> preserves unavailable source & falsy settings.
                rebind = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "legacy",
                            "session_key": "discord:new",
                            "workspace_dir": None,
                            "must_exist": True,
                        }
                    )
                )
                self.assertTrue(rebind["ok"])
                self.assertEqual(rebind["sources"], ["gmail", "removed_legacy_source"])
                self.assertEqual(rebind["poll_interval_sec"], 0)
                self.assertIsNone(rebind["daily_brief_time"])
                self.assertEqual(rebind["workspace_dir"], "/keep/me")
                # Expired row produced an OUTBOX_EXPIRED run, and live row delivered -> healthy.
                runs, _ = runtime.store.list_runs("legacy")
                decisions = {run["decision"] for run in runs}
                self.assertIn("OUTBOX_EXPIRED", decisions)
                self.assertIn("DELIVERED", decisions)
                self.assertEqual(rebind["delivery_health"]["status"], "healthy")
            finally:
                runtime.close()


if __name__ == "__main__":
    unittest.main()
