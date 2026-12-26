"""Acceptance Test 2: Real upstream ``dispatch_connector_call`` from background thread & asyncio.to_thread.

Substitutes ONLY at the external HTTP response boundary (``ConnectorClient`` transport,
synthetic origin, and synthetic auth headers, plus portal rollout flag while preserving real
``load_config()`` reading ``tools.connectors.enabled`` from ``owner_home/config.yaml``).
All upstream Hermes connector parsing, vendor slug normalization, wire serialization,
schema validation, and structured error mapping execute unmodified with zero network access.
"""

from __future__ import annotations

import asyncio
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from compat.harness import (
    CompatConfig,
    EvidenceRecorder,
    create_isolated_profile,
    reset_hermes_inprocess_state,
)
from waltz.hermes_adapter.connector_port import HermesConnectorAdapter
from waltz.hermes_adapter.mcp_port import HermesMcpToolAdapter
from waltz.hermes_adapter.plugin_port import HermesPluginToolAdapter
from waltz.sources.gmail import GMAIL_FETCH_EMAILS_TOOL, GmailSource
from waltz.sources.googlecalendar import GOOGLECALENDAR_EVENTS_LIST_TOOL, GoogleCalendarSource


class _StaticClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now_utc(self) -> datetime:
        return self._current


@dataclass
class _SyntheticHTTPResponse:
    status_code: int
    payload: dict[str, Any]
    headers: dict[str, str]

    def json(self) -> dict[str, Any]:
        return self.payload


class _RecordingExternalBoundaryTransport:
    """In-memory Transport matching upstream ``ConnectorClient`` HTTP wire contract."""

    def __init__(self) -> None:
        self.schema_requests: list[dict[str, Any]] = []
        self.execute_requests: list[dict[str, Any]] = []
        self.mode: str = "ok"
        self.error_status: int = 409
        self.error_payload: dict[str, Any] = {}

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> _SyntheticHTTPResponse:
        from hermes_constants import get_hermes_home

        if url.endswith("/v1/connectors/schemas"):
            requested_tools = list((json or {}).get("tools") or [])
            self.schema_requests.append(
                {
                    "method": method,
                    "url": url,
                    "tools": requested_tools,
                    "authorization": (headers or {}).get("Authorization"),
                    "env_hermes_home": os.environ.get("HERMES_HOME", ""),
                    "resolved_hermes_home": str(get_hermes_home()),
                    "thread_name": threading.current_thread().name,
                    "thread_ident": threading.get_ident(),
                }
            )
            schemas: dict[str, Any] = {}
            for slug in requested_tools:
                if slug == "GMAIL_FETCH_EMAILS":
                    schemas[slug] = {
                        "connector": "gmail",
                        "tool": slug,
                        "description": "Synthetic Gmail fetch emails schema",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
                elif slug == "GOOGLECALENDAR_EVENTS_LIST":
                    schemas[slug] = {
                        "connector": "googlecalendar",
                        "tool": slug,
                        "description": "Synthetic Google Calendar events list schema",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
            return _SyntheticHTTPResponse(
                status_code=200,
                payload={"schemas": schemas, "notFound": [], "suggestions": {}},
                headers={"x-request-id": "req-compat-schemas-01"},
            )

        call = (json or {}).get("call") if isinstance(json, dict) else {}
        self.execute_requests.append(
            {
                "method": method,
                "url": url,
                "connector": call.get("connector") if isinstance(call, dict) else None,
                "tool": call.get("tool") if isinstance(call, dict) else None,
                "arguments": call.get("arguments") if isinstance(call, dict) else None,
                "authorization": (headers or {}).get("Authorization"),
                "env_hermes_home": os.environ.get("HERMES_HOME", ""),
                "resolved_hermes_home": str(get_hermes_home()),
                "thread_name": threading.current_thread().name,
                "thread_ident": threading.get_ident(),
            }
        )

        if self.mode == "error":
            return _SyntheticHTTPResponse(
                status_code=self.error_status,
                payload=self.error_payload,
                headers={"x-request-id": "req-compat-err-01"},
            )

        connector = call.get("connector", "") if isinstance(call, dict) else ""
        tool = call.get("tool", "") if isinstance(call, dict) else ""

        if connector == "gmail":
            data: dict[str, Any] = {
                "data": {
                    "messages": [
                        {
                            "messageId": "msg-compat-01",
                            "threadId": "thr-compat-01",
                            "subject": "Synthetic Connector Dispatch Check",
                            "sender": "sender@synthetic.example",
                            "messageTimestamp": "2026-12-16T12:00:00Z",
                            "preview": {"snippet": "Synthetic message body via transport seam."},
                        }
                    ]
                }
            }
        elif connector == "googlecalendar":
            data = {
                "data": {
                    "items": [
                        {
                            "id": "cal-compat-01",
                            "summary": "Synthetic Architecture Sync",
                            "status": "confirmed",
                            "updated": "2026-12-16T11:30:00Z",
                            "start": {"dateTime": "2026-12-16T15:00:00Z"},
                            "end": {"dateTime": "2026-12-16T15:30:00Z"},
                            "organizer": {"email": "org@synthetic.example"},
                        }
                    ]
                }
            }
        else:
            data = {"data": {"ok": True}}

        return _SyntheticHTTPResponse(
            status_code=200,
            payload={
                "result": {
                    "connector": connector,
                    "tool": tool,
                    "data": data,
                    "account": "synthetic-primary",
                }
            },
            headers={"x-request-id": "req-compat-ok-01"},
        )


def _wire_external_boundary(
    monkeypatch: pytest.MonkeyPatch,
    transport: _RecordingExternalBoundaryTransport,
) -> None:
    """Substitute ONLY the external HTTP boundary and portal rollout claim (never real network)."""
    import tools.connectors.gateway.bridge as bridge_mod
    import tools.connectors.gateway.client as client_mod
    import tools.connectors.gateway.config as cfg_mod

    monkeypatch.setattr(client_mod, "_default_transport", lambda: transport)
    monkeypatch.setattr(
        client_mod,
        "_default_endpoint_resolver",
        lambda: "http://127.0.0.1:1",
    )

    def _owner_header_provider(_url: str) -> dict[str, str]:
        from agent.secret_scope import get_secret
        from hermes_constants import get_hermes_home

        token = get_secret("COMPAT_CONNECTOR_AUTH_TOKEN")
        if not token:
            raise RuntimeError(
                f"Missing COMPAT_CONNECTOR_AUTH_TOKEN for active owner {get_hermes_home()}"
            )
        return {"Authorization": f"Bearer {token}"}

    monkeypatch.setattr(
        client_mod,
        "_default_header_provider",
        _owner_header_provider,
    )
    monkeypatch.setattr(cfg_mod, "managed_tools_rolled_out", lambda: True)
    monkeypatch.setattr(cfg_mod, "guest_identity_pending", lambda: False)
    monkeypatch.setattr(bridge_mod, "guest_identity_pending", lambda: False)
    # Prevent reading any ambient Nous provider state on disk and clear cached file schemas.
    import tools.connectors.gateway.files as files_mod
    import tools.managed_tool_gateway as mtg_mod

    monkeypatch.setattr(mtg_mod, "_read_nous_provider_state", lambda: None)
    files_mod._FILE_INPUTS.clear()


def test_02_connector_dispatch_background_thread_owner_home_and_structured_errors(
    compat_config: CompatConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[SRC-AC-006] Background thread dispatches through real dispatch_connector_call with owner_home and structured errors."""
    owner_profile = create_isolated_profile(
        tmp_path / "owner-profile",
        config=compat_config,
        install_plugin=False,
        enable_plugin=False,
        connectors_enabled=True,
    )
    ambient_profile = create_isolated_profile(
        tmp_path / "ambient-profile",
        config=compat_config,
        install_plugin=False,
        enable_plugin=False,
        connectors_enabled=False,
    )
    owner_token = "synthetic-owner-compat-token"
    ambient_token = "synthetic-ambient-compat-token"
    (owner_profile.hermes_home / ".env").write_text(
        f"COMPAT_CONNECTOR_AUTH_TOKEN={owner_token}\n",
        encoding="utf-8",
    )
    (ambient_profile.hermes_home / ".env").write_text(
        f"COMPAT_CONNECTOR_AUTH_TOKEN={ambient_token}\n",
        encoding="utf-8",
    )
    reset_hermes_inprocess_state(ambient_profile.hermes_home, ambient_profile.home_dir)
    monkeypatch.setenv("COMPAT_CONNECTOR_AUTH_TOKEN", ambient_token)

    transport = _RecordingExternalBoundaryTransport()
    _wire_external_boundary(monkeypatch, transport)

    adapter = HermesConnectorAdapter(owner_home=owner_profile.hermes_home)
    clock = _StaticClock(datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC))
    gmail = GmailSource(adapter, clock=clock, max_results=5)
    gcal = GoogleCalendarSource(adapter, clock=clock, max_results=5)

    # 1. Execute real Waltz sources from a dedicated background thread while ambient HERMES_HOME
    # points to a different profile (which even has connectors disabled).
    main_ident = threading.get_ident()
    thread_results: dict[str, Any] = {}

    def _worker() -> None:
        gmail_items, gmail_err = gmail.poll()
        cal_items, cal_err = gcal.poll()
        thread_results["gmail"] = (gmail_items, gmail_err)
        thread_results["gcal"] = (cal_items, cal_err)

    worker = threading.Thread(target=_worker, name="compat-connector-bg")
    worker.start()
    worker.join(timeout=30.0)
    assert not worker.is_alive(), "Background connector thread timed out"

    # Ambient HERMES_HOME must be cleanly restored after owner_home scoping.
    assert os.environ["HERMES_HOME"] == str(ambient_profile.hermes_home)

    gmail_items, gmail_err = thread_results["gmail"]
    cal_items, cal_err = thread_results["gcal"]
    assert gmail_err is None, f"Unexpected gmail poll error: {gmail_err}"
    assert cal_err is None, f"Unexpected googlecalendar poll error: {cal_err}"
    assert len(gmail_items) == 1 and gmail_items[0].item_id == "msg-compat-01"
    assert len(cal_items) == 1 and cal_items[0].item_id == "cal-compat-01"

    assert len(transport.schema_requests) == 2
    assert len(transport.execute_requests) == 2
    for schema_req in transport.schema_requests:
        assert schema_req["env_hermes_home"] == str(ambient_profile.hermes_home)
        assert schema_req["resolved_hermes_home"] == str(owner_profile.hermes_home)
        assert schema_req["authorization"] == f"Bearer {owner_token}"

    gmail_req, cal_req = transport.execute_requests[0], transport.execute_requests[1]
    assert gmail_req["thread_ident"] != main_ident
    assert gmail_req["thread_name"] == "compat-connector-bg"
    assert gmail_req["connector"] == "gmail"
    assert gmail_req["tool"] == "GMAIL_FETCH_EMAILS"
    assert gmail_req["env_hermes_home"] == str(ambient_profile.hermes_home)
    assert gmail_req["resolved_hermes_home"] == str(owner_profile.hermes_home)
    assert gmail_req["authorization"] == f"Bearer {owner_token}"

    assert cal_req["connector"] == "googlecalendar"
    assert cal_req["tool"] == "GOOGLECALENDAR_EVENTS_LIST"
    assert cal_req["env_hermes_home"] == str(ambient_profile.hermes_home)
    assert cal_req["resolved_hermes_home"] == str(owner_profile.hermes_home)
    assert cal_req["authorization"] == f"Bearer {owner_token}"

    # 2. Structured error propagation from external HTTP boundary through real dispatch_connector_call.
    transport.mode = "error"
    transport.error_status = 409
    transport.error_payload = {
        "code": "CONNECTION_EXPIRED",
        "message": "Synthetic Gmail OAuth token expired.",
        "connector": "gmail",
    }
    err_resp = adapter.call_readonly(
        GMAIL_FETCH_EMAILS_TOOL,
        {"user_id": "me", "max_results": 1},
        "compat-err-call-01",
    )
    assert "error" in err_resp and isinstance(err_resp["error"], dict)
    assert err_resp["error"]["code"] == "CONNECTION_EXPIRED"
    assert "expired" in err_resp["error"]["message"].lower()

    # 3. Negative control: mutating connector tool rejected by read-only policy BEFORE transport.
    count_before_denied = len(transport.execute_requests)
    denied_resp = adapter.call_readonly(
        "connectors__gmail__SEND_EMAIL",
        {"to": "nobody@synthetic.example"},
        "compat-denied-call-01",
    )
    assert denied_resp["error"]["code"] == "POLICY_DENIED"
    assert len(transport.execute_requests) == count_before_denied

    # 4. Negative control: when owner_home disables connectors in config.yaml, real
    # connectors_available() fails closed with TOOL_NOT_FOUND and zero transport calls.
    disabled_adapter = HermesConnectorAdapter(owner_home=ambient_profile.hermes_home)
    transport.mode = "ok"
    count_before_disabled = len(transport.execute_requests)
    disabled_resp = disabled_adapter.call_readonly(
        GMAIL_FETCH_EMAILS_TOOL,
        {"user_id": "me", "max_results": 1},
        "compat-disabled-call-01",
    )
    assert disabled_resp["error"]["code"] == "TOOL_NOT_FOUND"
    assert len(transport.execute_requests) == count_before_disabled

    evidence_recorder.record(
        "test_02_connector_background_thread",
        {
            "gmail_tool_sent": gmail_req["tool"],
            "googlecalendar_tool_sent": cal_req["tool"],
            "owner_home_verified": True,
            "structured_error_code": err_resp["error"]["code"],
            "policy_denied_code": denied_resp["error"]["code"],
            "disabled_config_error_code": disabled_resp["error"]["code"],
        },
    )


@pytest.mark.asyncio
async def test_02_connector_dispatch_via_asyncio_to_thread(
    compat_config: CompatConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """``asyncio.to_thread`` dispatches through real ``dispatch_connector_call`` and returns parsed response."""
    owner_profile = create_isolated_profile(
        tmp_path / "async-owner",
        config=compat_config,
        install_plugin=False,
        enable_plugin=False,
        connectors_enabled=True,
    )
    async_owner_token = "synthetic-async-owner-compat-token"
    (owner_profile.hermes_home / ".env").write_text(
        f"COMPAT_CONNECTOR_AUTH_TOKEN={async_owner_token}\n",
        encoding="utf-8",
    )
    reset_hermes_inprocess_state(owner_profile.hermes_home, owner_profile.home_dir)
    monkeypatch.setenv("COMPAT_CONNECTOR_AUTH_TOKEN", async_owner_token)

    transport = _RecordingExternalBoundaryTransport()
    _wire_external_boundary(monkeypatch, transport)

    adapter = HermesConnectorAdapter(owner_home=owner_profile.hermes_home)
    loop_thread_ident = threading.get_ident()

    gmail_resp = await asyncio.to_thread(
        adapter.call_readonly,
        GMAIL_FETCH_EMAILS_TOOL,
        {"user_id": "me", "max_results": 5},
        "compat-async-gmail-01",
    )
    cal_resp = await asyncio.to_thread(
        adapter.call_readonly,
        GOOGLECALENDAR_EVENTS_LIST_TOOL,
        {"calendarId": "primary", "maxResults": 5},
        "compat-async-gcal-01",
    )

    assert "error" not in gmail_resp, f"Unexpected error: {gmail_resp}"
    assert "error" not in cal_resp, f"Unexpected error: {cal_resp}"
    assert gmail_resp["account"] == "synthetic-primary"
    assert gmail_resp["response"]["data"]["messages"][0]["messageId"] == "msg-compat-01"
    assert cal_resp["response"]["data"]["items"][0]["id"] == "cal-compat-01"

    assert len(transport.schema_requests) == 2
    assert len(transport.execute_requests) == 2
    assert all(req["thread_ident"] != loop_thread_ident for req in transport.execute_requests)
    assert [req["tool"] for req in transport.execute_requests] == [
        "GMAIL_FETCH_EMAILS",
        "GOOGLECALENDAR_EVENTS_LIST",
    ]
    assert all(
        req["env_hermes_home"] == str(owner_profile.hermes_home)
        for req in transport.execute_requests
    )
    assert all(
        req["resolved_hermes_home"] == str(owner_profile.hermes_home)
        for req in transport.execute_requests
    )
    assert all(
        req["authorization"] == f"Bearer {async_owner_token}"
        for req in (*transport.schema_requests, *transport.execute_requests)
    )

    evidence_recorder.record(
        "test_02_connector_asyncio_to_thread",
        {
            "tools_sent": [req["tool"] for req in transport.execute_requests],
            "ran_off_event_loop_thread": True,
            "owner_home_verified": True,
        },
    )


def test_02_mcp_allowlist_default_deny_and_multiprofile_isolation(
    compat_config: CompatConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[SEC-AC-003] Real ``PluginContext.call_mcp`` enforces per-profile ``mcp_allowlist`` and maps denial to ``POLICY_DENIED``."""
    import json

    import hermes_cli.plugins as plugins_mod
    import tools.mcp.handlers as mcp_handlers
    from hermes_yaml import safe_dump, safe_load

    profile_a = create_isolated_profile(
        tmp_path / "mcp-profile-a",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
    )
    profile_b = create_isolated_profile(
        tmp_path / "mcp-profile-b",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
    )

    # Grant github server in profile A only; profile B stays default-deny.
    cfg_a_path = profile_a.hermes_home / "config.yaml"
    cfg_a = safe_load(cfg_a_path.read_text(encoding="utf-8")) or {}
    cfg_a.setdefault("plugins", {}).setdefault("entries", {}).setdefault("hermes-waltz", {})[
        "mcp_allowlist"
    ] = ["github"]
    cfg_a_path.write_text(safe_dump(cfg_a, sort_keys=False), encoding="utf-8")

    # Substitute only the external MCP transport handler so zero network/subprocess is required.
    observed_calls: list[tuple[str, str, dict[str, Any]]] = []

    def _fake_make_tool_handler(server: str, tool: str, timeout: float = 30.0) -> Any:
        del timeout

        def _handler(args: dict[str, Any]) -> str:
            observed_calls.append((server, tool, dict(args)))
            return json.dumps({"result": [{"id": "n-1", "title": "Synthetic PR"}]})

        return _handler

    monkeypatch.setattr(mcp_handlers, "_make_tool_handler", _fake_make_tool_handler)

    reset_hermes_inprocess_state(profile_a.hermes_home, profile_a.home_dir)
    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile_a.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager_a = plugins_mod.get_plugin_manager()
    manager_b = plugins_mod.PluginManager(scope_key=str(profile_b.hermes_home))
    try:
        loaded = manager_a._plugins["hermes-waltz"]
        # Each profile owns its own PluginManager/PluginContext; Hermes v1.1+
        # pins call_mcp() to self._manager.owner_home via _plugin_home_scope.
        ctx_a = plugins_mod.PluginContext(loaded.manifest, manager_a)
        ctx_b = plugins_mod.PluginContext(loaded.manifest, manager_b)

        adapter_a = HermesMcpToolAdapter(ctx=ctx_a, owner_home=profile_a.hermes_home)
        adapter_b = HermesMcpToolAdapter(ctx=ctx_b, owner_home=profile_b.hermes_home)

        ok_resp = adapter_a.call_readonly(
            "github",
            "list_notifications",
            {"perPage": 5},
            "compat-mcp-a",
        )
        assert ok_resp == {"ok": True, "result": [{"id": "n-1", "title": "Synthetic PR"}]}

        denied_resp = adapter_b.call_readonly(
            "github",
            "list_notifications",
            {"perPage": 5},
            "compat-mcp-b",
        )
        assert denied_resp["ok"] is False
        assert denied_resp["error"]["code"] == "POLICY_DENIED"
        assert len(observed_calls) == 1
    finally:
        manager_a.unload(None)

    evidence_recorder.record(
        "test_02_mcp_allowlist_multiprofile",
        {
            "profile_a_allowed": True,
            "profile_b_denied_code": denied_resp["error"]["code"],
            "external_calls": len(observed_calls),
        },
    )


def test_02_plugin_tool_dispatch_real_context(
    compat_config: CompatConfig,
    tmp_path: Path,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Real ``PluginContext.dispatch_tool`` works through ``HermesPluginToolAdapter`` while blocking ``mcp_*``."""
    import json

    import hermes_cli.plugins as plugins_mod

    profile = create_isolated_profile(
        tmp_path / "plugin-dispatch",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
    )
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)
    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager = plugins_mod.get_plugin_manager()
    try:
        loaded = manager._plugins["hermes-waltz"]
        ctx = plugins_mod.PluginContext(loaded.manifest, manager)

        def _compat_list_items(args: dict[str, Any], **kwargs: Any) -> str:
            del kwargs
            return json.dumps({"items": [{"id": "p-1", "title": f"Limit {args.get('limit')}"}]})

        ctx.register_tool(
            name="compat_list_items",
            toolset="compat",
            schema={
                "name": "compat_list_items",
                "description": "Synthetic read-only plugin tool for compat verification.",
                "parameters": {"type": "object", "properties": {"limit": {"type": "integer"}}},
            },
            handler=_compat_list_items,
        )

        adapter = HermesPluginToolAdapter(ctx=ctx, owner_home=profile.hermes_home)
        ok_resp = adapter.call_readonly("compat_list_items", {"limit": 3}, "compat-plugin-1")
        assert ok_resp == {"items": [{"id": "p-1", "title": "Limit 3"}]}

        blocked_mcp = adapter.call_readonly("mcp_github_list_notifications", {}, "compat-plugin-2")
        assert blocked_mcp["ok"] is False
        assert blocked_mcp["error"]["code"] == "POLICY_DENIED"
    finally:
        manager.unload(None)

    evidence_recorder.record(
        "test_02_plugin_tool_dispatch",
        {
            "plugin_tool_ok": True,
            "mcp_prefix_blocked_code": blocked_mcp["error"]["code"],
        },
    )
