"""Acceptance Test 5: Local Ollama (fake default / real opt-in) Light & Full triage plus failure paths."""

from __future__ import annotations

import http.server
import json
import sqlite3
import stat
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from compat.harness import (
    OLLAMA_BACKEND_REAL,
    CompatConfig,
    EvidenceRecorder,
    FakeOllamaServer,
    IsolatedSessionsGateway,
    LoopbackOllamaServer,
    OllamaModelInfo,
    assert_no_profile_gateway_running,
    create_isolated_profile,
    find_free_loopback_port,
    reap_profile_gateway,
    reset_hermes_inprocess_state,
)
from waltz.hermes_adapter import filter_port as filter_port_mod
from waltz.hermes_adapter.filter_port import HermesTriageFilter
from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import InboxItem, RouteConfig, compute_snapshot_hash
from waltz.kernel.store import WaltzStore


class _StaticClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now_utc(self) -> datetime:
        return self._current


class _StaticSource:
    def __init__(self, name: str, items: list[InboxItem]) -> None:
        self.name = name
        self.items = list(items)

    def poll(self) -> tuple[list[InboxItem], str | None]:
        return list(self.items), None


class _RecordingDelivery:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def deliver(self, session_key: str, content: str) -> bool:
        self.messages.append((session_key, content))
        return True


def _synthetic_urgent_item(item_id: str = "evt-gate-change-01") -> InboxItem:
    meta = {
        "title": "Flight OZ102 gate changed to B12 - boarding in 20 minutes",
        "from": "alerts@synthetic-airline.example",
        "snippet": "Immediate gate change from A4 to B12. Boarding closes in 20 minutes.",
    }
    return InboxItem(
        source="gmail",
        item_id=item_id,
        kind="email",
        snapshot_hash=compute_snapshot_hash({"id": item_id, **meta}),
        metadata=meta,
    )


@pytest.mark.ollama
def test_05_light_mode_real_ollama_complete_structured(
    compat_config: CompatConfig,
    ollama_server: tuple[LoopbackOllamaServer | FakeOllamaServer, OllamaModelInfo],
    tmp_path: Path,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Light mode calls actual ctx.llm.complete_structured against loopback Ollama (fake or real) and records SQLite ledger."""
    server, model_info = ollama_server
    before_light = (
        server.diagnostics()["light_turns"] if isinstance(server, FakeOllamaServer) else 0
    )
    profile = create_isolated_profile(
        tmp_path / "light-ollama",
        config=compat_config,
        ollama_base_url=server.openai_base_url,
        install_plugin=True,
        enable_plugin=True,
        minimal_waltz_toolset=True,
        connectors_enabled=False,
    )
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

    import hermes_cli.plugins as plugins_mod

    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager = plugins_mod.get_plugin_manager()

    try:
        loaded = manager._plugins["hermes-waltz"]
        ctx = plugins_mod.PluginContext(loaded.manifest, manager)
        assert ctx.llm is not None

        db_path = profile.hermes_home / "plugin-data" / "light-triage-test" / "waltz.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)

        with WaltzStore(db_path) as store:
            triage_filter = HermesTriageFilter(
                ctx.llm,
                hermes_home=profile.hermes_home,
                timeout=120.0,
                store=store,
            )
            t0 = time.monotonic()
            decision = triage_filter.triage(
                "personal",
                [_synthetic_urgent_item()],
                "route=personal; 1 new urgent synthetic email",
                triage_instructions=(
                    "Notify immediately with high urgency for imminent flight gate changes."
                ),
                triage_mode="light",
                triage_timeout_sec=120,
            )
            elapsed = time.monotonic() - t0

        assert isinstance(decision.should_notify, bool)
        assert decision.urgency in {"high", "normal", "low"}
        assert isinstance(decision.reason, str) and decision.reason.strip()
        assert isinstance(decision.brief_hint, str)

        # Verify persisted row in SQLite triage_results ledger.
        conn = sqlite3.connect(str(db_path))
        try:
            rows = conn.execute(
                "SELECT token, route_id, mode, notify, urgency, reason, brief_hint "
                "FROM triage_results"
            ).fetchall()
        finally:
            conn.close()
        assert len(rows) == 1
        token, route_id, mode, notify, urgency, reason, brief_hint = rows[0]
        assert token.startswith("personal:")
        assert route_id == "personal"
        assert mode == "light"
        assert bool(notify) == decision.should_notify
        assert urgency == decision.urgency
        assert reason == decision.reason
        assert brief_hint == decision.brief_hint

        if isinstance(server, FakeOllamaServer):
            diag = server.diagnostics()
            assert not diag["errors"], f"FakeOllamaServer recorded errors: {diag['errors']}"
            assert diag["light_turns"] == before_light + 1, (
                f"Expected 1 Light Triage turn on FakeOllamaServer, got {diag}"
            )
            evidence_recorder.record(
                "test_05_light_ollama",
                {
                    "backend": compat_config.ollama_backend,
                    "real_inference": False,
                    "scenario_coverage": "deterministic_fake_ollama",
                    "model": model_info.name,
                    "should_notify": decision.should_notify,
                    "urgency": decision.urgency,
                    "reason": decision.reason[:160],
                    "ledger_token": token,
                    "fake_server_light_turns": diag["light_turns"],
                },
            )
        else:
            evidence_recorder.record(
                "test_05_light_ollama",
                {
                    "backend": OLLAMA_BACKEND_REAL,
                    "real_inference": True,
                    "model": model_info.name,
                    "model_digest": model_info.digest,
                    "duration_sec": round(elapsed, 3),
                    "should_notify": decision.should_notify,
                    "urgency": decision.urgency,
                    "reason": decision.reason[:160],
                    "ledger_token": token,
                },
            )
    finally:
        manager.unload(None)


@pytest.mark.ollama
def test_05_full_mode_real_ollama_tool_call_without_stdout_fallback(
    compat_config: CompatConfig,
    ollama_server: tuple[LoopbackOllamaServer | FakeOllamaServer, OllamaModelInfo],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Full mode runs actual `hermes chat --oneshot`, calls `waltz_record_triage`, and writes shared SQLite ledger."""
    server, model_info = ollama_server
    before_diag = server.diagnostics() if isinstance(server, FakeOllamaServer) else None
    profile = create_isolated_profile(
        tmp_path / "full-ollama",
        config=compat_config,
        ollama_base_url=server.openai_base_url,
        install_plugin=True,
        enable_plugin=True,
        minimal_waltz_toolset=True,
        connectors_enabled=False,
    )
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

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
        parent_db_path = Path(runtime.db_path)

        # Prove stdout JSON fallback cannot satisfy this test: fail immediately if reached.
        def _forbid_stdout_fallback(stdout: str) -> Any:
            raise AssertionError(
                "Full triage reached stdout JSON fallback instead of recording via "
                f"waltz_record_triage tool call. stdout={stdout[:400]!r}"
            )

        monkeypatch.setattr(filter_port_mod, "_extract_final_json_object", _forbid_stdout_fallback)

        child_logs: dict[str, Any] = {}
        subprocess_invocations: list[dict[str, Any]] = []

        def _observing_subprocess_run(*args: Any, **kwargs: Any) -> Any:
            proc = subprocess.run(*args, **kwargs)
            cmd = (
                [str(part) for part in args[0]]
                if args and isinstance(args[0], (list, tuple))
                else []
            )
            record: dict[str, Any] = {
                "cmd": cmd,
                "returncode": proc.returncode,
                "stdout": proc.stdout or "",
                "stderr": proc.stderr or "",
            }
            subprocess_invocations.append(record)
            if len(subprocess_invocations) == 1:
                child_logs["returncode"] = proc.returncode
                child_logs["stdout_tail"] = record["stdout"][-1200:]
                child_logs["stderr_tail"] = record["stderr"][-1200:]
            child_logs["invocation_count"] = len(subprocess_invocations)
            return proc

        triage_filter = HermesTriageFilter(
            hermes_home=profile.hermes_home,
            hermes_bin=str(profile.launcher_path),
            full_timeout_sec=180.0,
            subprocess_runner=_observing_subprocess_run,
            store=runtime.store,
        )

        item = _synthetic_urgent_item("evt-full-gate-01")
        owned_gw_pid: int | None = None
        owned_gw_port: int | None = None
        owned_gw_start_sec: float = 0.0
        reaped_extra: list[int] = []
        t0 = time.monotonic()
        try:
            # Deliberately own the disposable profile's sessions-only gateway so
            # `hermes chat --oneshot` attaches to our managed child instead of
            # auto-spawning an unmanaged detached `--idle-exit` daemon.
            with IsolatedSessionsGateway(
                profile,
                hermes_src=compat_config.hermes_src,
                hermes_python=compat_config.hermes_python,
                log_path=profile.root / "full-triage-gateway.log",
                ready_timeout_sec=30.0,
            ) as gw:
                owned_gw_pid = gw.pid
                owned_gw_port = gw.api_port
                owned_gw_start_sec = gw.start_duration_sec
                decision = triage_filter.triage(
                    "personal",
                    [item],
                    "route=personal; 1 urgent synthetic flight gate change",
                    triage_instructions=(
                        "Call waltz_record_triage immediately with notify=true, urgency='high', "
                        "selected_item_ids=['evt-full-gate-01'], and a concise reason. "
                        "Do not call any other tool."
                    ),
                    triage_mode="full",
                    workspace_dir=str(profile.workspace_dir),
                    triage_timeout_sec=180,
                )
            reaped_extra = list(gw.reaped_extra_pids)
        except Exception as exc:
            elapsed = time.monotonic() - t0
            reap_profile_gateway(
                profile,
                hermes_src=compat_config.hermes_src,
                hermes_python=compat_config.hermes_python,
            )
            fail_evidence: dict[str, Any] = {
                "backend": compat_config.ollama_backend,
                "real_inference": compat_config.ollama_backend == OLLAMA_BACKEND_REAL,
                "model": model_info.name,
                "error": str(exc),
                "child_logs": child_logs,
                "owned_gateway_pid": owned_gw_pid,
            }
            if isinstance(server, FakeOllamaServer):
                fail_evidence["fake_server_diagnostics"] = server.diagnostics()
            else:
                fail_evidence["model_digest"] = model_info.digest
                fail_evidence["duration_sec"] = round(elapsed, 3)
            evidence_recorder.record("test_05_full_ollama", fail_evidence)
            fake_err_note = (
                f"\nfake_server_errors={server.errors!r}"
                if isinstance(server, FakeOllamaServer)
                else ""
            )
            pytest.fail(
                f"Full-mode triage failed after {elapsed:.2f}s: {exc}{fake_err_note}\n"
                f"child_returncode={child_logs.get('returncode')}\n"
                f"child_stdout_tail:\n{child_logs.get('stdout_tail', '')}\n"
                f"child_stderr_tail:\n{child_logs.get('stderr_tail', '')}"
            )
        elapsed = time.monotonic() - t0

        # Verify zero lab gateway process, control socket, lock, or loopback listener remain.
        assert_no_profile_gateway_running(
            profile,
            hermes_src=compat_config.hermes_src,
            hermes_python=compat_config.hermes_python,
            api_port=owned_gw_port,
        )

        # Verify Full Triage CLI contract:
        # 1. `hermes chat --oneshot -Q` succeeds and emits a parseable `session_id: <id>` on stderr.
        # 2. Best-effort cleanup invokes `hermes sessions delete --yes <id>` and succeeds.
        # 3. No orphaned ephemeral session remains listed in the isolated profile.
        assert len(subprocess_invocations) == 2, (
            f"Expected 2 CLI invocations (chat --oneshot -Q + sessions delete --yes), "
            f"got {len(subprocess_invocations)}: {[inv['cmd'] for inv in subprocess_invocations]}"
        )
        chat_call, cleanup_call = subprocess_invocations
        assert chat_call["returncode"] == 0, chat_call
        assert "chat" in chat_call["cmd"]
        assert "--oneshot" in chat_call["cmd"]
        assert "-Q" in chat_call["cmd"]
        ephemeral_session_id = filter_port_mod._extract_session_id(chat_call["stderr"])
        assert ephemeral_session_id, (
            "Expected `hermes chat --oneshot -Q` stderr to emit a parseable `session_id: <id>` line. "
            f"stderr={chat_call['stderr'][-800:]!r}"
        )

        assert cleanup_call["cmd"][-4:] == [
            "sessions",
            "delete",
            "--yes",
            ephemeral_session_id,
        ], cleanup_call["cmd"]
        assert cleanup_call["returncode"] == 0, (
            f"Expected `hermes sessions delete --yes {ephemeral_session_id}` to succeed, "
            f"got rc={cleanup_call['returncode']} stdout={cleanup_call['stdout']!r} "
            f"stderr={cleanup_call['stderr']!r}"
        )

        sessions_list_proc = subprocess.run(
            [str(profile.launcher_path), "sessions", "list"],
            capture_output=True,
            text=True,
            timeout=30.0,
            check=False,
            env=profile.env,
        )
        assert sessions_list_proc.returncode == 0, (
            f"`hermes sessions list` failed with rc={sessions_list_proc.returncode}: "
            f"stderr={sessions_list_proc.stderr!r}"
        )
        assert ephemeral_session_id not in sessions_list_proc.stdout, (
            f"Orphaned ephemeral session {ephemeral_session_id!r} remained after cleanup: "
            f"stdout={sessions_list_proc.stdout!r}"
        )

        assert isinstance(decision.should_notify, bool)
        assert decision.urgency in {"high", "medium", "normal", "low"}
        assert isinstance(decision.reason, str) and decision.reason.strip()

        # Independently read the same isolated SQLite ledger written by the child process.
        conn = sqlite3.connect(str(parent_db_path))
        try:
            rows = conn.execute(
                "SELECT token, route_id, mode, notify, urgency, reason, selected_item_ids_json "
                "FROM triage_results"
            ).fetchall()
        finally:
            conn.close()
        assert len(rows) == 1, f"Expected 1 full-triage ledger row in {parent_db_path}, got {rows}"
        token, route_id, mode, notify, urgency, reason, selected_json = rows[0]
        assert token.startswith("personal:")
        assert route_id == "personal"
        assert mode == "full"
        assert bool(notify) == decision.should_notify
        assert urgency == decision.urgency
        assert reason == decision.reason
        selected_ids = json.loads(selected_json)
        assert isinstance(selected_ids, list)

        if isinstance(server, FakeOllamaServer):
            assert before_diag is not None
            after_diag = server.diagnostics()
            assert not after_diag["errors"], (
                f"FakeOllamaServer recorded errors during Full Triage: {after_diag['errors']}"
            )
            bridge_delta = after_diag["full_bridge_turns"] - before_diag["full_bridge_turns"]
            direct_delta = after_diag["full_direct_turns"] - before_diag["full_direct_turns"]
            verified_delta = (
                after_diag["tool_result_verified"] - before_diag["tool_result_verified"]
            )
            assert bridge_delta + direct_delta == 1, (
                f"Expected exactly 1 Full Triage tool-call turn (bridge or direct), "
                f"got bridge={bridge_delta}, direct={direct_delta}, diag={after_diag}"
            )
            assert verified_delta == 1, (
                f"Expected FakeOllamaServer to verify 1 recorded-tool result turn, "
                f"got {verified_delta}, diag={after_diag}"
            )
            dispatch_mode = "bridge" if bridge_delta == 1 else "direct"
            evidence_recorder.record(
                "test_05_full_ollama",
                {
                    "backend": compat_config.ollama_backend,
                    "real_inference": False,
                    "scenario_coverage": "deterministic_fake_ollama",
                    "triage_dispatch_mode": dispatch_mode,
                    "tool_result_verified": True,
                    "model": model_info.name,
                    "should_notify": decision.should_notify,
                    "urgency": decision.urgency,
                    "reason": decision.reason[:160],
                    "selected_item_ids": selected_ids,
                    "ledger_token": token,
                    "db_path": str(parent_db_path),
                    "stdout_fallback_disabled_in_test": True,
                    "owned_gateway_pid": owned_gw_pid,
                    "owned_gateway_start_sec": round(owned_gw_start_sec, 3),
                    "reaped_extra_gateway_pids": reaped_extra,
                    "no_leftover_gateway_verified": True,
                    "ephemeral_session_id": ephemeral_session_id,
                    "session_cleanup_returncode": cleanup_call["returncode"],
                    "orphaned_session_absent": True,
                },
            )
        else:
            evidence_recorder.record(
                "test_05_full_ollama",
                {
                    "backend": OLLAMA_BACKEND_REAL,
                    "real_inference": True,
                    "model": model_info.name,
                    "model_digest": model_info.digest,
                    "duration_sec": round(elapsed, 3),
                    "should_notify": decision.should_notify,
                    "urgency": decision.urgency,
                    "reason": decision.reason[:160],
                    "selected_item_ids": selected_ids,
                    "ledger_token": token,
                    "db_path": str(parent_db_path),
                    "stdout_fallback_disabled_in_test": True,
                    "owned_gateway_pid": owned_gw_pid,
                    "owned_gateway_start_sec": round(owned_gw_start_sec, 3),
                    "reaped_extra_gateway_pids": reaped_extra,
                    "no_leftover_gateway_verified": True,
                    "ephemeral_session_id": ephemeral_session_id,
                    "session_cleanup_returncode": cleanup_call["returncode"],
                    "orphaned_session_absent": True,
                },
            )
    finally:
        reap_profile_gateway(
            profile,
            hermes_src=compat_config.hermes_src,
            hermes_python=compat_config.hermes_python,
        )
        manager.unload(None)


def test_05_bounded_failure_paths_do_not_close_out_items(
    compat_config: CompatConfig,
    tmp_path: Path,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Transport-down Light triage and timed-out Full triage fail closed without closing out items."""
    # 1. Light mode transport down (closed loopback port, zero cloud fallback).
    dead_port = find_free_loopback_port()
    dead_url = f"http://127.0.0.1:{dead_port}/v1"
    profile = create_isolated_profile(
        tmp_path / "fail-light",
        config=compat_config,
        ollama_base_url=dead_url,
        install_plugin=True,
        enable_plugin=True,
        minimal_waltz_toolset=True,
        connectors_enabled=False,
    )
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

    import hermes_cli.plugins as plugins_mod

    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager = plugins_mod.get_plugin_manager()
    try:
        loaded = manager._plugins["hermes-waltz"]
        ctx = plugins_mod.PluginContext(loaded.manifest, manager)

        light_db = tmp_path / "fail-light-kernel.db"
        item = _synthetic_urgent_item("evt-fail-light-01")
        source = _StaticSource("gmail", [item])
        delivery = _RecordingDelivery()
        clock = _StaticClock(datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC))

        with WaltzStore(light_db) as store:
            light_filter = HermesTriageFilter(
                ctx.llm,
                hermes_home=profile.hermes_home,
                timeout=5.0,
                store=store,
            )
            kernel = WaltzKernel(
                store, filter_port=light_filter, delivery_adapter=delivery, clock=clock
            )
            kernel.register_sources("personal", [source])
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:dm:fail-test",
                    sources=("gmail",),
                    poll_interval_sec=60,
                    settings={
                        "triage_enabled": True,
                        "triage_mode": "light",
                        "triage_timeout_sec": 5,
                    },
                ),
                seed=False,
            )

            res1 = kernel.wake_route("personal", trigger="poll")
            assert res1.decision == "TRIAGE_ERROR", f"Expected TRIAGE_ERROR, got {res1}"
            assert res1.delivered is False
            assert delivery.messages == []

            # Item must NOT be closed out: revision remains unprocessed and unnotified.
            assert store.get_item_revision("personal", "gmail", item.item_id) == 1
            assert store.list_outbox("personal") == []
            conn = sqlite3.connect(str(light_db))
            try:
                event_rows = conn.execute(
                    "SELECT item_id, revision, processed_revision, notified_revision, "
                    "reported_hash, triaged_silent_hash "
                    "FROM inbox_events WHERE route_id = 'personal'"
                ).fetchall()
            finally:
                conn.close()
            assert len(event_rows) == 1, f"Expected 1 inbox_events row, got {event_rows}"
            item_id, rev, proc_rev, notif_rev, rep_hash, silent_hash = event_rows[0]
            assert item_id == item.item_id
            assert rev == 1
            assert proc_rev == 0 and proc_rev < rev, (
                f"Failed Light triage unexpectedly processed item: {event_rows}"
            )
            assert notif_rev == 0 and notif_rev < rev, (
                f"Failed Light triage unexpectedly notified item: {event_rows}"
            )
            assert rep_hash is None and silent_hash is None, (
                f"Failed Light triage unexpectedly closed out item hashes: {event_rows}"
            )

        # 2. Full mode CLI timeout: test-only hanging launcher exceeds bounded timeout.
        # Note: RouteConfig enforces MIN_TRIAGE_TIMEOUT_SEC (10s), so a 30s sleep
        # must be interrupted near the 10s floor and never wait for the child to exit.
        hanging_bin = tmp_path / "bin" / "slow-hermes"
        hanging_bin.parent.mkdir(parents=True, exist_ok=True)
        hanging_bin.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
        hanging_bin.chmod(hanging_bin.stat().st_mode | stat.S_IXUSR)

        full_db = tmp_path / "fail-full-kernel.db"
        full_item = _synthetic_urgent_item("evt-fail-full-01")
        full_source = _StaticSource("gmail", [full_item])
        full_delivery = _RecordingDelivery()

        with WaltzStore(full_db) as store:
            full_filter = HermesTriageFilter(
                hermes_home=profile.hermes_home,
                hermes_bin=str(hanging_bin),
                full_timeout_sec=10.0,
                store=store,
            )
            kernel = WaltzKernel(
                store,
                filter_port=full_filter,
                delivery_adapter=full_delivery,
                clock=clock,
            )
            kernel.register_sources("personal", [full_source])
            kernel.bind_route(
                RouteConfig(
                    route_id="personal",
                    session_key="discord:dm:fail-test",
                    sources=("gmail",),
                    poll_interval_sec=60,
                    settings={
                        "triage_enabled": True,
                        "triage_mode": "full",
                        "triage_timeout_sec": 10,
                    },
                ),
                seed=False,
            )

            t0 = time.monotonic()
            res2 = kernel.wake_route("personal", trigger="poll")
            timeout_elapsed = time.monotonic() - t0
            assert res2.decision == "TRIAGE_ERROR", (
                f"Expected TRIAGE_ERROR on CLI timeout, got {res2}"
            )
            assert res2.delivered is False
            assert full_delivery.messages == []
            assert timeout_elapsed < 20.0, (
                f"Full timeout exceeded 20s bound (expected ~10s floor): {timeout_elapsed:.2f}s"
            )

            assert store.get_item_revision("personal", "gmail", full_item.item_id) == 1
            assert store.list_outbox("personal") == []
            conn = sqlite3.connect(str(full_db))
            try:
                full_event_rows = conn.execute(
                    "SELECT item_id, revision, processed_revision, notified_revision, "
                    "reported_hash, triaged_silent_hash "
                    "FROM inbox_events WHERE route_id = 'personal'"
                ).fetchall()
            finally:
                conn.close()
            assert len(full_event_rows) == 1, f"Expected 1 inbox_events row, got {full_event_rows}"
            f_item_id, f_rev, f_proc_rev, f_notif_rev, f_rep_hash, f_silent_hash = full_event_rows[
                0
            ]
            assert f_item_id == full_item.item_id
            assert f_rev == 1
            assert f_proc_rev == 0 and f_proc_rev < f_rev, (
                f"Timed-out Full triage unexpectedly processed item: {full_event_rows}"
            )
            assert f_notif_rev == 0 and f_notif_rev < f_rev, (
                f"Timed-out Full triage unexpectedly notified item: {full_event_rows}"
            )
            assert f_rep_hash is None and f_silent_hash is None, (
                f"Timed-out Full triage unexpectedly closed out item hashes: {full_event_rows}"
            )

        evidence_recorder.record(
            "test_05_bounded_failures",
            {
                "light_transport_down_decision": res1.decision,
                "full_timeout_decision": res2.decision,
                "full_timeout_elapsed_sec": round(timeout_elapsed, 3),
                "items_closed_out": False,
            },
        )
    finally:
        manager.unload(None)


def test_05_full_mode_cli_failure_leaves_no_detached_gateway(
    compat_config: CompatConfig,
    tmp_path: Path,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Real `hermes chat --oneshot` failure under owned gateway leaves zero lab processes/listeners."""

    class _FastErrorHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.dumps(
                {"error": {"message": "synthetic bad request", "type": "invalid_request_error"}}
            ).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    error_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FastErrorHandler)
    err_port = int(error_server.server_address[1])
    srv_thread = threading.Thread(target=error_server.serve_forever, daemon=True)
    srv_thread.start()

    profile = create_isolated_profile(
        tmp_path / "full-cli-failure",
        config=compat_config,
        ollama_base_url=f"http://127.0.0.1:{err_port}/v1",
        install_plugin=True,
        enable_plugin=True,
        minimal_waltz_toolset=True,
        connectors_enabled=False,
    )
    owned_gw_pid: int | None = None
    owned_gw_port: int | None = None
    try:
        with IsolatedSessionsGateway(
            profile,
            hermes_src=compat_config.hermes_src,
            hermes_python=compat_config.hermes_python,
            log_path=profile.root / "full-failure-gateway.log",
            ready_timeout_sec=30.0,
        ) as gw:
            owned_gw_pid = gw.pid
            owned_gw_port = gw.api_port
            proc = subprocess.run(
                [
                    str(profile.launcher_path),
                    "chat",
                    "--oneshot",
                    "-Q",
                    "--in",
                    str(profile.workspace_dir),
                    "-q",
                    "ping",
                ],
                cwd=str(profile.workspace_dir),
                capture_output=True,
                text=True,
                timeout=30.0,
                check=False,
            )
            assert proc.returncode != 0, (
                f"Expected non-zero exit on synthetic HTTP 400 model error, got {proc.returncode}"
            )
            reaped_extra = list(gw.reaped_extra_pids)

        assert_no_profile_gateway_running(
            profile,
            hermes_src=compat_config.hermes_src,
            hermes_python=compat_config.hermes_python,
            api_port=owned_gw_port,
        )
        evidence_recorder.record(
            "test_05_full_cli_failure_cleanup",
            {
                "cli_returncode": proc.returncode,
                "owned_gateway_pid": owned_gw_pid,
                "reaped_extra_gateway_pids": reaped_extra,
                "no_leftover_gateway_verified": True,
            },
        )
    finally:
        reap_profile_gateway(
            profile,
            hermes_src=compat_config.hermes_src,
            hermes_python=compat_config.hermes_python,
        )
        error_server.shutdown()
        error_server.server_close()
        srv_thread.join(timeout=5.0)
