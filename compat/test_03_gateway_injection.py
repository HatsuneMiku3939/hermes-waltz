"""Acceptance Test 3: Real ``ctx.inject_message``, ``SessionAuthority`` FIFO admission, and egress.

Reuses the upstream Hermes v1.0.4 gateway test setup pattern (real ``GatewayRunner``,
real ``DiscordAdapter`` with synthetic non-production token and recording ``send``,
real ``SessionAuthority``, and real ``PluginManager``/``PluginContext`` loading
``hermes-waltz``). Never sets real Discord credentials or touches external networks.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import time
from pathlib import Path
from typing import Any

import pytest

from compat.harness import (
    CompatConfig,
    EvidenceRecorder,
    create_isolated_profile,
    reset_hermes_inprocess_state,
)
from waltz.hermes_adapter.delivery_port import HermesDeliveryAdapter


async def _wait_until(predicate: Any, *, timeout: float = 10.0, what: str) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"Timed out after {timeout}s waiting for {what}")


def _plugin_admission_rows(authority: Any, owner_session_id: str, text: str) -> list[Any]:
    return [
        row
        for row in authority.persistence.admissions.list(
            session_id=owner_session_id,
            pending_only=False,
        )
        if row.payload.get("text") == text
    ]


async def _setup_gateway(
    monkeypatch: pytest.MonkeyPatch,
    *,
    allowed_user_id: str = "42",
) -> tuple[Any, Any, Any, list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """Start a real GatewayRunner + DiscordAdapter + SessionAuthority with recording send."""
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.platforms.base import SendResult
    from gateway.run import GatewayRunner
    from gateway.session_authority import initialize_session_authority
    from gateway.session_results import execution_result
    from plugins.platforms.discord.adapter import DiscordAdapter

    monkeypatch.setenv("DISCORD_ALLOWED_USERS", allowed_user_id)
    runner = GatewayRunner(GatewayConfig())
    adapter = DiscordAdapter(
        PlatformConfig(enabled=True, token="synthetic-fixture-token", typing_indicator=False)
    )

    sent_messages: list[dict[str, Any]] = []
    executed_turns: list[str] = []
    dispatch_results: list[dict[str, Any]] = []

    async def _recording_send(
        chat_id: str,
        content: str,
        reply_to: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> SendResult:
        sent_messages.append(
            {
                "chat_id": str(chat_id),
                "content": str(content),
                "reply_to": reply_to,
            }
        )
        return SendResult(success=True, message_id=f"synthetic-msg-{len(sent_messages)}")

    async def _scripted_turn(event: Any, source: Any, quick_key: Any, run_generation: Any) -> str:
        executed_turns.append(event.text)
        reply = f"ack:{event.text[:48]}"
        captured = execution_result.get()
        if captured is not None:
            captured["result"] = {"final_response": reply, "messages": []}
        return reply

    original_dispatch = runner._dispatch_plugin_message_injection

    async def _observing_dispatch(*args: Any, **kwargs: Any) -> bool:
        result = await original_dispatch(*args, **kwargs)
        dispatch_results.append(
            {
                "session_key": kwargs.get("session_key", ""),
                "content": kwargs.get("content", ""),
                "result": bool(result),
            }
        )
        return bool(result)

    monkeypatch.setattr(adapter, "send", _recording_send)
    monkeypatch.setattr(runner, "_handle_message_with_agent", _scripted_turn)
    monkeypatch.setattr(runner, "_dispatch_plugin_message_injection", _observing_dispatch)
    adapter.gateway_runner = runner
    runner.adapters = {Platform.DISCORD: adapter}

    authority = await initialize_session_authority(
        runner, profile_id="default", instance_id="owner"
    )
    runner._wire_adapter_handlers(adapter)
    runner._gateway_loop = asyncio.get_running_loop()
    runner._running = True
    runner._install_plugin_message_injector()
    return runner, adapter, authority, executed_turns, sent_messages, dispatch_results


@pytest.mark.asyncio
async def test_03_gateway_injection_fifo_admission_egress_and_negative_controls(
    compat_config: CompatConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[BIND-AC-002] Real ctx.inject_message accepts human-established sessions and rejects unestablished ones."""
    profile = create_isolated_profile(
        tmp_path / "gw-allowed",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
        allow_gateway_injection=True,
    )
    monkeypatch.chdir(profile.home_dir)
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

    import hermes_cli.plugins as plugins_mod
    from gateway.platforms.event import MessageEvent

    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager = plugins_mod.get_plugin_manager()
    runner = None

    try:
        loaded = manager._plugins["hermes-waltz"]
        ctx = plugins_mod.PluginContext(loaded.manifest, manager)
        delivery = HermesDeliveryAdapter(ctx)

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

        # Negative control 1: no session exists for session_key yet.
        # Upstream v1.0.4 _plugin_session_key_admissible intentionally accepts scheduling for
        # unknown keyed sessions and drops at _dispatch_plugin_message_injection; assert real
        # non-admission and non-delivery after dispatch settles (and record enqueue ack behavior).
        missing_payload = "[WALTZ] wake before session exists"
        enqueue_missing = await asyncio.to_thread(delivery.deliver, session_key, missing_payload)
        missing_dispatch_result: bool | None = None
        if enqueue_missing:
            await _wait_until(
                lambda: any(d["content"] == missing_payload for d in dispatch_results),
                timeout=10.0,
                what="dispatch completion for unknown session_key",
            )
            missing_dispatch_result = next(
                d["result"] for d in dispatch_results if d["content"] == missing_payload
            )
            assert missing_dispatch_result is False, (
                "Unknown session_key must be dropped at dispatch"
            )
        assert runner.session_store.lookup_by_session_key(session_key) is None
        assert missing_payload not in executed_turns
        assert sent_messages == []

        # Negative control 2: session row exists, but lacks a committed human turn.
        # Keyed scheduling may return True while downstream SessionAuthority refuses automation
        # admission (AuthorityRefusal -> dispatch returns False).
        pre_human_entry = runner.session_store.get_or_create_session(source)
        no_human_payload = "[WALTZ] wake before human turn"
        enqueue_no_human = await asyncio.to_thread(delivery.deliver, session_key, no_human_payload)
        no_human_dispatch_result: bool | None = None
        if enqueue_no_human:
            await _wait_until(
                lambda: any(d["content"] == no_human_payload for d in dispatch_results),
                timeout=10.0,
                what="dispatch completion for session without human turn",
            )
            no_human_dispatch_result = next(
                d["result"] for d in dispatch_results if d["content"] == no_human_payload
            )
            assert no_human_dispatch_result is False, (
                "Session without a committed human turn must be refused at dispatch/admission"
            )
        pre_human_owner = authority.logical_owner(pre_human_entry.session_id)
        assert _plugin_admission_rows(authority, pre_human_owner, no_human_payload) == []
        assert executed_turns == []
        assert sent_messages == []

        # Establish a real human turn in the Discord DM session.
        await adapter.handle_message(
            MessageEvent(text="human hello", source=source, message_id="human-msg-1")
        )
        await _wait_until(
            lambda: "human hello" in executed_turns,
            timeout=10.0,
            what="human turn execution",
        )
        session_entry = runner.session_store.lookup_by_session_key(session_key)
        assert session_entry is not None
        owner_id = authority.logical_owner(session_entry.session_id)
        live = authority.sessions[owner_id]
        await _wait_until(
            lambda: live.task is not None and live.task.done(),
            timeout=10.0,
            what="human session drain to settle",
        )
        await _wait_until(
            lambda: any("human hello" in msg["content"] for msg in sent_messages),
            timeout=10.0,
            what="human turn egress to settle",
        )
        sent_after_human = len(sent_messages)

        # Positive path: background-thread HermesDeliveryAdapter delivers via real ctx.inject_message.
        wake_payload = "[WALTZ WAKE] Flight OZ102 gate changed to B12"
        accepted = await asyncio.to_thread(delivery.deliver, session_key, wake_payload)
        assert accepted is True, "Expected ctx.inject_message to accept human-established session"

        await _wait_until(
            lambda: any(d["content"] == wake_payload for d in dispatch_results),
            timeout=10.0,
            what="dispatch completion for authorized plugin wake",
        )
        wake_dispatch_result = next(
            d["result"] for d in dispatch_results if d["content"] == wake_payload
        )
        assert wake_dispatch_result is True, (
            "Authorized human-established session dispatch must succeed"
        )
        await _wait_until(
            lambda: bool(_plugin_admission_rows(authority, owner_id, wake_payload)),
            timeout=10.0,
            what="durable SessionAuthority FIFO admission for plugin wake",
        )
        await _wait_until(
            lambda: wake_payload in executed_turns,
            timeout=10.0,
            what="injected plugin wake turn execution",
        )
        await _wait_until(
            lambda: len(sent_messages) > sent_after_human,
            timeout=10.0,
            what="recording transport egress after injected turn",
        )

        egress_for_wake = [
            msg
            for msg in sent_messages[sent_after_human:]
            if msg["chat_id"] == "42" and wake_payload[:20] in msg["content"]
        ]
        assert egress_for_wake, (
            f"Injected turn did not reach recording adapter egress: {sent_messages}"
        )

        evidence_recorder.record(
            "test_03_gateway_injection_allowed",
            {
                "session_key": session_key,
                "missing_session_enqueue_ack": enqueue_missing,
                "missing_session_dispatch_result": missing_dispatch_result,
                "missing_session_dropped": True,
                "no_human_turn_enqueue_ack": enqueue_no_human,
                "no_human_turn_dispatch_result": no_human_dispatch_result,
                "no_human_turn_dropped": True,
                "accepted_after_human_turn": accepted,
                "authorized_dispatch_result": wake_dispatch_result,
                "fifo_admission_recorded": True,
                "egress_reached_recording_transport": True,
                "egress_count": len(egress_for_wake),
            },
        )
    finally:
        if runner is not None:
            runner._clear_plugin_message_injector()
            runner._running = False
        manager.unload(None)


@pytest.mark.asyncio
async def test_03_gateway_injection_rejected_when_permission_disabled(
    compat_config: CompatConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Real ctx.inject_message rejects delivery when allow_gateway_injection is false."""
    profile = create_isolated_profile(
        tmp_path / "gw-denied",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
        allow_gateway_injection=False,
    )
    monkeypatch.chdir(profile.home_dir)
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

    import hermes_cli.plugins as plugins_mod
    from gateway.platforms.event import MessageEvent

    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager = plugins_mod.get_plugin_manager()
    runner = None

    try:
        loaded = manager._plugins["hermes-waltz"]
        ctx = plugins_mod.PluginContext(loaded.manifest, manager)
        delivery = HermesDeliveryAdapter(ctx)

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

        # Even with a valid human-established session, permission-disabled plugin must be rejected.
        await adapter.handle_message(
            MessageEvent(text="human turn present", source=source, message_id="human-msg-2")
        )
        await _wait_until(
            lambda: "human turn present" in executed_turns,
            timeout=10.0,
            what="human turn execution in permission-disabled test",
        )
        session_entry = runner.session_store.lookup_by_session_key(session_key)
        assert session_entry is not None
        owner_id = authority.logical_owner(session_entry.session_id)
        live = authority.sessions[owner_id]
        await _wait_until(
            lambda: live.task is not None and live.task.done(),
            timeout=10.0,
            what="human session drain in permission-disabled test",
        )
        await _wait_until(
            lambda: any("human turn present" in msg["content"] for msg in sent_messages),
            timeout=10.0,
            what="human turn egress in permission-disabled test",
        )
        sent_before = len(sent_messages)

        denied_payload = "[WALTZ WAKE] should be denied by allow_gateway_injection=false"
        accepted = await asyncio.to_thread(delivery.deliver, session_key, denied_payload)
        assert accepted is False, (
            "Negative control failed: ctx.inject_message accepted while allow_gateway_injection=false"
        )
        await asyncio.sleep(0.2)
        assert dispatch_results == []
        assert _plugin_admission_rows(authority, owner_id, denied_payload) == []
        assert denied_payload not in executed_turns
        assert len(sent_messages) == sent_before

        evidence_recorder.record(
            "test_03_gateway_injection_permission_disabled",
            {
                "session_key": session_key,
                "rejected_when_permission_disabled": True,
                "dispatch_invocations": len(dispatch_results),
                "fifo_admissions_created": 0,
            },
        )
    finally:
        if runner is not None:
            runner._clear_plugin_message_injector()
            runner._running = False
        manager.unload(None)


def test_03_get_wake_payload_session_context_fail_closed_and_child_inheritance(
    compat_config: CompatConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[WAKE-AC-005] Real gateway.session_context enforces fail-closed auth and delegate_task inheritance."""
    profile = create_isolated_profile(
        tmp_path / "wake-payload-auth",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
        allow_gateway_injection=True,
    )
    monkeypatch.chdir(profile.home_dir)
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

    import gateway.session_context as session_context
    import hermes_cli.plugins as plugins_mod
    from tools.registry import registry

    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager = plugins_mod.get_plugin_manager()

    try:
        bind_entry = registry.get_entry("waltz_bind")
        assert bind_entry is not None
        runtime = getattr(bind_entry.handler, "__self__", None)
        assert runtime is not None

        bound_key = "agent:main:discord:dm:42"
        other_key = "agent:main:discord:dm:99"

        tokens = session_context.set_session_vars(
            session_key=bound_key, cwd=str(profile.workspace_dir)
        )
        try:
            bind_res = json.loads(
                str(registry.dispatch("waltz_bind", {"route_id": "personal", "sources": []}))
            )
            assert bind_res["ok"] is True

            outbox_rec = runtime.store.enqueue_outbox(
                "personal",
                digest_hash="compat-wake-payload-auth-digest",
                summary="[hermes-waltz] route=personal trigger=poll",
                payload_data={"trigger": "poll", "changed_items": [], "due_timers": []},
                now_iso="2026-12-22T00:00:00+00:00",
                expires_at="2026-12-22T06:00:00+00:00",
                items=[],
                timer_ids=[],
            )
            assert outbox_rec is not None
            outbox_id = outbox_rec.id

            # 1. Matching active session succeeds.
            ok_res = json.loads(
                str(registry.dispatch("waltz_get_wake_payload", {"outbox_id": outbox_id}))
            )
            assert ok_res["ok"] is True, ok_res

            # 2. contextvars.copy_context() child (delegate_task inheritance) succeeds.
            child_ctx = contextvars.copy_context()
            child_res = json.loads(
                str(
                    child_ctx.run(
                        registry.dispatch, "waltz_get_wake_payload", {"outbox_id": outbox_id}
                    )
                )
            )
            assert child_res["ok"] is True, child_res
        finally:
            session_context.clear_session_vars(tokens)

        # 3. After clear_session_vars() (post-turn cleared context), even if HERMES_SESSION_KEY
        # is present in os.environ, waltz_get_wake_payload must fail closed with session_key_required.
        monkeypatch.setenv("HERMES_SESSION_KEY", bound_key)
        cleared_res = json.loads(
            str(registry.dispatch("waltz_get_wake_payload", {"outbox_id": outbox_id}))
        )
        assert cleared_res["ok"] is False
        assert cleared_res["error"] == "session_key_required", cleared_res

        # 4. Mismatched session fails closed with session_mismatch.
        other_tokens = session_context.set_session_vars(
            session_key=other_key, cwd=str(profile.workspace_dir)
        )
        try:
            mismatch_res = json.loads(
                str(registry.dispatch("waltz_get_wake_payload", {"outbox_id": outbox_id}))
            )
            assert mismatch_res["ok"] is False
            assert mismatch_res["error"] == "session_mismatch", mismatch_res
        finally:
            session_context.clear_session_vars(other_tokens)

        evidence_recorder.record(
            "test_03_wake_payload_session_context",
            {
                "matching_session_ok": True,
                "copy_context_child_ok": True,
                "cleared_context_ignored_os_environ": True,
                "mismatched_session_rejected": True,
            },
        )
    finally:
        manager.unload(None)
