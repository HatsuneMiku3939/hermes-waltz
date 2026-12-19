"""Direct unit contract tests for hermes_adapter config parsing and source specs."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tests.waltz.hermes_adapter._fakes import (
    StubPluginContext,
)
from waltz.hermes_adapter import (
    HermesTriageFilter,
    WaltzPluginRuntime,
)
from waltz.hermes_adapter.config import (
    _build_source_specs,
    _normalize_routes_config,
    _parse_default_triage_mode,
    _parse_default_triage_timeout_sec,
    _parse_hermes_bin,
    _parse_max_concurrent_routes,
    _parse_retention_days,
    _source_config_signature,
)


class TestAdapterConfigContract(unittest.TestCase):
    def test_parsers_handle_defaults_and_clamping(self) -> None:
        self.assertEqual(_parse_hermes_bin(None), "hermes")
        self.assertEqual(_parse_hermes_bin("  /usr/bin/hermes  "), "/usr/bin/hermes")
        self.assertEqual(_parse_default_triage_mode(None), "light")
        self.assertEqual(_parse_default_triage_mode("FULL"), "full")
        self.assertEqual(_parse_default_triage_mode("invalid"), "light")
        self.assertEqual(_parse_default_triage_timeout_sec(None), 300)
        self.assertEqual(_parse_default_triage_timeout_sec(True), 300)
        self.assertEqual(_parse_default_triage_timeout_sec(5), 10)
        self.assertEqual(_parse_default_triage_timeout_sec(99999), 1800)
        self.assertEqual(_parse_max_concurrent_routes(None), 4)
        self.assertEqual(_parse_max_concurrent_routes(0), 1)
        self.assertEqual(_parse_max_concurrent_routes(99), 16)
        self.assertEqual(_parse_retention_days(None), 30)
        self.assertEqual(_parse_retention_days(0), 0)
        self.assertEqual(_parse_retention_days(-5), 0)

    def test_normalize_routes_and_source_specs_signature(self) -> None:
        self.assertEqual(_normalize_routes_config("invalid"), {})
        self.assertEqual(
            _normalize_routes_config({" personal ": {"x": 1}, "bad": "not-a-dict"}),
            {"personal": {"x": 1}},
        )
        specs = _build_source_specs(
            ["gmail", "googlecalendar"],
            {"gmail": {"query": "in:inbox"}},
        )
        self.assertEqual(specs, [{"query": "in:inbox", "type": "gmail"}, "googlecalendar"])
        sig1 = _source_config_signature(
            ("gmail", "googlecalendar"),
            {"gmail": {"query": "in:inbox"}},
            [{"name": "custom_one"}],
        )
        sig2 = _source_config_signature(
            ("gmail", "googlecalendar"),
            {"gmail": {"query": "in:inbox"}},
            [{"name": "custom_one"}],
        )
        self.assertEqual(sig1, sig2)


class TestAdapterConfigWiring(unittest.TestCase):
    def test_global_plugin_config_defaults_applied_to_filter_and_waltz_bind(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(
                Path(tmpdir),
                config={
                    "default_triage_mode": "full",
                    "default_triage_timeout_sec": 420,
                    "default_daily_brief_enabled": False,
                    "default_daily_brief_time": "07:30",
                    "hermes_bin": "/usr/local/bin/hermes",
                },
            )
            runtime = WaltzPluginRuntime(ctx)
            try:
                self.assertIsInstance(runtime.filter_port, HermesTriageFilter)
                assert runtime.filter_port is not None
                self.assertEqual(runtime.filter_port._hermes_bin, "/usr/local/bin/hermes")
                self.assertEqual(runtime.filter_port._full_timeout_sec, 420.0)

                bind_resp = json.loads(
                    runtime.handle_bind(
                        {
                            "route_id": "personal",
                            "session_key": "discord:channel:999",
                            "seed": False,
                        }
                    )
                )
                self.assertTrue(bind_resp["ok"])
                self.assertEqual(bind_resp["daily_brief_time"], "07:30")

                route = runtime.store.get_route("personal")
                self.assertIsNotNone(route)
                assert route is not None
                self.assertEqual(route.daily_brief_time, "07:30")
                self.assertFalse(route.settings["daily_brief_enabled"])
                self.assertEqual(route.settings["triage_mode"], "full")
                self.assertEqual(route.settings["triage_timeout_sec"], 420)

                # Re-binding an existing route preserves its existing settings even if
                # global defaults are changed on a subsequent runtime.
                ctx_changed = StubPluginContext(
                    Path(tmpdir),
                    config={
                        "default_triage_mode": "light",
                        "default_triage_timeout_sec": 120,
                        "default_daily_brief_enabled": True,
                        "default_daily_brief_time": "09:00",
                    },
                )
                runtime2 = WaltzPluginRuntime(ctx_changed)
                try:
                    rebind_resp = json.loads(
                        runtime2.handle_bind(
                            {
                                "route_id": "personal",
                                "session_key": "discord:channel:999",
                                "seed": False,
                            }
                        )
                    )
                    self.assertTrue(rebind_resp["ok"])
                    self.assertEqual(rebind_resp["daily_brief_time"], "07:30")
                    preserved = runtime2.store.get_route("personal")
                    assert preserved is not None
                    self.assertEqual(preserved.daily_brief_time, "07:30")
                    self.assertFalse(preserved.settings["daily_brief_enabled"])
                    self.assertEqual(preserved.settings["triage_mode"], "full")
                    self.assertEqual(preserved.settings["triage_timeout_sec"], 420)

                    # Invalid global defaults fall back to 'light' and 300 on a new route.
                    ctx_invalid = StubPluginContext(
                        Path(tmpdir),
                        config={
                            "default_triage_mode": "invalid-mode",
                            "default_triage_timeout_sec": "not-an-int",
                            "default_daily_brief_time": "99:99",
                        },
                    )
                    runtime3 = WaltzPluginRuntime(ctx_invalid)
                    try:
                        self.assertIsNotNone(runtime3.filter_port)
                        assert runtime3.filter_port is not None
                        self.assertEqual(runtime3.filter_port._full_timeout_sec, 300.0)
                        fallback_resp = json.loads(
                            runtime3.handle_bind(
                                {
                                    "route_id": "work",
                                    "session_key": "discord:channel:1000",
                                    "seed": False,
                                }
                            )
                        )
                        self.assertTrue(fallback_resp["ok"])
                        self.assertIsNone(fallback_resp["daily_brief_time"])
                        work_route = runtime3.store.get_route("work")
                        assert work_route is not None
                        self.assertTrue(work_route.settings["daily_brief_enabled"])
                        self.assertEqual(work_route.settings["triage_mode"], "light")
                        self.assertEqual(work_route.settings["triage_timeout_sec"], 300)
                    finally:
                        runtime3.close()
                finally:
                    runtime2.close()
            finally:
                runtime.close()

    def test_max_concurrent_routes_clamping_and_plugin_yaml_wiring(self) -> None:
        plugin_yaml_text = (Path(__file__).resolve().parents[3] / "plugin.yaml").read_text(
            encoding="utf-8"
        )
        self.assertIn("max_concurrent_routes:", plugin_yaml_text)
        self.assertRegex(
            plugin_yaml_text,
            r"max_concurrent_routes:\s*\n\s*type:\s*int\s*\n\s*default:\s*4",
        )

        cases: list[tuple[dict[str, Any], int | None, int]] = [
            ({}, None, 4),
            ({"max_concurrent_routes": 8}, None, 8),
            ({"max_concurrent_routes": 0}, None, 1),
            ({"max_concurrent_routes": -5}, None, 1),
            ({"max_concurrent_routes": 99}, None, 16),
            ({"max_concurrent_routes": "not-an-int"}, None, 4),
            ({"max_concurrent_routes": True}, None, 4),
            ({"max_concurrent_routes": 8}, 2, 2),
            ({"max_concurrent_routes": 8}, 0, 1),
            ({"max_concurrent_routes": 8}, 32, 16),
        ]
        for cfg, explicit, expected in cases:
            with tempfile.TemporaryDirectory() as tmpdir:
                ctx = StubPluginContext(Path(tmpdir), config=cfg)
                runtime = WaltzPluginRuntime(ctx, max_concurrent_routes=explicit)
                try:
                    self.assertEqual(
                        runtime._max_concurrent_routes,
                        expected,
                        msg=f"cfg={cfg!r}, explicit={explicit!r}",
                    )
                finally:
                    runtime.close()

    def test_retention_days_config_parsing_and_plugin_yaml_wiring(self) -> None:
        plugin_yaml_text = (Path(__file__).resolve().parents[3] / "plugin.yaml").read_text(
            encoding="utf-8"
        )
        self.assertIn("retention_days:", plugin_yaml_text)
        self.assertRegex(
            plugin_yaml_text,
            r"retention_days:\s*\n\s*type:\s*int\s*\n\s*default:\s*30",
        )

        cases: list[tuple[dict[str, Any], int | None, int]] = [
            ({}, None, 30),
            ({"retention_days": 14}, None, 14),
            ({"retention_days": 0}, None, 0),
            ({"retention_days": -7}, None, 0),
            ({"retention_days": "invalid"}, None, 30),
            ({"retention_days": True}, None, 30),
            ({"retention_days": 14}, 7, 7),
            ({"retention_days": 14}, 0, 0),
            ({"retention_days": 14}, -3, 0),
        ]
        for cfg, explicit, expected in cases:
            with tempfile.TemporaryDirectory() as tmpdir:
                ctx = StubPluginContext(Path(tmpdir), config=cfg)
                runtime = WaltzPluginRuntime(ctx, retention_days=explicit)
                try:
                    self.assertEqual(
                        runtime._retention_days,
                        expected,
                        msg=f"cfg={cfg!r}, explicit={explicit!r}",
                    )
                finally:
                    runtime.close()


if __name__ == "__main__":
    unittest.main()
