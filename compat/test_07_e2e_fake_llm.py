"""Acceptance Test 7: End-to-End Fake-LLM Integration Suite (all 7 L3 ACs).

Wires Simulated boundaries at the edges only (FakeConnectorTransport, loopback
FakeOllamaServer, and recording DiscordAdapter) while executing Real Waltz
(WaltzPluginRuntime, WaltzKernel, SQLite WAL) and Real upstream Hermes
(dispatch_connector_call, GatewayRunner, SessionAuthority, AIAgent tool loop,
and PluginContext) end-to-end.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from compat.harness import (
    CompatConfig,
    EvidenceRecorder,
    FakeOllamaServer,
    OllamaModelInfo,
    assert_no_profile_gateway_running,
    create_isolated_profile,
    reap_profile_gateway,
    reset_hermes_inprocess_state,
)
from waltz.hermes_adapter import filter_port as filter_port_mod
from waltz.hermes_adapter.plugin import WaltzPluginRuntime
from waltz.kernel.models import RouteConfig

_WAKE_POINTER_RE = re.compile(
    r"^\[hermes-waltz\] route=(?P<route>\S+) trigger=(?P<trigger>\S+) outbox_id=(?P<outbox_id>\d+)"
)


class _FakeClock:
    """Deterministic UTC clock shared across WaltzPluginRuntime, sources, and timers."""

    def __init__(self, initial: datetime) -> None:
        self._now = initial

    def now_utc(self) -> datetime:
        return self._now

    def advance(self, **kwargs: Any) -> datetime:
        self._now = self._now + timedelta(**kwargs)
        return self._now


@dataclass
class _SyntheticHTTPResponse:
    status_code: int
    payload: dict[str, Any]
    headers: dict[str, str]

    def json(self) -> dict[str, Any]:
        return self.payload


class FakeConnectorTransport:
    """Mutable in-memory HTTP transport matching upstream ``ConnectorClient`` wire contract."""

    def __init__(self) -> None:
        self._items_by_source: dict[str, list[dict[str, Any]]] = {
            "gmail": [],
            "googlecalendar": [],
        }
        self._refetch_status: dict[tuple[str, str], int] = {}
        self.schema_requests: list[dict[str, Any]] = []
        self.execute_requests: list[dict[str, Any]] = []

    def set_items(self, source: str, items: list[dict[str, Any]]) -> None:
        self._items_by_source[source] = [dict(item) for item in items]

    def add_item(self, source: str, item: dict[str, Any]) -> None:
        self._items_by_source.setdefault(source, []).append(dict(item))

    def remove_item(
        self,
        source: str,
        item_id: str,
        *,
        refetch_status: int = 404,
    ) -> None:
        items = self._items_by_source.get(source, [])
        self._items_by_source[source] = [
            it for it in items if str(it.get("id") or it.get("messageId") or "") != item_id
        ]
        self._refetch_status[(source, item_id)] = refetch_status

    def set_refetch_status(self, source: str, item_id: str, status: int) -> None:
        self._refetch_status[(source, item_id)] = status

    def _find_item(self, source: str, item_id: str) -> dict[str, Any] | None:
        for it in self._items_by_source.get(source, []):
            if str(it.get("id") or it.get("messageId") or "") == item_id:
                return dict(it)
        return None

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,  # noqa: A002
        timeout: float | None = None,
    ) -> _SyntheticHTTPResponse:
        if url.endswith("/v1/connectors/schemas"):
            requested_tools = list((json or {}).get("tools") or [])
            self.schema_requests.append({"method": method, "url": url, "tools": requested_tools})
            schemas: dict[str, Any] = {}
            for slug in requested_tools:
                if slug in {"GMAIL_FETCH_EMAILS", "GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID"}:
                    schemas[slug] = {
                        "connector": "gmail",
                        "tool": slug,
                        "description": f"Synthetic {slug} schema",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
                elif slug in {"GOOGLECALENDAR_EVENTS_LIST", "GOOGLECALENDAR_EVENTS_GET"}:
                    schemas[slug] = {
                        "connector": "googlecalendar",
                        "tool": slug,
                        "description": f"Synthetic {slug} schema",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
            return _SyntheticHTTPResponse(
                status_code=200,
                payload={"schemas": schemas, "notFound": [], "suggestions": {}},
                headers={"x-request-id": "req-e2e-schemas"},
            )

        call = (json or {}).get("call") if isinstance(json, dict) else {}
        connector = str(call.get("connector") or "") if isinstance(call, dict) else ""
        tool = str(call.get("tool") or "") if isinstance(call, dict) else ""
        arguments = call.get("arguments") if isinstance(call, dict) else {}
        args = arguments if isinstance(arguments, dict) else {}
        self.execute_requests.append(
            {"connector": connector, "tool": tool, "arguments": dict(args)}
        )

        if tool == "GMAIL_FETCH_EMAILS":
            data: dict[str, Any] = {"data": {"messages": list(self._items_by_source["gmail"])}}
        elif tool == "GOOGLECALENDAR_EVENTS_LIST":
            data = {"data": {"items": list(self._items_by_source["googlecalendar"])}}
        elif tool == "GOOGLECALENDAR_EVENTS_GET":
            event_id = str(args.get("event_id") or args.get("eventId") or "")
            forced_status = self._refetch_status.get(("googlecalendar", event_id))
            if forced_status is not None:
                return self._error_response(forced_status, f"Calendar event {event_id}")
            found = self._find_item("googlecalendar", event_id)
            if found is None:
                return self._error_response(404, f"Calendar event {event_id}")
            data = {"data": found}
        elif tool == "GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID":
            msg_id = str(args.get("message_id") or args.get("id") or "")
            forced_status = self._refetch_status.get(("gmail", msg_id))
            if forced_status is not None:
                return self._error_response(forced_status, f"Gmail message {msg_id}")
            found = self._find_item("gmail", msg_id)
            if found is None:
                return self._error_response(404, f"Gmail message {msg_id}")
            data = {"data": found}
        else:
            return self._error_response(404, f"Unknown synthetic connector tool {tool}")

        return _SyntheticHTTPResponse(
            status_code=200,
            payload={
                "result": {
                    "connector": connector,
                    "tool": tool,
                    "data": data,
                    "account": "synthetic-e2e-primary",
                }
            },
            headers={"x-request-id": "req-e2e-ok"},
        )

    @staticmethod
    def _error_response(status: int, label: str) -> _SyntheticHTTPResponse:
        if status in {404, 410}:
            return _SyntheticHTTPResponse(
                status_code=status,
                payload={
                    "code": "NOT_FOUND",
                    "family": "product",
                    "message": f"{label} not found",
                },
                headers={"x-request-id": "req-e2e-404"},
            )
        if status == 429:
            return _SyntheticHTTPResponse(
                status_code=429,
                payload={
                    "code": "RATE_LIMITED",
                    "family": "backend",
                    "message": f"{label} rate limited",
                },
                headers={"x-request-id": "req-e2e-429"},
            )
        return _SyntheticHTTPResponse(
            status_code=status,
            payload={
                "code": "UPSTREAM_ERROR",
                "family": "backend",
                "message": f"{label} upstream error {status}",
            },
            headers={"x-request-id": "req-e2e-err"},
        )


def _wire_connector_boundary(
    monkeypatch: pytest.MonkeyPatch,
    transport: FakeConnectorTransport,
) -> None:
    """Substitute ONLY the external HTTP boundary on upstream ConnectorClient."""
    import tools.connectors.gateway.bridge as bridge_mod
    import tools.connectors.gateway.client as client_mod
    import tools.connectors.gateway.config as cfg_mod
    import tools.connectors.gateway.files as files_mod
    import tools.managed_tool_gateway as mtg_mod

    monkeypatch.setattr(client_mod, "_default_transport", lambda: transport)
    monkeypatch.setattr(client_mod, "_default_endpoint_resolver", lambda: "http://127.0.0.1:1")
    monkeypatch.setattr(
        client_mod,
        "_default_header_provider",
        lambda _url: {"Authorization": "Bearer synthetic-e2e-connector-token"},
    )
    monkeypatch.setattr(cfg_mod, "managed_tools_rolled_out", lambda: True)
    monkeypatch.setattr(cfg_mod, "guest_identity_pending", lambda: False)
    monkeypatch.setattr(bridge_mod, "guest_identity_pending", lambda: False)
    monkeypatch.setattr(mtg_mod, "_read_nous_provider_state", lambda: None)
    files_mod._FILE_INPUTS.clear()


async def _wait_until(predicate: Any, *, timeout: float = 20.0, what: str) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"Timed out after {timeout}s waiting for {what}")


def _gmail_msg(
    message_id: str,
    subject: str,
    snippet: str,
    timestamp: str = "2026-12-22T09:05:00Z",
) -> dict[str, Any]:
    return {
        "messageId": message_id,
        "threadId": f"thr-{message_id}",
        "subject": subject,
        "sender": "alerts@synthetic-airline.example",
        "messageTimestamp": timestamp,
        "preview": {"body": snippet},
        "labelIds": ["INBOX", "UNREAD"],
    }


def _cal_event(
    event_id: str,
    summary: str,
    start_iso: str = "2026-12-22T14:00:00Z",
    end_iso: str = "2026-12-22T14:30:00Z",
    updated_iso: str = "2026-12-22T09:00:00Z",
) -> dict[str, Any]:
    return {
        "id": event_id,
        "updated": updated_iso,
        "status": "confirmed",
        "summary": summary,
        "start": {"dateTime": start_iso},
        "end": {"dateTime": end_iso},
        "organizer": {"email": "org@synthetic.example"},
    }


@dataclass
class _E2EContext:
    profile: Any
    transport: FakeConnectorTransport
    server: FakeOllamaServer
    clock: _FakeClock
    runtime: WaltzPluginRuntime
    runner: Any
    adapter: Any
    authority: Any
    session_key: str
    sent_messages: list[dict[str, Any]]
    injected_pointers: list[dict[str, Any]]

    def bind_route(self, route: RouteConfig, *, seed: bool = True) -> None:
        self.runtime._configure_route_sources(
            route.route_id,
            list(route.sources),
            source_configs=route.settings.get("source_configs"),
        )
        self.runtime.kernel.bind_route(route, seed=seed)


@asynccontextmanager
async def _e2e_harness(
    *,
    compat_config: CompatConfig,
    server: FakeOllamaServer,
    tmp_path: Path,
    name: str,
    monkeypatch: pytest.MonkeyPatch,
    initial_time: datetime = datetime(2026, 12, 22, 9, 0, 0, tzinfo=UTC),
    enable_control_socket: bool = False,
) -> AsyncIterator[_E2EContext]:
    """Boot Real Waltz + Real GatewayRunner (Real AIAgent) wired to FakeConnector & FakeOllamaServer."""
    server.reset()
    profile = create_isolated_profile(
        tmp_path / name,
        config=compat_config,
        ollama_base_url=server.openai_base_url,
        install_plugin=True,
        enable_plugin=True,
        allow_gateway_injection=True,
        minimal_waltz_toolset=True,
        connectors_enabled=True,
        extra_config={
            "auxiliary": {"title_generation": {"enabled": False}},
            "platform_toolsets": {"cli": ["waltz"], "discord": ["waltz"]},
        },
    )
    (profile.hermes_home / ".env").write_text(
        "COMPAT_CONNECTOR_AUTH_TOKEN=synthetic-e2e-connector-token\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(profile.home_dir)
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)
    if "hermes_cli.config" in sys.modules:
        cfg_mod: Any = sys.modules["hermes_cli.config"]
        for attr in ("_LAST_EXPANDED_CONFIG_BY_PATH", "_LOAD_CONFIG_CACHE", "_RAW_CONFIG_CACHE"):
            cache = getattr(cfg_mod, attr, None)
            if isinstance(cache, dict):
                cache.clear()
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", server.openai_base_url)
    monkeypatch.setenv("OPENAI_API_KEY", "ollama")
    monkeypatch.setenv("DISCORD_ALLOWED_USERS", "42")

    transport = FakeConnectorTransport()
    _wire_connector_boundary(monkeypatch, transport)

    import gateway.run as gateway_run_mod
    import hermes_cli.plugins as plugins_mod
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.platforms.base import SendResult
    from gateway.platforms.event import MessageEvent
    from gateway.run import GatewayRunner
    from gateway.session_authority import initialize_session_authority
    from plugins.platforms.discord.adapter import DiscordAdapter

    # gateway.run caches _hermes_home at initial module import; pin it to this isolated profile.
    monkeypatch.setattr(gateway_run_mod, "_hermes_home", profile.hermes_home)

    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager = plugins_mod.get_plugin_manager()
    manifest = manager._plugins["hermes-waltz"].manifest
    # Unload auto-started background scheduler so our FakeClock runtime owns tools.registry.
    manager.unload("hermes-waltz")

    clock = _FakeClock(initial_time)
    runtime: WaltzPluginRuntime | None = None
    runner: Any = None
    authority: Any = None
    control_server = None
    hosted_started = False

    try:
        ctx = plugins_mod.PluginContext(manifest, manager)
        runtime = WaltzPluginRuntime(ctx, clock=clock)
        runtime.register_tools()

        runner = GatewayRunner(GatewayConfig())
        adapter = DiscordAdapter(
            PlatformConfig(enabled=True, token="synthetic-e2e-token", typing_indicator=False)
        )
        sent_messages: list[dict[str, Any]] = []
        injected_pointers: list[dict[str, Any]] = []

        async def _recording_send(
            chat_id: str,
            content: str,
            reply_to: str | None = None,
            metadata: dict[str, Any] | None = None,
        ) -> SendResult:
            sent_messages.append({"chat_id": str(chat_id), "content": str(content)})
            return SendResult(success=True, message_id=f"e2e-msg-{len(sent_messages)}")

        original_dispatch = runner._dispatch_plugin_message_injection

        async def _observing_dispatch(*args: Any, **kwargs: Any) -> bool:
            content = str(kwargs.get("content") or "")
            result = await original_dispatch(*args, **kwargs)
            injected_pointers.append(
                {
                    "session_key": str(kwargs.get("session_key") or ""),
                    "content": content,
                    "result": bool(result),
                }
            )
            return bool(result)

        monkeypatch.setattr(adapter, "send", _recording_send)
        monkeypatch.setattr(runner, "_dispatch_plugin_message_injection", _observing_dispatch)
        adapter.gateway_runner = runner
        runner.adapters = {Platform.DISCORD: adapter}

        authority = await initialize_session_authority(
            runner, profile_id=str(profile.hermes_home.resolve()), instance_id="owner"
        )
        runner._wire_adapter_handlers(adapter)
        runner._gateway_loop = asyncio.get_running_loop()
        runner._running = True
        runner._install_plugin_message_injector()

        if enable_control_socket:
            from gateway.run_bootstrap import _start_gateway_start_control_socket
            from gateway.run_runtime import publish_gateway_runtime_ready
            from gateway.run_runtime_listener import start_gateway_runtime_api
            from gateway.runtime_bootstrap import TicketStore
            from gateway.session_authorities import SessionAuthorities
            from gateway.session_hosted_service import ensure_hosted_service

            instance_id = "owner"
            authorities = SessionAuthorities(profile.hermes_home)
            authorities.add(profile.hermes_home, authority, name="default")
            runner.session_authorities = authorities
            runner.session_runtime_descriptor = {
                "instance_id": instance_id,
                "runtime_protocol": 1,
                "authority_epoch": authority.epoch,
                "state": "starting",
                "capabilities": [],
                "served_profiles": authorities.served_profiles(),
            }
            runner.session_ticket_store = TicketStore(instance_id, authorities.profile_ids())
            control_server = await _start_gateway_start_control_socket(runner)
            assert control_server is not None, "Failed to start in-process gateway control socket"
            await ensure_hosted_service(runner)
            hosted_started = True
            await start_gateway_runtime_api(runner, address_wait=1.0)
            publish_gateway_runtime_ready(runner)

        # Establish one human turn through the REAL AIAgent so SessionAuthority admits plugin wakes.
        source = adapter.build_source(chat_id="42", chat_type="dm", user_id="42")
        session_key = runner.session_store._generate_session_key(source)
        await adapter.handle_message(
            MessageEvent(text="[e2e-human-baseline] hello", source=source, message_id="human-e2e-1")
        )
        await _wait_until(
            lambda: any("ack:human-baseline" in m["content"] for m in sent_messages),
            timeout=25.0,
            what="real AIAgent human baseline turn egress",
        )
        session_entry = runner.session_store.lookup_by_session_key(session_key)
        assert session_entry is not None
        owner_id = authority.logical_owner(session_entry.session_id)
        live = authority.sessions[owner_id]
        await _wait_until(
            lambda: live.task is not None and live.task.done(),
            timeout=15.0,
            what="human baseline session task completion",
        )

        # Reset counters and recorded channel after baseline setup so assertions start clean.
        server.reset()
        sent_messages.clear()
        injected_pointers.clear()
        transport.execute_requests.clear()

        yield _E2EContext(
            profile=profile,
            transport=transport,
            server=server,
            clock=clock,
            runtime=runtime,
            runner=runner,
            adapter=adapter,
            authority=authority,
            session_key=session_key,
            sent_messages=sent_messages,
            injected_pointers=injected_pointers,
        )
    finally:
        if authority is not None:
            for live_session in list(getattr(authority, "sessions", {}).values()):
                task = getattr(live_session, "task", None)
                if task is not None and not task.done():
                    with suppress(Exception):
                        await asyncio.wait_for(asyncio.shield(task), timeout=10.0)
        if runtime is not None:
            with suppress(Exception):
                runtime.close()
        if hosted_started and runner is not None:
            with suppress(Exception):
                from gateway.session_hosted_service import stop_hosted_service

                await stop_hosted_service(runner, timeout=5)
        if runner is not None:
            session_api = getattr(runner, "session_api", None)
            if session_api is not None:
                with suppress(Exception):
                    from gateway.run_api import stop_gateway_api

                    await stop_gateway_api(session_api)
                runner.session_api = None
        if control_server is not None:
            with suppress(Exception):
                await control_server.stop()
            with suppress(Exception):
                control_server.cleanup_files()
        if runner is not None:
            with suppress(Exception):
                runner._clear_plugin_message_injector()
            runner._running = False
        manager.unload(None)
        if enable_control_socket:
            reap_profile_gateway(
                profile,
                hermes_src=compat_config.hermes_src,
                hermes_python=compat_config.hermes_python,
            )


@pytest.mark.asyncio
async def test_e2e_01_baseline_seed_stays_silent(
    compat_config: CompatConfig,
    ollama_server: tuple[FakeOllamaServer, OllamaModelInfo],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[WAKE-AC-001] Baseline seed absorbs initial items silently; unchanged follow-up poll stays SILENT."""
    server, _ = ollama_server
    async with _e2e_harness(
        compat_config=compat_config,
        server=server,
        tmp_path=tmp_path,
        name="e2e-01-seed-silent",
        monkeypatch=monkeypatch,
    ) as e2e:
        e2e.transport.set_items(
            "gmail",
            [_gmail_msg("msg-seed-1", "Old newsletter", "Weekly digest", "2026-12-22T08:00:00Z")],
        )
        e2e.bind_route(
            RouteConfig(
                route_id="personal",
                session_key=e2e.session_key,
                sources=("gmail",),
                poll_interval_sec=60,
                settings={"triage_mode": "light", "daily_brief_enabled": False},
            ),
            seed=True,
        )

        # Follow-up poll with zero changes and zero due timers.
        e2e.clock.advance(minutes=2)
        res = await asyncio.to_thread(e2e.runtime.kernel.wake_route, "personal")
        assert res.decision == "SILENT"
        assert not res.source_errors
        gmail_polls = [
            req for req in e2e.transport.execute_requests if req["tool"] == "GMAIL_FETCH_EMAILS"
        ]
        assert len(gmail_polls) >= 2, f"Expected seed + poll connector dispatch, got {gmail_polls}"
        assert e2e.server.diagnostics()["request_counts"].get("POST /v1/chat/completions", 0) == 0
        assert e2e.sent_messages == []
        assert e2e.injected_pointers == []
        assert e2e.server.errors == []

        evidence_recorder.record("test_e2e_01_seed_silent", {"decision": res.decision})


@pytest.mark.asyncio
async def test_e2e_02_urgent_event_light_triage_two_step_wake(
    compat_config: CompatConfig,
    ollama_server: tuple[FakeOllamaServer, OllamaModelInfo],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[WAKE-AC-002] Urgent event -> Light Triage -> 2-step wake -> Real Agent waltz_get_wake_payload -> Channel."""
    server, _ = ollama_server
    async with _e2e_harness(
        compat_config=compat_config,
        server=server,
        tmp_path=tmp_path,
        name="e2e-02-light-wake",
        monkeypatch=monkeypatch,
    ) as e2e:
        e2e.bind_route(
            RouteConfig(
                route_id="personal",
                session_key=e2e.session_key,
                sources=("gmail",),
                poll_interval_sec=60,
                settings={
                    "triage_mode": "light",
                    "daily_brief_enabled": False,
                    "triage_instructions": "SECRET_TRIAGE_INSTRUCTION_MARKER",
                },
            ),
            seed=True,
        )

        # Inject urgent flight gate change event.
        e2e.transport.add_item(
            "gmail",
            _gmail_msg(
                "msg-gate-01",
                "Flight OZ102 gate changed to B12",
                "SECRET_RAW_EXCERPT_MARKER Boarding in 20 minutes.",
                "2026-12-22T09:05:00Z",
            ),
        )
        e2e.clock.advance(minutes=5)
        res = await asyncio.to_thread(e2e.runtime.kernel.wake_route, "personal")
        assert res.decision == "DELIVERED"

        await _wait_until(
            lambda: any("Waltz briefing:" in m["content"] for m in e2e.sent_messages),
            timeout=25.0,
            what="real AIAgent final briefing on RecordingChannel",
        )

        # Verify compact pointer hygiene (no raw excerpts or triage_instructions).
        assert len(e2e.injected_pointers) == 1
        pointer = e2e.injected_pointers[0]["content"]
        match = _WAKE_POINTER_RE.match(pointer)
        assert match is not None, f"Unexpected wake pointer: {pointer!r}"
        assert "SECRET_RAW_EXCERPT_MARKER" not in pointer
        assert "SECRET_TRIAGE_INSTRUCTION_MARKER" not in pointer

        diag = e2e.server.diagnostics()
        assert diag["light_turns"] == 1
        assert diag["wake_direct_turns"] + diag["wake_bridge_turns"] == 1
        assert diag["wake_final_turns"] == 1
        assert diag["errors"] == []

        evidence_recorder.record(
            "test_e2e_02_light_wake",
            {
                "decision": res.decision,
                "outbox_id": int(match.group("outbox_id")),
                "channel_reply": e2e.sent_messages[-1]["content"],
            },
        )


@pytest.mark.asyncio
async def test_e2e_03_urgent_event_full_triage_two_step_wake(
    compat_config: CompatConfig,
    ollama_server: tuple[FakeOllamaServer, OllamaModelInfo],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[TRG-AC-002] Urgent event -> Full Triage (hermes chat --oneshot) -> 2-step wake -> Real Agent -> Channel."""
    server, _ = ollama_server
    profile_ref: Any = None
    async with _e2e_harness(
        compat_config=compat_config,
        server=server,
        tmp_path=tmp_path,
        name="e2e-03-full-wake",
        monkeypatch=monkeypatch,
        enable_control_socket=True,
    ) as e2e:
        profile_ref = e2e.profile

        def _forbid_stdout_fallback(stdout: str) -> Any:
            raise AssertionError(f"Full triage unexpectedly hit stdout fallback: {stdout[:300]!r}")

        monkeypatch.setattr(filter_port_mod, "_extract_final_json_object", _forbid_stdout_fallback)

        e2e.bind_route(
            RouteConfig(
                route_id="personal",
                session_key=e2e.session_key,
                sources=("gmail",),
                poll_interval_sec=60,
                settings={
                    "triage_mode": "full",
                    "triage_timeout_sec": 120,
                    "workspace_dir": str(e2e.profile.workspace_dir),
                    "daily_brief_enabled": False,
                },
            ),
            seed=True,
        )

        e2e.transport.add_item(
            "gmail",
            _gmail_msg(
                "msg-full-gate-01",
                "Flight OZ102 gate changed to B12",
                "Boarding closes in 20 minutes.",
                "2026-12-22T09:05:00Z",
            ),
        )
        e2e.clock.advance(minutes=5)
        res = await asyncio.to_thread(e2e.runtime.kernel.wake_route, "personal")
        assert res.decision == "DELIVERED"

        await _wait_until(
            lambda: any("Waltz briefing:" in m["content"] for m in e2e.sent_messages),
            timeout=30.0,
            what="real AIAgent final briefing after Full Triage",
        )

        diag = e2e.server.diagnostics()
        assert diag["full_direct_turns"] + diag["full_bridge_turns"] == 1
        assert diag["tool_result_verified"] == 1
        assert diag["wake_direct_turns"] + diag["wake_bridge_turns"] == 1
        assert diag["wake_final_turns"] == 1
        assert diag["errors"] == []

        evidence_recorder.record(
            "test_e2e_03_full_wake",
            {
                "decision": res.decision,
                "channel_reply": e2e.sent_messages[-1]["content"],
            },
        )

    assert profile_ref is not None
    assert_no_profile_gateway_running(
        profile_ref,
        hermes_src=compat_config.hermes_src,
        hermes_python=compat_config.hermes_python,
    )


@pytest.mark.asyncio
async def test_e2e_04_triage_fault_recovery(
    compat_config: CompatConfig,
    ollama_server: tuple[FakeOllamaServer, OllamaModelInfo],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[TRG-AC-003] Fake LLM 500 & malformed JSON -> TRIAGE_ERROR uncommitted -> next poll retries & delivers."""
    server, _ = ollama_server
    async with _e2e_harness(
        compat_config=compat_config,
        server=server,
        tmp_path=tmp_path,
        name="e2e-04-triage-fault",
        monkeypatch=monkeypatch,
    ) as e2e:
        e2e.bind_route(
            RouteConfig(
                route_id="personal",
                session_key=e2e.session_key,
                sources=("gmail",),
                poll_interval_sec=60,
                settings={"triage_mode": "light", "daily_brief_enabled": False},
            ),
            seed=True,
        )

        e2e.transport.add_item(
            "gmail",
            _gmail_msg(
                "msg-fault-01",
                "Urgent server alert",
                "Database failover required.",
                "2026-12-22T09:05:00Z",
            ),
        )

        # Attempt 1: HTTP 500 -> TRIAGE_ERROR, item stays uncommitted, zero channel messages.
        e2e.server.queue_fault("http_500")
        e2e.clock.advance(minutes=2)
        res_500 = await asyncio.to_thread(e2e.runtime.kernel.wake_route, "personal")
        assert res_500.decision == "TRIAGE_ERROR"
        assert e2e.sent_messages == []

        # Attempt 2: Malformed JSON -> TRIAGE_ERROR, still uncommitted.
        e2e.server.queue_fault("malformed_json")
        e2e.clock.advance(minutes=2)
        res_bad = await asyncio.to_thread(e2e.runtime.kernel.wake_route, "personal")
        assert res_bad.decision == "TRIAGE_ERROR"
        assert e2e.sent_messages == []

        # Attempt 3: Normal response -> retries uncommitted item and delivers to RecordingChannel.
        e2e.clock.advance(minutes=2)
        res_ok = await asyncio.to_thread(e2e.runtime.kernel.wake_route, "personal")
        assert res_ok.decision == "DELIVERED"

        await _wait_until(
            lambda: any("Waltz briefing:" in m["content"] for m in e2e.sent_messages),
            timeout=25.0,
            what="real AIAgent briefing after triage fault recovery",
        )
        assert e2e.server.errors == []

        evidence_recorder.record(
            "test_e2e_04_triage_fault",
            {
                "decisions": [res_500.decision, res_bad.decision, res_ok.decision],
                "channel_reply": e2e.sent_messages[-1]["content"],
            },
        )


@pytest.mark.asyncio
async def test_e2e_05_vanished_deleted_refetch_no_loop(
    compat_config: CompatConfig,
    ollama_server: tuple[FakeOllamaServer, OllamaModelInfo],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[SRC-AC-004] Vanished items with 404/429 refetch process once then return to SILENT without looping."""
    server, _ = ollama_server
    async with _e2e_harness(
        compat_config=compat_config,
        server=server,
        tmp_path=tmp_path,
        name="e2e-05-vanished",
        monkeypatch=monkeypatch,
    ) as e2e:
        e2e.transport.set_items(
            "googlecalendar",
            [
                _cal_event("evt-del-404", "Design Review"),
                _cal_event(
                    "evt-van-429", "Release Sync", "2026-12-22T15:00:00Z", "2026-12-22T15:30:00Z"
                ),
            ],
        )
        e2e.bind_route(
            RouteConfig(
                route_id="personal",
                session_key=e2e.session_key,
                sources=("googlecalendar",),
                poll_interval_sec=60,
                settings={
                    "triage_mode": "light",
                    "daily_brief_enabled": False,
                    "source_configs": {"googlecalendar": {"track_vanished": True}},
                },
            ),
            seed=True,
        )

        # Remove both events: one returns 404 (deleted), one returns 429 (vanished).
        e2e.transport.remove_item("googlecalendar", "evt-del-404", refetch_status=404)
        e2e.transport.remove_item("googlecalendar", "evt-van-429", refetch_status=429)

        e2e.clock.advance(minutes=5)
        res1 = await asyncio.to_thread(e2e.runtime.kernel.wake_route, "personal")
        assert res1.decision == "DELIVERED"

        await _wait_until(
            lambda: any("Waltz briefing:" in m["content"] for m in e2e.sent_messages),
            timeout=25.0,
            what="real AIAgent vanished/deleted briefing",
        )
        refetch_calls = [
            req
            for req in e2e.transport.execute_requests
            if req["tool"] == "GOOGLECALENDAR_EVENTS_GET"
        ]
        refetched_ids = {
            str(req["arguments"].get("event_id") or req["arguments"].get("eventId") or "")
            for req in refetch_calls
        }
        assert {"evt-del-404", "evt-van-429"}.issubset(refetched_ids), refetch_calls
        wake_payloads = e2e.server.diagnostics()["recorded_wake_payloads"]
        assert len(wake_payloads) == 1
        assert "deleted" in wake_payloads[0].lower()
        assert "vanished" in wake_payloads[0].lower()

        # Next poll must stay SILENT with zero extra LLM calls and zero new messages.
        before_calls = e2e.server.diagnostics()["request_counts"].get(
            "POST /v1/chat/completions", 0
        )
        before_msgs = len(e2e.sent_messages)
        e2e.clock.advance(minutes=5)
        res2 = await asyncio.to_thread(e2e.runtime.kernel.wake_route, "personal")
        assert res2.decision == "SILENT"
        assert (
            e2e.server.diagnostics()["request_counts"].get("POST /v1/chat/completions", 0)
            == before_calls
        )
        assert len(e2e.sent_messages) == before_msgs
        assert e2e.server.errors == []

        evidence_recorder.record(
            "test_e2e_05_vanished",
            {"first_decision": res1.decision, "second_decision": res2.decision},
        )


@pytest.mark.asyncio
async def test_e2e_06_outbox_retry_revoked_auto_actions(
    compat_config: CompatConfig,
    ollama_server: tuple[FakeOllamaServer, OllamaModelInfo],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[WAKE-AC-004] Failed inject_message -> revoke auto_actions -> outbox_retry excludes revoked rule."""
    server, _ = ollama_server
    async with _e2e_harness(
        compat_config=compat_config,
        server=server,
        tmp_path=tmp_path,
        name="e2e-06-revoked-auto-action",
        monkeypatch=monkeypatch,
    ) as e2e:
        e2e.bind_route(
            RouteConfig(
                route_id="personal",
                session_key=e2e.session_key,
                sources=("gmail",),
                poll_interval_sec=60,
                settings={
                    "triage_mode": "light",
                    "daily_brief_enabled": False,
                    "auto_actions": [
                        {
                            "id": "aa-1",
                            "title": "Archive airline alert",
                            "enabled": True,
                            "sources": ["gmail"],
                            "instruction": "REVOKED_AUTO_ACTION_TEXT",
                        }
                    ],
                },
            ),
            seed=True,
        )

        e2e.transport.add_item(
            "gmail",
            _gmail_msg("msg-aa-01", "Gate change", "Gate B12", "2026-12-22T09:05:00Z"),
        )

        # Force initial delivery failure so outbox row stays status='pending' with next_retry_at.
        delivery_adapter = e2e.runtime.kernel._delivery_adapter
        assert delivery_adapter is not None
        real_deliver = delivery_adapter.deliver
        fail_once = {"flag": True}

        def _flaky_deliver(session_key: str, content: str) -> bool:
            if fail_once["flag"]:
                fail_once["flag"] = False
                return False
            return real_deliver(session_key, content)

        monkeypatch.setattr(delivery_adapter, "deliver", _flaky_deliver)

        e2e.clock.advance(minutes=5)
        res_fail = await asyncio.to_thread(e2e.runtime.kernel.wake_route, "personal")
        assert res_fail.decision == "DELIVERY_FAILED"
        pending = e2e.runtime.store.list_outbox("personal", status="pending")
        assert len(pending) == 1
        assert pending[0].next_retry_at is not None

        # Revoke auto_actions before retry via real waltz_configure tool.
        from tools.registry import registry

        cfg_res = json.loads(
            str(
                registry.dispatch(
                    "waltz_configure",
                    {
                        "route_id": "personal",
                        "auto_actions": [
                            {
                                "id": "aa-1",
                                "title": "Archive airline alert",
                                "enabled": False,
                                "sources": ["gmail"],
                                "instruction": "REVOKED_AUTO_ACTION_TEXT",
                            }
                        ],
                    },
                )
            )
        )
        assert cfg_res["ok"] is True, cfg_res

        # Advance clock past retry backoff and trigger outbox drain via scheduler tick.
        e2e.clock.advance(minutes=10)
        await e2e.runtime.run_scheduler_tick()

        await _wait_until(
            lambda: any("Waltz briefing:" in m["content"] for m in e2e.sent_messages),
            timeout=25.0,
            what="real AIAgent briefing after outbox_retry",
        )

        reply = e2e.sent_messages[-1]["content"]
        assert "auto_actions=absent" in reply, f"Revoked auto_action leaked into reply: {reply!r}"
        assert e2e.runtime.store.list_outbox("personal", status="pending") == []
        recorded_payloads = e2e.server.diagnostics()["recorded_wake_payloads"]
        assert len(recorded_payloads) == 1
        assert "REVOKED_AUTO_ACTION_TEXT" not in recorded_payloads[0]
        assert e2e.server.errors == []

        evidence_recorder.record("test_e2e_06_revoked_auto_action", {"channel_reply": reply})


@pytest.mark.asyncio
async def test_e2e_07_durable_followup_timer_e2e(
    compat_config: CompatConfig,
    ollama_server: tuple[FakeOllamaServer, OllamaModelInfo],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[TMR-AC-003] waltz_followup -> due tick -> trigger=followup 2-step wake -> Real Agent -> Channel."""
    server, _ = ollama_server
    async with _e2e_harness(
        compat_config=compat_config,
        server=server,
        tmp_path=tmp_path,
        name="e2e-07-followup-timer",
        monkeypatch=monkeypatch,
    ) as e2e:
        import gateway.session_context as session_context
        from tools.registry import registry

        e2e.bind_route(
            RouteConfig(
                route_id="personal",
                session_key=e2e.session_key,
                sources=(),
                poll_interval_sec=0,
                settings={"triage_mode": "light", "daily_brief_enabled": False},
            ),
            seed=True,
        )

        tokens = session_context.set_session_vars(
            session_key=e2e.session_key, cwd=str(e2e.profile.workspace_dir)
        )
        try:
            followup_res = json.loads(
                str(
                    registry.dispatch(
                        "waltz_followup",
                        {"route_id": "personal", "title": "Check boarding pass", "delay": "15m"},
                    )
                )
            )
            assert followup_res["ok"] is True, followup_res
        finally:
            session_context.clear_session_vars(tokens)

        e2e.clock.advance(minutes=16)
        await e2e.runtime.run_scheduler_tick()

        await _wait_until(
            lambda: any("Waltz briefing:" in m["content"] for m in e2e.sent_messages),
            timeout=25.0,
            what="real AIAgent follow-up timer briefing",
        )

        reply = e2e.sent_messages[-1]["content"]
        assert "trigger=followup" in reply, reply
        diag = e2e.server.diagnostics()
        assert diag["light_turns"] == 0
        assert diag["wake_direct_turns"] + diag["wake_bridge_turns"] == 1
        assert diag["wake_final_turns"] == 1
        assert "Check boarding pass" in diag["recorded_wake_payloads"][0]
        assert diag["errors"] == []

        evidence_recorder.record("test_e2e_07_followup_timer", {"channel_reply": reply})
