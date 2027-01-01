"""Unit tests for waltz.hermes_adapter.tools_config."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest import mock

from tests.waltz.hermes_adapter._fakes import StubPluginContext
from waltz.hermes_adapter.filter_port import WALTZ_FULL_TRIAGE_ACTIVE_ENV
from waltz.hermes_adapter.plugin import WaltzPluginRuntime
from waltz.hermes_adapter.tools_config import is_full_triage_active


def test_is_full_triage_active_parses_env_flags() -> None:
    for falsy in ("", "0", "false", "FALSE", "no", "  No "):
        with mock.patch.dict(os.environ, {WALTZ_FULL_TRIAGE_ACTIVE_ENV: falsy}, clear=False):
            assert is_full_triage_active() is False
    for truthy in ("1", "true", "yes"):
        with mock.patch.dict(os.environ, {WALTZ_FULL_TRIAGE_ACTIVE_ENV: truthy}, clear=False):
            assert is_full_triage_active() is True


def test_handle_bind_returns_invalid_source_config_on_source_setup_error(tmp_path: Path) -> None:
    ctx = StubPluginContext(tmp_path)
    runtime = WaltzPluginRuntime(ctx)
    runtime.register_tools()
    try:
        with mock.patch.object(
            runtime, "_configure_route_sources", side_effect=ValueError("bad source spec")
        ):
            resp = json.loads(
                runtime.handle_bind(
                    {
                        "route_id": "personal",
                        "session_key": "discord:chan-1",
                        "sources": ["gmail"],
                        "seed": False,
                    }
                )
            )
        assert resp == {
            "ok": False,
            "error": "INVALID_SOURCE_CONFIG",
            "message": "bad source spec",
        }
    finally:
        runtime.close()


def test_handle_bind_and_configure_enforce_full_triage_write_boundary(tmp_path: Path) -> None:
    ctx = StubPluginContext(tmp_path)
    runtime = WaltzPluginRuntime(ctx)
    runtime.register_tools()
    try:
        bind_ok = json.loads(
            runtime.handle_bind(
                {
                    "route_id": "personal",
                    "session_key": "discord:chan-1",
                    "seed": False,
                }
            )
        )
        assert bind_ok["ok"] is True

        with mock.patch.dict(os.environ, {WALTZ_FULL_TRIAGE_ACTIVE_ENV: "1"}, clear=False):
            bind_blocked = json.loads(runtime.handle_bind({"route_id": "personal"}))
            cfg_blocked = json.loads(
                runtime.handle_configure({"route_id": "personal", "triage_enabled": False})
            )
        assert bind_blocked["error"] == "FULL_TRIAGE_FORBIDDEN"
        assert cfg_blocked["error"] == "FULL_TRIAGE_FORBIDDEN"

        bad_route = json.loads(runtime.handle_configure({"route_id": "missing"}))
        assert bad_route["error"] == "UNKNOWN_ROUTE"

        bad_arg = json.loads(runtime.handle_configure({"route_id": ""}))
        assert bad_arg["error"] == "INVALID_ARGUMENT"

        updated = json.loads(
            runtime.handle_configure({"route_id": "personal", "triage_enabled": False})
        )
        assert updated["ok"] is True
        assert updated["route"]["settings"]["triage_enabled"] is False
    finally:
        runtime.close()


def test_handle_bind_resolves_triage_context_detail_before_seed_and_configure_rebuilds_live(
    tmp_path: Path,
) -> None:
    long_preview = "X" * 700

    class StubGmailConnector:
        def call_readonly(self, tool: str, arguments: dict, call_id: str) -> dict:
            del tool, arguments, call_id
            return {
                "response": {
                    "successful": True,
                    "data": {
                        "messages": [
                            {
                                "id": "msg-seed",
                                "subject": "Seeded",
                                "messageTimestamp": "2026-12-20T09:00:00Z",
                                "preview": long_preview,
                            }
                        ]
                    },
                }
            }

    ctx = StubPluginContext(
        tmp_path,
        config={"default_triage_context_detail": "high"},
    )
    runtime = WaltzPluginRuntime(ctx, connector=StubGmailConnector())
    runtime.register_tools()
    try:
        bind_resp = json.loads(
            runtime.handle_bind(
                {
                    "route_id": "personal",
                    "session_key": "discord:chan-1",
                    "sources": ["gmail"],
                    "seed": True,
                }
            )
        )
        assert bind_resp["ok"] is True
        seeded = runtime.store.get_inbox_event("personal", "gmail", "msg-seed")
        assert seeded is not None
        # Initial seed=True poll must already use the 'high' (800-char) snippet cap!
        assert len(seeded.metadata["snippet"]) == 700

        # Switching to 'low' via waltz_configure triggers live source rebuild via signature change.
        cfg_resp = json.loads(
            runtime.handle_configure(
                {
                    "route_id": "personal",
                    "triage_context_detail": "low",
                }
            )
        )
        assert cfg_resp["ok"] is True
        assert cfg_resp["route"]["settings"]["triage_context_detail"] == "low"
        adapters = runtime.kernel._sources_by_route["personal"]
        items, err = adapters[0].poll()
        assert err is None
        assert len(items[0].metadata["snippet"]) == 200
    finally:
        runtime.close()


def test_handle_bind_rejects_invalid_triage_context_detail_and_preserves_existing_setting(
    tmp_path: Path,
) -> None:
    ctx = StubPluginContext(tmp_path)
    runtime = WaltzPluginRuntime(ctx)
    runtime.register_tools()
    try:
        bad_initial = json.loads(
            runtime.handle_bind(
                {
                    "route_id": "personal",
                    "session_key": "discord:chan-1",
                    "triage_context_detail": "typo",
                    "seed": False,
                }
            )
        )
        assert bad_initial["ok"] is False
        assert bad_initial["error"] == "INVALID_ARGUMENT"
        assert runtime.store.get_route("personal") is None

        bind_ok = json.loads(
            runtime.handle_bind(
                {
                    "route_id": "personal",
                    "session_key": "discord:chan-1",
                    "triage_context_detail": "high",
                    "seed": False,
                }
            )
        )
        assert bind_ok["ok"] is True
        route_before = runtime.store.get_route("personal")
        assert route_before is not None
        assert route_before.settings["triage_context_detail"] == "high"

        rebind_bad = json.loads(
            runtime.handle_bind(
                {
                    "route_id": "personal",
                    "session_key": "discord:chan-1",
                    "triage_context_detail": "typo",
                    "seed": False,
                }
            )
        )
        assert rebind_bad["ok"] is False
        assert rebind_bad["error"] == "INVALID_ARGUMENT"

        route_after = runtime.store.get_route("personal")
        assert route_after is not None
        assert route_after.settings["triage_context_detail"] == "high"
    finally:
        runtime.close()
