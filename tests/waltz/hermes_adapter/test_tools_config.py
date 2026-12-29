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
