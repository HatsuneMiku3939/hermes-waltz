"""Acceptance Test 4: Synthetic inbox seed/wake/silence and durable timer across runtime reopen.

Exercises the real ``WaltzPluginRuntime``, ``WaltzKernel``, ``WaltzScheduler``, SQLite WAL
``WaltzStore``, ``HermesTriageFilter`` (with deterministic local ``complete_structured``
substitution only so this gate runs fast and deterministically without re-running Ollama),
and ``HermesDeliveryAdapter`` connected to the real upstream Hermes v1.0.4 ``GatewayRunner``,
``SessionAuthority``, and recording ``DiscordAdapter`` fixture.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from compat.harness import (
    CompatConfig,
    EvidenceRecorder,
    create_isolated_profile,
    reset_hermes_inprocess_state,
)
from compat.test_03_gateway_injection import (
    _plugin_admission_rows,
    _setup_gateway,
    _wait_until,
)
from waltz.hermes_adapter.plugin import WaltzPluginRuntime
from waltz.kernel.models import InboxItem, compute_snapshot_hash
from waltz.sources.registry import SourceRegistry


class _FakeClock:
    """Deterministic UTC clock for scheduler and timer progression."""

    def __init__(self, initial: datetime) -> None:
        self._now = initial

    def now_utc(self) -> datetime:
        return self._now

    def advance(self, **kwargs: Any) -> datetime:
        self._now = self._now + timedelta(**kwargs)
        return self._now


class _SyntheticInboxSource:
    """Mutable in-memory SourceAdapter simulating an external inbox feed."""

    name = "synthetic_inbox"

    def __init__(self, items: list[InboxItem]) -> None:
        self.items: list[InboxItem] = list(items)
        self.poll_calls = 0

    def poll(self) -> tuple[list[InboxItem], str | None]:
        self.poll_calls += 1
        return list(self.items), None


_WAKE_POINTER_RE = re.compile(
    r"^\[hermes-waltz\] route=(?P<route>\S+) trigger=(?P<trigger>\S+) outbox_id=(?P<outbox_id>\d+)"
)


def _match_wake_pointer(turn: str, *, route_id: str, trigger: str) -> int | None:
    """Return outbox_id if ``turn`` is a two-step wake pointer for ``(route_id, trigger)``."""
    match = _WAKE_POINTER_RE.match(turn)
    if match is None:
        return None
    if match.group("route") != route_id or match.group("trigger") != trigger:
        return None
    outbox_id = int(match.group("outbox_id"))
    if f"waltz_get_wake_payload(outbox_id={outbox_id})" not in turn:
        return None
    return outbox_id


@pytest.mark.asyncio
async def test_04_synthetic_inbox_seed_wake_silence_and_timer_reopen(
    compat_config: CompatConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[TMR-AC-002] Seed silently, wake once on change, stay SILENT with zero extra triage, and survive reopen."""
    profile = create_isolated_profile(
        tmp_path / "wake-silence-timers",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
        allow_gateway_injection=True,
    )
    monkeypatch.chdir(profile.home_dir)
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

    import hermes_cli.plugins as plugins_mod
    from gateway.platforms.event import MessageEvent
    from gateway.session_context import clear_session_vars, set_session_vars

    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager = plugins_mod.get_plugin_manager()
    manifest = manager._plugins["hermes-waltz"].manifest
    # Stop the auto-loaded plugin's background scheduler thread so deterministic clock ticks
    # are driven solely by the test runtime instances against the same isolated data_dir.
    manager.unload("hermes-waltz")

    runner = None
    runtime1: WaltzPluginRuntime | None = None
    runtime2: WaltzPluginRuntime | None = None

    try:
        (
            runner,
            adapter,
            authority,
            executed_turns,
            sent_messages,
            dispatch_results,
        ) = await _setup_gateway(monkeypatch, allowed_user_id="42")
        source = adapter.build_source(chat_id="42", chat_type="dm", user_id="42")
        session_key = runner.session_store._generate_session_key(source)

        # Establish a real human turn so SessionAuthority permits plugin FIFO admissions.
        await adapter.handle_message(
            MessageEvent(text="human baseline", source=source, message_id="human-t04-1")
        )
        await _wait_until(
            lambda: "human baseline" in executed_turns,
            timeout=10.0,
            what="human baseline turn execution",
        )
        session_entry = runner.session_store.lookup_by_session_key(session_key)
        assert session_entry is not None
        owner_id = authority.logical_owner(session_entry.session_id)
        live = authority.sessions[owner_id]
        await _wait_until(
            lambda: live.task is not None and live.task.done(),
            timeout=10.0,
            what="human baseline session drain",
        )
        await _wait_until(
            lambda: any("human baseline" in msg["content"] for msg in sent_messages),
            timeout=10.0,
            what="human baseline egress",
        )
        sent_after_human = len(sent_messages)

        ctx = plugins_mod.PluginContext(manifest, manager)

        # Substitute only the external LLM response boundary on the real ctx.llm object.
        triage_calls: list[dict[str, Any]] = []

        def _counting_complete_structured(**kwargs: Any) -> Any:
            triage_calls.append(dict(kwargs))
            payload = {
                "should_notify": True,
                "urgency": "high",
                "reason": "Urgent synthetic gate change",
                "brief_hint": "Alert user about gate B12 change",
                "selected_item_ids": ["evt-change-2"],
            }
            return SimpleNamespace(parsed=payload, text=json.dumps(payload))

        monkeypatch.setattr(ctx.llm, "complete_structured", _counting_complete_structured)

        clock = _FakeClock(datetime(2026, 12, 17, 1, 0, 0, tzinfo=UTC))
        seed_meta = {
            "title": "Weekly cafeteria menu",
            "snippet": "Routine historical item present at bind time.",
            "timestamp": "2026-12-17T00:30:00Z",
        }
        synthetic_source = _SyntheticInboxSource(
            [
                InboxItem(
                    source="synthetic_inbox",
                    item_id="evt-seed-1",
                    kind="message",
                    snapshot_hash=compute_snapshot_hash(seed_meta),
                    metadata=seed_meta,
                )
            ]
        )

        registry = SourceRegistry()
        registry.register("synthetic_inbox", lambda cfg, conn, clk: synthetic_source)

        runtime1 = WaltzPluginRuntime(ctx, clock=clock, registry=registry)
        db_path = runtime1.db_path

        # 1. Initial bind with seed=True: records baseline silently with zero triage/delivery.
        bind_resp = json.loads(
            runtime1.handle_bind(
                {
                    "route_id": "personal",
                    "session_key": session_key,
                    "sources": ["synthetic_inbox"],
                    "poll_interval_sec": 300,
                    "daily_brief_time": None,
                    "seed": True,
                }
            )
        )
        assert bind_resp["ok"] is True
        assert bind_resp["wake"]["decision"] == "SEEDED"
        assert bind_resp["wake"]["delivered"] is False
        assert len(triage_calls) == 0, "Initial seed must not call triage LLM"
        assert len(sent_messages) == sent_after_human

        # 2. Mutate synthetic inbox -> exactly one wake delivered via real Hermes gateway FIFO.
        change_meta = {
            "title": "Flight OZ102 gate changed to B12",
            "snippet": "Boarding moved to Gate B12; starts in 20 minutes.",
            "timestamp": "2026-12-17T01:05:00Z",
        }
        synthetic_source.items.append(
            InboxItem(
                source="synthetic_inbox",
                item_id="evt-change-2",
                kind="message",
                snapshot_hash=compute_snapshot_hash(change_meta),
                metadata=change_meta,
            )
        )
        clock.advance(minutes=6)
        change_results = await runtime1.run_scheduler_tick()
        assert len(change_results) == 1
        change_wake = change_results[0]
        assert change_wake.decision == "DELIVERED"
        assert change_wake.changed_events == 1
        assert change_wake.delivered is True
        assert len(triage_calls) == 1, "Changed inbox should invoke triage exactly once"

        await _wait_until(
            lambda: len(sent_messages) > sent_after_human,
            timeout=10.0,
            what="gateway egress after synthetic inbox change wake",
        )
        await _wait_until(
            lambda: live.task is not None and live.task.done(),
            timeout=10.0,
            what="gateway drain after synthetic inbox change wake",
        )
        wake_turns = [
            (t, oid)
            for t in executed_turns
            if (oid := _match_wake_pointer(t, route_id="personal", trigger="poll")) is not None
        ]
        assert len(wake_turns) == 1, (
            f"Expected one two-step wake pointer turn for gate change, got: {executed_turns}"
        )
        wake_turn_text, change_outbox_id = wake_turns[0]
        tokens = set_session_vars(session_key=session_key, cwd=str(profile.home_dir))
        try:
            change_payload_resp = json.loads(
                runtime1.handle_get_wake_payload({"outbox_id": change_outbox_id})
            )
        finally:
            clear_session_vars(tokens)
        assert change_payload_resp["ok"] is True, change_payload_resp
        assert "Flight OZ102 gate changed to B12" in change_payload_resp["payload"], (
            change_payload_resp
        )
        assert _plugin_admission_rows(authority, owner_id, wake_turn_text), (
            "Synthetic change wake must be durably admitted in SessionAuthority FIFO"
        )
        sent_after_change = len(sent_messages)

        # 3. Unchanged inbox on next poll -> SILENT, zero additional model calls, zero delivery.
        clock.advance(minutes=6)
        quiet_results = await runtime1.run_scheduler_tick()
        assert len(quiet_results) == 1
        quiet_wake = quiet_results[0]
        assert quiet_wake.decision == "SILENT"
        assert quiet_wake.changed_events == 0
        assert quiet_wake.delivered is False
        assert len(triage_calls) == 1, (
            f"Unchanged poll must not invoke triage again (calls={len(triage_calls)})"
        )
        await asyncio.sleep(0.15)
        assert len(sent_messages) == sent_after_change

        # 4. Schedule durable one-shot follow-up timer, close runtime1, reopen runtime2.
        followup_title = "Confirm Gate B12 boarding pass"
        followup_resp = json.loads(
            runtime1.handle_followup(
                {
                    "route_id": "personal",
                    "title": followup_title,
                    "delay": "15m",
                }
            )
        )
        assert followup_resp["ok"] is True
        timer_id = followup_resp["timer_id"]

        # Advance 5 minutes (still before due_at): timer must not fire early.
        clock.advance(minutes=5)
        pre_due_results = await runtime1.run_scheduler_tick()
        assert all(r.decision == "SILENT" for r in pre_due_results)
        assert len(sent_messages) == sent_after_change

        # Close runtime1 completely and reopen a brand-new WaltzPluginRuntime on the same SQLite DB.
        runtime1.close()
        runtime1 = None

        ctx2 = plugins_mod.PluginContext(manifest, manager)
        monkeypatch.setattr(ctx2.llm, "complete_structured", _counting_complete_structured)
        runtime2 = WaltzPluginRuntime(ctx2, clock=clock, registry=registry)
        assert runtime2.db_path == db_path

        status_after_reopen = json.loads(runtime2.handle_status({"route_id": "personal"}))
        assert status_after_reopen["ok"] is True
        active_timer_ids = [t["id"] for t in status_after_reopen["active_timers"]]
        assert timer_id in active_timer_ids, (
            f"Follow-up timer {timer_id} did not persist across runtime reopen: {status_after_reopen}"
        )

        # Advance past due_at (+11 minutes -> 16m total after scheduling) -> fires ONCE.
        clock.advance(minutes=11)
        timer_results = await runtime2.run_scheduler_tick()
        assert len(timer_results) == 1
        timer_wake = timer_results[0]
        assert timer_wake.decision == "DELIVERED"
        assert timer_wake.due_timers == 1
        assert timer_wake.delivered is True
        assert len(triage_calls) == 1, "Due follow-up timer must not invoke inbox triage LLM"

        await _wait_until(
            lambda: len(sent_messages) > sent_after_change,
            timeout=10.0,
            what="gateway egress after persisted follow-up timer wake",
        )
        await _wait_until(
            lambda: live.task is not None and live.task.done(),
            timeout=10.0,
            what="gateway drain after persisted follow-up timer wake",
        )
        timer_turns = [
            (t, oid)
            for t in executed_turns
            if (oid := _match_wake_pointer(t, route_id="personal", trigger="followup")) is not None
        ]
        assert len(timer_turns) == 1, (
            f"Expected single two-step follow-up pointer turn, got: {executed_turns}"
        )
        timer_turn_text, timer_outbox_id = timer_turns[0]
        tokens = set_session_vars(session_key=session_key, cwd=str(profile.home_dir))
        try:
            timer_payload_resp = json.loads(
                runtime2.handle_get_wake_payload({"outbox_id": timer_outbox_id})
            )
        finally:
            clear_session_vars(tokens)
        assert timer_payload_resp["ok"] is True, timer_payload_resp
        assert followup_title in timer_payload_resp["payload"], timer_payload_resp
        assert _plugin_admission_rows(authority, owner_id, timer_turn_text), (
            "Persisted timer wake must be durably admitted in SessionAuthority FIFO"
        )
        sent_after_timer = len(sent_messages)

        # 5. Subsequent tick after timer fired -> single delivery (no duplicate wake).
        clock.advance(minutes=6)
        post_timer_results = await runtime2.run_scheduler_tick()
        assert all(r.decision == "SILENT" and r.due_timers == 0 for r in post_timer_results)
        assert len(triage_calls) == 1
        await asyncio.sleep(0.15)
        assert len(sent_messages) == sent_after_timer
        assert (
            len(
                [
                    t
                    for t in executed_turns
                    if _match_wake_pointer(t, route_id="personal", trigger="followup") is not None
                ]
            )
            == 1
        )

        evidence_recorder.record(
            "test_04_wake_silence_timers",
            {
                "db_path": str(db_path),
                "session_key": session_key,
                "seed_decision": bind_resp["wake"]["decision"],
                "change_decision": change_wake.decision,
                "quiet_decision": quiet_wake.decision,
                "total_triage_calls": len(triage_calls),
                "timer_id": timer_id,
                "timer_persisted_across_reopen": True,
                "timer_delivery_count": len(timer_turns),
                "gateway_dispatch_count": len(dispatch_results),
                "gateway_egress_after_human": len(sent_messages) - sent_after_human,
            },
        )
    finally:
        if runtime1 is not None:
            runtime1.close()
        if runtime2 is not None:
            runtime2.close()
        if runner is not None:
            runner._clear_plugin_message_injector()
            runner._running = False
        manager.unload(None)


def test_04_scheduler_tick_honors_hermes_pause_estop(
    compat_config: CompatConfig,
    tmp_path: Path,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Scheduler tick holds new work while Hermes ESTOP is engaged (v1.1.0+) and gracefully falls back on v1.0.8."""
    profile = create_isolated_profile(
        tmp_path / "estop-pause",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
        connectors_enabled=False,
    )
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

    import hermes_cli.plugins as plugins_mod

    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager = plugins_mod.get_plugin_manager()
    manifest = manager._plugins["hermes-waltz"].manifest
    manager.unload("hermes-waltz")

    try:
        from agent.estop import check_paused as _check_paused  # noqa: F401

        has_estop = True
    except ImportError:
        has_estop = False

    poll_count = 0

    class _CountingSource:
        name = "estop_src"

        def poll(self) -> tuple[list[InboxItem], str | None]:
            nonlocal poll_count
            poll_count += 1
            return [], None

    registry = SourceRegistry()
    registry.register("estop_src", lambda _cfg, _conn, _clk: _CountingSource())
    clock = _FakeClock(datetime(2026, 12, 26, 9, 0, tzinfo=UTC))
    ctx = plugins_mod.PluginContext(manifest, manager)
    runtime = WaltzPluginRuntime(
        ctx,
        clock=clock,
        registry=registry,
    )
    estop_path = profile.hermes_home / "ESTOP"
    try:
        runtime.handle_bind(
            {
                "route_id": "personal",
                "session_key": "discord:dm:estop",
                "sources": ["estop_src"],
                "poll_interval_sec": 60,
                "seed": True,
            }
        )
        poll_count = 0
        runtime.store.request_manual_wake("personal")

        estop_path.write_text('{"reason": "compat-test"}\n', encoding="utf-8")
        paused_results = runtime.run_scheduler_tick_sync()

        if has_estop:
            assert paused_results == []
            assert poll_count == 0
            # Queued manual wake must stay preserved while paused, then execute after resume.
            estop_path.unlink()
            resumed_results = runtime.run_scheduler_tick_sync()
            assert len(resumed_results) == 1
            assert resumed_results[0].trigger == "manual"
            assert poll_count == 1
        else:
            # Hermes < 1.1.0 has no agent.estop: tick runs normally without ImportError.
            assert len(paused_results) == 1
            assert paused_results[0].trigger == "manual"
            assert poll_count == 1

        evidence_recorder.record(
            "test_04_scheduler_estop_pause",
            {
                "hermes_tag": compat_config.hermes_tag,
                "has_estop": has_estop,
                "poll_count": poll_count,
            },
        )
    finally:
        estop_path.unlink(missing_ok=True)
        runtime.close()
        manager.unload(None)
