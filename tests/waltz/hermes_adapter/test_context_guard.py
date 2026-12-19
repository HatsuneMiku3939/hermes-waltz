"""Offline unit tests for waltz.hermes_adapter and root plugin entrypoint."""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

from tests.waltz.hermes_adapter._fakes import (
    FakeClock,
    StubLLMResponse,
    StubPluginContext,
)
from tests.waltz.hermes_adapter.test_profile_scope import FakeHermesRuntime
from waltz.hermes_adapter import (
    WaltzPluginRuntime,
    register,
    resolve_active_db_path,
)
from waltz.kernel.models import RouteConfig
from waltz.kernel.store import WaltzStore


class TestContextGuard(unittest.TestCase):
    def test_runtime_uses_public_storage_under_plugin_data_and_migrates_legacy_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            hermes_home = root / "hermes-home"
            external_data = root / "external-data"

            with mock.patch.dict(os.environ, {"HERMES_HOME": str(hermes_home)}, clear=False):
                # Temp data_dir outside HERMES_HOME without owner_home stays in external_data.
                ctx_external = StubPluginContext(external_data)
                rt_external = WaltzPluginRuntime(ctx_external)
                rt_external.close()
                self.assertTrue((external_data / "waltz.db").is_file())
                self.assertIsNone(resolve_active_db_path(hermes_home=hermes_home))

                # data_dir under HERMES_HOME but outside plugin-data stays in that directory.
                non_plugin_data = hermes_home / "custom-subdir"
                ctx_non_plugin = StubPluginContext(non_plugin_data)
                rt_non_plugin = WaltzPluginRuntime(ctx_non_plugin)
                rt_non_plugin.close()
                self.assertTrue((non_plugin_data / "waltz.db").is_file())
                self.assertIsNone(resolve_active_db_path(hermes_home=hermes_home))

                # data_dir inside HERMES_HOME/plugin-data migrates legacy DB into
                # plugin-data/hermes-waltz/waltz.db without writing any pointer file.
                under_home_data = hermes_home / "plugin-data" / "agent-plugin-hermes-waltz-1234"
                legacy_db = under_home_data / "waltz.db"
                with WaltzStore(legacy_db) as legacy_store:
                    legacy_store.upsert_route(
                        RouteConfig(
                            route_id="migrated",
                            session_key="discord:dm:legacy",
                            sources=(),
                            poll_interval_sec=600,
                            timezone="UTC",
                        ),
                        "2026-12-18T00:00:00+00:00",
                    )

                ctx_under = StubPluginContext(under_home_data)
                rt_under = WaltzPluginRuntime(ctx_under)
                try:
                    expected_db = (
                        hermes_home / "plugin-data" / "hermes-waltz" / "waltz.db"
                    ).resolve()
                    self.assertEqual(rt_under.db_path.resolve(), expected_db)
                    self.assertEqual(resolve_active_db_path(hermes_home=hermes_home), expected_db)
                    self.assertIsNotNone(rt_under.store.get_route("migrated"))
                    self.assertTrue(legacy_db.is_file())
                    self.assertFalse(
                        (hermes_home / "plugin-data" / "hermes-waltz-db-path.txt").exists()
                    )
                finally:
                    rt_under.close()

                # Explicit owner_home with external data_dir outside <owner_home>/plugin-data
                # opens data_dir/waltz.db normally in non-multiplexed mode without touching
                # owner_home/plugin-data.
                owner_home = root / "explicit-owner"
                ctx_owner_external = StubPluginContext(
                    external_data / "sub",
                    config={"owner_home": str(owner_home)},
                )
                rt_owner_external = WaltzPluginRuntime(ctx_owner_external)
                rt_owner_external.close()
                self.assertTrue((external_data / "sub" / "waltz.db").is_file())
                self.assertIsNone(resolve_active_db_path(hermes_home=owner_home))

                # Explicit owner_home with data_dir canonically inside <owner_home>/plugin-data
                # resolves to <owner_home>/plugin-data/hermes-waltz/waltz.db.
                owner_plugin_data = owner_home / "plugin-data" / "agent-plugin-hermes-waltz-5678"
                ctx_owner_valid = StubPluginContext(
                    owner_plugin_data,
                    config={"owner_home": str(owner_home)},
                )
                rt_owner_valid = WaltzPluginRuntime(ctx_owner_valid)
                rt_owner_valid.close()
                expected_owner_db = (
                    owner_home / "plugin-data" / "hermes-waltz" / "waltz.db"
                ).resolve()
                self.assertEqual(rt_owner_valid.db_path.resolve(), expected_owner_db)
                self.assertEqual(
                    resolve_active_db_path(hermes_home=owner_home),
                    expected_owner_db,
                )

    def test_runtime_rejects_conflicting_owner_home_and_storage_without_touching_dbs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            profile_a = root / "profile-a"
            profile_b = profile_a / "profiles" / "work"
            sibling_b = root / "profile-b-sibling"

            # Seed an existing DB in A so we can verify rejected B registrations never touch A.
            a_data = profile_a / "plugin-data" / "agent-plugin-hermes-waltz-aaa"
            a_db = a_data / "waltz.db"
            with WaltzStore(a_db) as store:
                store.upsert_route(
                    RouteConfig(
                        route_id="shared",
                        session_key="telegram:dm:a",
                        sources=(),
                        poll_interval_sec=600,
                        timezone="UTC",
                    ),
                    "2026-12-18T00:00:00+00:00",
                )
            a_db_before = a_db.read_bytes()

            with mock.patch.dict(os.environ, {"HERMES_HOME": str(profile_a)}, clear=False):
                # 1. Nested profile B data_dir with owner_home=A must be rejected
                #    (even though A/profiles/B/plugin-data is under A!).
                b_data = profile_b / "plugin-data" / "agent-plugin-hermes-waltz-bbb"
                with self.assertRaisesRegex(ValueError, "nested profile|conflicts|outside"):
                    WaltzPluginRuntime(
                        StubPluginContext(b_data, config={"owner_home": str(profile_a)})
                    )
                self.assertFalse(b_data.exists())
                self.assertIsNone(resolve_active_db_path(hermes_home=profile_a))
                self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))

                # 2. Sibling profile data_dir with owner_home=A must be rejected.
                sib_data = sibling_b / "plugin-data" / "hermes-waltz"
                with self.assertRaisesRegex(ValueError, "conflicts|outside"):
                    WaltzPluginRuntime(
                        StubPluginContext(sib_data, config={"owner_home": str(profile_a)})
                    )
                self.assertFalse(sib_data.exists())
                self.assertIsNone(resolve_active_db_path(hermes_home=profile_a))
                self.assertIsNone(resolve_active_db_path(hermes_home=sibling_b))

                # 3. Symlinked data_dir under B/plugin-data redirecting into A/plugin-data.
                b_plugin_data = profile_b / "plugin-data"
                b_plugin_data.mkdir(parents=True, exist_ok=True)
                b_link_data = b_plugin_data / "hermes-waltz"
                b_link_data.symlink_to(a_data, target_is_directory=True)
                with self.assertRaisesRegex(ValueError, "outside|conflicts"):
                    WaltzPluginRuntime(
                        StubPluginContext(b_link_data, config={"owner_home": str(profile_b)})
                    )
                self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))
                self.assertEqual(a_db.read_bytes(), a_db_before)
                b_link_data.unlink()

                # 4. Symlinked data_dir under B/plugin-data escaping to an unrelated directory.
                outside_dir = root / "outside-target"
                outside_dir.mkdir(parents=True, exist_ok=True)
                b_link_outside = b_plugin_data / "hermes-waltz"
                b_link_outside.symlink_to(outside_dir, target_is_directory=True)
                with self.assertRaisesRegex(ValueError, "outside"):
                    WaltzPluginRuntime(
                        StubPluginContext(b_link_outside, config={"owner_home": str(profile_b)})
                    )
                self.assertFalse((outside_dir / "waltz.db").exists())
                self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))
                b_link_outside.unlink()

                # 5. Real data_dir under B/plugin-data with waltz.db symlinked to A's waltz.db.
                b_real_data = b_plugin_data / "hermes-waltz"
                b_real_data.mkdir(parents=True, exist_ok=True)
                (b_real_data / "waltz.db").symlink_to(a_db)
                with self.assertRaisesRegex(ValueError, "outside|conflicts"):
                    WaltzPluginRuntime(
                        StubPluginContext(b_real_data, config={"owner_home": str(profile_b)})
                    )
                self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))
                self.assertEqual(a_db.read_bytes(), a_db_before)
                (b_real_data / "waltz.db").unlink()
                b_real_data.rmdir()

                # 6. Symlinked <profile>/plugin-data directory itself pointing to A/plugin-data.
                linked_profile = root / "profile-c"
                linked_profile.mkdir(parents=True, exist_ok=True)
                (linked_profile / "plugin-data").symlink_to(
                    profile_a / "plugin-data", target_is_directory=True
                )
                with self.assertRaisesRegex(ValueError, "outside|conflicts"):
                    WaltzPluginRuntime(
                        StubPluginContext(
                            linked_profile / "plugin-data" / "hermes-waltz",
                            config={"owner_home": str(linked_profile)},
                        )
                    )
                self.assertFalse((profile_a / "plugin-data" / "hermes-waltz").exists())
                self.assertIsNone(resolve_active_db_path(hermes_home=profile_a))

            # 7. Active multiplexed Hermes context naming B rejects conflicting explicit
            #    owner_home=A and rejects external data_dir outside B/plugin-data.
            hermes_constants = types.ModuleType("hermes_constants")
            hermes_constants.get_hermes_home = lambda: str(profile_b)
            hermes_constants.get_routing_process_hermes_home = lambda: str(profile_a)
            hermes_constants.hermes_home_key = lambda p: str(Path(p).resolve())

            agent_mod = types.ModuleType("agent")
            secret_scope = types.ModuleType("agent.secret_scope")
            secret_scope.is_multiplex_active = lambda: True
            agent_mod.secret_scope = secret_scope

            fakes = {
                "hermes_constants": hermes_constants,
                "agent": agent_mod,
                "agent.secret_scope": secret_scope,
            }
            with mock.patch.dict(sys.modules, fakes):
                with self.assertRaisesRegex(ValueError, "conflicts with active Hermes profile"):
                    WaltzPluginRuntime(
                        StubPluginContext(a_data, config={"owner_home": str(profile_a)})
                    )
                self.assertIsNone(resolve_active_db_path(hermes_home=profile_a))
                self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))

                ext_dir = root / "multiplex-external"
                with self.assertRaisesRegex(ValueError, "multiplexed"):
                    WaltzPluginRuntime(StubPluginContext(ext_dir))
                self.assertFalse(ext_dir.exists())
                self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))

                # Valid registration for active profile B succeeds, wires owner_home into all
                # adapters, and stores waltz.db strictly under B/plugin-data/hermes-waltz.
                valid_b_data = profile_b / "plugin-data" / "agent-plugin-hermes-waltz-valid"
                runtime_b = WaltzPluginRuntime(StubPluginContext(valid_b_data))
                try:
                    self.assertEqual(runtime_b._owner_home, profile_b)
                    self.assertEqual(runtime_b.connector._owner_home, profile_b)
                    self.assertEqual(runtime_b.mcp_port._owner_home, profile_b)
                    self.assertEqual(runtime_b.plugin_port._owner_home, profile_b)
                    self.assertEqual(runtime_b.builtin_plugin_port._owner_home, profile_b)
                    assert runtime_b.filter_port is not None
                    self.assertEqual(runtime_b.filter_port._hermes_home, profile_b)
                    expected_b_db = (
                        profile_b / "plugin-data" / "hermes-waltz" / "waltz.db"
                    ).resolve()
                    self.assertEqual(runtime_b.db_path.resolve(), expected_b_db)
                    self.assertEqual(
                        resolve_active_db_path(hermes_home=profile_b),
                        expected_b_db,
                    )
                    self.assertIsNone(resolve_active_db_path(hermes_home=profile_a))
                finally:
                    runtime_b.close()

    def test_runtime_fails_closed_when_hermes_cannot_confirm_owner_or_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            profile_a = root / "profile-a"
            profile_b = profile_a / "profiles" / "work"

            agent_mod = types.ModuleType("agent")
            secret_scope = types.ModuleType("agent.secret_scope")
            agent_mod.secret_scope = secret_scope

            # 1a. Multiplexing active + hermes_constants absent -> fail closed before mkdir/store/pointer.
            secret_scope.is_multiplex_active = lambda: True
            a_mux_data = profile_a / "plugin-data" / "agent-plugin-hermes-waltz-mux-missing"
            with (
                mock.patch.dict(
                    sys.modules,
                    {
                        "agent": agent_mod,
                        "agent.secret_scope": secret_scope,
                        "hermes_constants": None,
                    },
                ),
                mock.patch("waltz.hermes_adapter.plugin.WaltzStore") as store_cls,
            ):
                with self.assertRaisesRegex(ValueError, "get_hermes_home"):
                    WaltzPluginRuntime(
                        StubPluginContext(a_mux_data, config={"owner_home": str(profile_a)})
                    )
                store_cls.assert_not_called()
            self.assertFalse(a_mux_data.exists())
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_a))

            # 1b. Multiplexing active + hermes_constants present without get_hermes_home -> fail closed.
            hc_no_getter = types.ModuleType("hermes_constants")
            a_mux_data_2 = profile_a / "plugin-data" / "agent-plugin-hermes-waltz-mux-nogetter"
            with (
                mock.patch.dict(
                    sys.modules,
                    {
                        "agent": agent_mod,
                        "agent.secret_scope": secret_scope,
                        "hermes_constants": hc_no_getter,
                    },
                ),
                mock.patch("waltz.hermes_adapter.plugin.WaltzStore") as store_cls,
            ):
                with self.assertRaisesRegex(ValueError, "get_hermes_home"):
                    WaltzPluginRuntime(
                        StubPluginContext(a_mux_data_2, config={"owner_home": str(profile_a)})
                    )
                store_cls.assert_not_called()
            self.assertFalse(a_mux_data_2.exists())
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_a))

            # 2. Hermes installed, multiplexing off, active home B known, routing-home API
            #    unavailable -> reject explicit owner_home=A + A's storage before mkdir/store.
            secret_scope.is_multiplex_active = lambda: False
            hc_no_routing = types.ModuleType("hermes_constants")
            hc_no_routing.get_hermes_home = lambda: str(profile_b)
            a_conflict_data = profile_a / "plugin-data" / "agent-plugin-hermes-waltz-conflict"
            with (
                mock.patch.dict(
                    sys.modules,
                    {
                        "agent": agent_mod,
                        "agent.secret_scope": secret_scope,
                        "hermes_constants": hc_no_routing,
                    },
                ),
                mock.patch("waltz.hermes_adapter.plugin.WaltzStore") as store_cls,
            ):
                with self.assertRaisesRegex(ValueError, "conflicts with active Hermes profile"):
                    WaltzPluginRuntime(
                        StubPluginContext(a_conflict_data, config={"owner_home": str(profile_a)})
                    )
                store_cls.assert_not_called()
            self.assertFalse(a_conflict_data.exists())
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_a))
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))

            # 3. Standalone mode (hermes_constants absent, multiplexing off) remains preserved.
            standalone_data = profile_a / "plugin-data" / "agent-plugin-hermes-waltz-standalone"
            with mock.patch.dict(
                sys.modules,
                {
                    "agent": agent_mod,
                    "agent.secret_scope": secret_scope,
                    "hermes_constants": None,
                },
            ):
                rt = WaltzPluginRuntime(
                    StubPluginContext(standalone_data, config={"owner_home": str(profile_a)})
                )
                try:
                    expected_standalone_db = (
                        profile_a / "plugin-data" / "hermes-waltz" / "waltz.db"
                    ).resolve()
                    self.assertEqual(rt.db_path.resolve(), expected_standalone_db)
                    self.assertTrue(expected_standalone_db.is_file())
                    self.assertEqual(
                        resolve_active_db_path(hermes_home=profile_a),
                        expected_standalone_db,
                    )
                finally:
                    rt.close()

    def test_two_registered_profiles(self) -> None:
        """End-to-end two-profile isolation via register(ctx) in one interpreter."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir).resolve()
            home_a = root / ".hermes"
            home_b = home_a / "profiles" / "work"
            for home in (home_a, home_b):
                (home / "memories").mkdir(parents=True, exist_ok=True)
                (home / "sessions").mkdir(parents=True, exist_ok=True)
                (home / "plugin-data").mkdir(parents=True, exist_ok=True)

            # Sticky active_profile pointing at "work" must never hijack A ("-p default").
            (home_a / "active_profile").write_text("work\n", encoding="utf-8")

            # Distinct memory markers for light triage.
            (home_a / "memories" / "USER.md").write_text("PROFILE_A_USER_MARKER", encoding="utf-8")
            (home_a / "memories" / "MEMORY.md").write_text("PROFILE_A_MEM_MARKER", encoding="utf-8")
            (home_b / "memories" / "USER.md").write_text("PROFILE_B_USER_MARKER", encoding="utf-8")
            (home_b / "memories" / "MEMORY.md").write_text("PROFILE_B_MEM_MARKER", encoding="utf-8")

            # Real temporary executable for full-triage child & session cleanup.
            audit_log = root / "two-profile-child-audit.jsonl"
            fake_hermes_bin = root / "fake-hermes-e2e"
            fake_hermes_bin.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "from pathlib import Path\n"
                f"AUDIT_LOG = Path({str(audit_log)!r})\n"
                f"HOME_A = Path({str(home_a)!r}).resolve()\n"
                f"HOME_B = Path({str(home_b)!r}).resolve()\n"
                "SYNTHETIC_SESSION_ID = 'shared-ephemeral-99'\n"
                "argv = list(sys.argv[1:])\n"
                "profile_args = []\n"
                "if len(argv) >= 2 and argv[0] == '-p':\n"
                "    profile_args = [argv[0], argv[1]]\n"
                "    rest = argv[2:]\n"
                "else:\n"
                "    rest = argv\n"
                "raw_home = Path(os.environ['HERMES_HOME']).resolve()\n"
                "effective_home = raw_home\n"
                "if not profile_args:\n"
                "    sticky = raw_home / 'active_profile'\n"
                "    if sticky.is_file():\n"
                "        target = sticky.read_text(encoding='utf-8').strip()\n"
                "        if target and target != 'default':\n"
                "            effective_home = (raw_home / 'profiles' / target).resolve()\n"
                "tmpdir_val = os.environ.get('TMPDIR', '')\n"
                "tmpdir_inside = False\n"
                "if tmpdir_val:\n"
                "    try:\n"
                "        Path(tmpdir_val).resolve().relative_to(raw_home)\n"
                "        tmpdir_inside = True\n"
                "    except ValueError:\n"
                "        tmpdir_inside = False\n"
                "checks = {\n"
                "    'has_launch_only_var': 'LAUNCH_ONLY_VAR' in os.environ,\n"
                "    'has_a_only_key': 'A_ONLY_KEY' in os.environ,\n"
                "    'has_hermes_profile': 'HERMES_PROFILE' in os.environ,\n"
                "    'has_hermes_session_key': 'HERMES_SESSION_KEY' in os.environ,\n"
                "    'has_pythonpath': 'PYTHONPATH' in os.environ,\n"
                "    'hermes_home_matches_a': raw_home == HOME_A,\n"
                "    'hermes_home_matches_b': raw_home == HOME_B,\n"
                "    'tmpdir_inside_hermes_home': tmpdir_inside,\n"
                "}\n"
                "subcmd = rest[0] if rest else ''\n"
                "if subcmd == 'chat':\n"
                "    entry = {\n"
                "        'subcmd': 'chat',\n"
                "        'profile_args': profile_args,\n"
                "        'effective_home': str(effective_home),\n"
                "        'checks': checks,\n"
                "    }\n"
                "    with AUDIT_LOG.open('a', encoding='utf-8') as fh:\n"
                "        fh.write(json.dumps(entry) + '\\n')\n"
                "    sess_dir = effective_home / 'sessions'\n"
                "    sess_dir.mkdir(parents=True, exist_ok=True)\n"
                "    (sess_dir / f'{SYNTHETIC_SESSION_ID}.session').write_text('active', encoding='utf-8')\n"
                "    sys.stderr.write(f'session_id: {SYNTHETIC_SESSION_ID}\\n')\n"
                "    sys.stderr.flush()\n"
                "    sys.stdout.write(json.dumps({\n"
                "        'notify': True,\n"
                "        'urgency': 'high',\n"
                "        'reason': 'full-triage-verified',\n"
                "        'selected_item_ids': [],\n"
                "    }))\n"
                "    sys.stdout.flush()\n"
                "    sys.exit(0)\n"
                "elif rest[:3] == ['sessions', 'delete', '--yes'] and len(rest) == 4:\n"
                "    target_sid = rest[3]\n"
                "    entry = {\n"
                "        'subcmd': 'sessions_delete',\n"
                "        'profile_args': profile_args,\n"
                "        'effective_home': str(effective_home),\n"
                "        'session_id': target_sid,\n"
                "        'checks': checks,\n"
                "    }\n"
                "    with AUDIT_LOG.open('a', encoding='utf-8') as fh:\n"
                "        fh.write(json.dumps(entry) + '\\n')\n"
                "    sess_file = effective_home / 'sessions' / f'{target_sid}.session'\n"
                "    if sess_file.exists():\n"
                "        sess_file.unlink()\n"
                "    sys.exit(0)\n"
                "else:\n"
                "    sys.exit(2)\n",
                encoding="utf-8",
            )
            os.chmod(fake_hermes_bin, 0o700)

            fake_hermes = FakeHermesRuntime(
                process_home=home_a,
                default_root=home_a,
                profile_secrets={
                    home_a: {
                        "CONNECTOR_TOKEN": "conn-tok-a",
                        "DEVICE_TOKEN": "dev-tok-a",
                        "A_ONLY_KEY": "secret-only-a",
                    },
                    home_b: {
                        "CONNECTOR_TOKEN": "conn-tok-b",
                        "DEVICE_TOKEN": "dev-tok-b",
                    },
                },
                launch_only_env={"LAUNCH_ONLY_VAR": "launch-only-a"},
                process_multiplex=False,
            )

            modules = fake_hermes.build_modules()
            hermes_constants = modules["hermes_constants"]
            secret_scope = modules["agent.secret_scope"]

            # Fake gateway.session_context with ContextVar-backed get_session_env
            # matching Hermes semantics (bound ContextVar wins, even ""; unset falls back to env).
            session_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
                "test_two_profiles_session_key", default=None
            )
            fake_gateway = types.ModuleType("gateway")
            fake_session_ctx = types.ModuleType("gateway.session_context")

            def _fake_get_session_env(name: str, default: str = "") -> str:
                if name == "HERMES_SESSION_KEY":
                    val = session_var.get()
                    if val is not None:
                        return val
                return os.getenv(name, default)

            fake_session_ctx.get_session_env = _fake_get_session_env  # type: ignore[attr-defined]
            fake_gateway.session_context = fake_session_ctx  # type: ignore[attr-defined]

            # Mutable per-phase fixtures and thread-safe observers.
            state_lock = threading.Lock()
            connector_barrier: threading.Barrier | None = None
            device_barrier: threading.Barrier | None = None
            connector_items_by_token: dict[str, list[dict[str, Any]]] = {
                "conn-tok-a": [],
                "conn-tok-b": [],
            }
            device_items_by_token: dict[str, list[dict[str, Any]]] = {
                "dev-tok-a": [],
                "dev-tok-b": [],
            }
            connector_obs: list[dict[str, Any]] = []
            device_obs: list[dict[str, Any]] = []
            light_obs: list[dict[str, Any]] = []

            def _dispatch_connector_call(
                tool_name: str,
                arguments: dict[str, Any],
                call_id: str,
            ) -> dict[str, Any]:
                del tool_name, arguments, call_id
                snap_before = {
                    "home": hermes_constants.get_hermes_home(),
                    "token": secret_scope.get_secret("CONNECTOR_TOKEN"),
                    "a_only": secret_scope.get_secret("A_ONLY_KEY"),
                    "launch_only": secret_scope.get_secret("LAUNCH_ONLY_VAR"),
                    "env_home": os.environ.get("HERMES_HOME"),
                    "multiplex": secret_scope.is_multiplex_active(),
                }
                barrier = connector_barrier
                if barrier is not None:
                    barrier.wait()
                snap_after = {
                    "home": hermes_constants.get_hermes_home(),
                    "token": secret_scope.get_secret("CONNECTOR_TOKEN"),
                    "a_only": secret_scope.get_secret("A_ONLY_KEY"),
                    "launch_only": secret_scope.get_secret("LAUNCH_ONLY_VAR"),
                    "env_home": os.environ.get("HERMES_HOME"),
                    "multiplex": secret_scope.is_multiplex_active(),
                }
                with state_lock:
                    connector_obs.append({"before": snap_before, "after": snap_after})
                    msgs = list(connector_items_by_token.get(str(snap_before["token"]), []))
                return {"response": {"successful": True, "data": {"messages": msgs}}}

            fake_tools = types.ModuleType("tools")
            fake_tools_connectors = types.ModuleType("tools.connectors")
            fake_tools_dispatch = types.ModuleType("tools.connectors.dispatch")
            fake_tools_dispatch.dispatch_connector_call = _dispatch_connector_call  # type: ignore[attr-defined]
            fake_tools_connectors.dispatch = fake_tools_dispatch  # type: ignore[attr-defined]
            fake_tools.connectors = fake_tools_connectors  # type: ignore[attr-defined]

            modules.update(
                {
                    "gateway": fake_gateway,
                    "gateway.session_context": fake_session_ctx,
                    "tools": fake_tools,
                    "tools.connectors": fake_tools_connectors,
                    "tools.connectors.dispatch": fake_tools_dispatch,
                }
            )

            class _ScopeInspectingLLM:
                def complete_structured(self, **kwargs: Any) -> StubLLMResponse:
                    snap = {
                        "home": hermes_constants.get_hermes_home(),
                        "connector_token": secret_scope.get_secret("CONNECTOR_TOKEN"),
                        "a_only": secret_scope.get_secret("A_ONLY_KEY"),
                        "prompt": kwargs["input"][0]["text"],
                        "env_home": os.environ.get("HERMES_HOME"),
                    }
                    with state_lock:
                        light_obs.append(snap)
                    return StubLLMResponse(
                        parsed={
                            "should_notify": True,
                            "urgency": "normal",
                            "reason": "profile_verified",
                            "brief_hint": "Verified item",
                        }
                    )

            class _ProfilePluginContext(StubPluginContext):
                def __init__(
                    self,
                    data_dir: Path,
                    *,
                    config: dict[str, Any] | None = None,
                    llm: Any = None,
                ) -> None:
                    super().__init__(data_dir, config=config, llm=llm, allow_gateway_injection=True)
                    self.inject_event = threading.Event()

                def dispatch_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
                    del tool_name, arguments
                    snap_before = {
                        "home": hermes_constants.get_hermes_home(),
                        "token": secret_scope.get_secret("DEVICE_TOKEN"),
                        "a_only": secret_scope.get_secret("A_ONLY_KEY"),
                        "launch_only": secret_scope.get_secret("LAUNCH_ONLY_VAR"),
                        "env_home": os.environ.get("HERMES_HOME"),
                    }
                    barrier = device_barrier
                    if barrier is not None:
                        barrier.wait()
                    snap_after = {
                        "home": hermes_constants.get_hermes_home(),
                        "token": secret_scope.get_secret("DEVICE_TOKEN"),
                        "a_only": secret_scope.get_secret("A_ONLY_KEY"),
                        "launch_only": secret_scope.get_secret("LAUNCH_ONLY_VAR"),
                        "env_home": os.environ.get("HERMES_HOME"),
                    }
                    with state_lock:
                        device_obs.append({"before": snap_before, "after": snap_after})
                        reminders = list(device_items_by_token.get(str(snap_before["token"]), []))
                    return {"status": "succeeded", "result": {"data": {"reminders": reminders}}}

                def inject_message(
                    self,
                    content: str,
                    role: str = "user",
                    *,
                    session_key: str | None = None,
                    origin: Mapping[str, Any] | None = None,
                ) -> bool:
                    ok = super().inject_message(
                        content,
                        role=role,
                        session_key=session_key,
                        origin=origin,
                    )
                    self.inject_event.set()
                    return ok

            def _register_for_profile(
                owner_home: Path,
                ctx: _ProfilePluginContext,
            ) -> WaltzPluginRuntime:
                home_tok = hermes_constants.set_hermes_home_override(str(owner_home))
                mux_tok = secret_scope.set_multiplex_context(True)
                try:
                    return register(ctx)
                finally:
                    secret_scope.reset_multiplex_context(mux_tok)
                    hermes_constants.reset_hermes_home_override(home_tok)

            def _read_audit() -> list[dict[str, Any]]:
                if not audit_log.is_file():
                    return []
                return [
                    json.loads(line)
                    for line in audit_log.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]

            clock_a = FakeClock(datetime(2026, 12, 18, 9, 0, tzinfo=UTC))
            clock_b = FakeClock(datetime(2026, 12, 18, 9, 0, tzinfo=UTC))
            clock_a_re = FakeClock(datetime(2026, 12, 18, 12, 0, tzinfo=UTC))
            clock_async_1 = FakeClock(datetime(2026, 12, 18, 13, 0, tzinfo=UTC))
            clock_async_2 = FakeClock(datetime(2026, 12, 18, 14, 0, tzinfo=UTC))
            clocks_iter = iter([clock_a, clock_b, clock_a_re, clock_async_1, clock_async_2])

            ambient_env = {
                "HERMES_HOME": str(home_a),
                "HERMES_PROFILE": "work",
                "HERMES_SESSION_KEY": "discord:dm:profile-a",
                "SESSION_KEY": "discord:dm:profile-b",
                "PYTHONPATH": "/tmp/poisoned-e2e-pythonpath",
                "CONNECTOR_TOKEN": "conn-tok-a",
                "DEVICE_TOKEN": "dev-tok-a",
                "LAUNCH_ONLY_VAR": "launch-only-a",
                "A_ONLY_KEY": "secret-only-a",
            }

            data_dir_a = home_a / "plugin-data" / "agent-plugin-hermes-waltz-a"
            data_dir_b = home_b / "plugin-data" / "agent-plugin-hermes-waltz-b"
            common_cfg = {
                "tick_interval_sec": 0.05,
                "hermes_bin": str(fake_hermes_bin),
            }

            with (
                mock.patch.dict(sys.modules, modules),
                mock.patch.dict(os.environ, ambient_env, clear=False),
                mock.patch(
                    "waltz.hermes_adapter.plugin.SystemClock",
                    side_effect=lambda: next(clocks_iter),
                ),
            ):
                ctx_a = _ProfilePluginContext(
                    data_dir_a,
                    config=common_cfg,
                    llm=_ScopeInspectingLLM(),
                )
                ctx_b = _ProfilePluginContext(
                    data_dir_b,
                    config=common_cfg,
                    llm=_ScopeInspectingLLM(),
                )
                runtime_a = _register_for_profile(home_a, ctx_a)
                runtime_b = _register_for_profile(home_b, ctx_b)
                runtime_a_re: WaltzPluginRuntime | None = None

                try:
                    # Verify isolated DBs, pointers, tools, and live scheduler threads.
                    self.assertNotEqual(runtime_a.db_path.resolve(), runtime_b.db_path.resolve())
                    self.assertEqual(
                        resolve_active_db_path(hermes_home=home_a),
                        runtime_a.db_path.resolve(),
                    )
                    self.assertEqual(
                        resolve_active_db_path(hermes_home=home_b),
                        runtime_b.db_path.resolve(),
                    )
                    self.assertIn("waltz_wake_now", ctx_a.tools)
                    self.assertIn("waltz_wake_now", ctx_b.tools)
                    self.assertIn("waltz_get_wake_payload", ctx_a.tools)
                    self.assertIn("waltz_get_wake_payload", ctx_b.tools)
                    thread_a_1 = runtime_a._scheduler_thread
                    thread_b = runtime_b._scheduler_thread
                    self.assertIsNotNone(thread_a_1)
                    self.assertIsNotNone(thread_b)
                    assert thread_a_1 is not None and thread_b is not None
                    self.assertTrue(thread_a_1.is_alive())
                    self.assertTrue(thread_b.is_alive())
                    self.assertIsNot(thread_a_1, thread_b)

                    # Bind identical route_id="shared" on both profiles with distinct sessions.
                    bind_a = json.loads(
                        ctx_a.tools["waltz_bind"]["handler"](
                            {
                                "route_id": "shared",
                                "session_key": "discord:dm:profile-a",
                                "sources": ["gmail", "phone_reminders"],
                                "poll_interval_sec": 3600,
                                "seed": True,
                            }
                        )
                    )
                    bind_b = json.loads(
                        ctx_b.tools["waltz_bind"]["handler"](
                            {
                                "route_id": "shared",
                                "session_key": "discord:dm:profile-b",
                                "sources": ["gmail", "phone_reminders"],
                                "poll_interval_sec": 3600,
                                "seed": True,
                            }
                        )
                    )
                    self.assertTrue(bind_a["ok"])
                    self.assertTrue(bind_b["ok"])

                    # 1. Overlap manual wake on A (waltz_wake_now) with scheduled daemon poll on B
                    #    under light triage, synchronized via barriers in connector & device calls.
                    with state_lock:
                        connector_obs.clear()
                        device_obs.clear()
                        light_obs.clear()
                        connector_items_by_token["conn-tok-a"] = [
                            {
                                "messageId": "msg-a-1",
                                "subject": "Personal A Secret Mail",
                                "sender": "alice@personal.example",
                                "snippet": "Personal A body",
                                "messageTimestamp": "2026-12-18T09:05:00Z",
                            }
                        ]
                        connector_items_by_token["conn-tok-b"] = [
                            {
                                "messageId": "msg-b-1",
                                "subject": "Work B Project Mail",
                                "sender": "bob@work.example",
                                "snippet": "Work B body",
                                "messageTimestamp": "2026-12-18T09:05:00Z",
                            }
                        ]
                        device_items_by_token["dev-tok-a"] = [
                            {
                                "id": "rem-a-1",
                                "title": "Personal A Reminder",
                                "due": "2026-12-18T11:00:00Z",
                            }
                        ]
                        device_items_by_token["dev-tok-b"] = [
                            {
                                "id": "rem-b-1",
                                "title": "Work B Reminder",
                                "due": "2026-12-18T11:00:00Z",
                            }
                        ]

                    ctx_a.inject_event.clear()
                    ctx_b.inject_event.clear()
                    connector_barrier = threading.Barrier(2, timeout=10.0)
                    device_barrier = threading.Barrier(2, timeout=10.0)

                    # Trigger B's scheduled daemon wake while executing A's manual wake concurrently.
                    clock_b.advance(seconds=3601)
                    manual_a_resp = json.loads(
                        ctx_a.tools["waltz_wake_now"]["handler"]({"route_id": "shared"})
                    )
                    self.assertTrue(ctx_b.inject_event.wait(timeout=10.0))
                    connector_barrier = None
                    device_barrier = None

                    self.assertTrue(manual_a_resp["ok"])
                    self.assertEqual(manual_a_resp["decision"], "DELIVERED")
                    self.assertEqual(os.environ.get("HERMES_HOME"), str(home_a))

                    # Verify in-call connector & device scope/credential isolation.
                    self.assertEqual(len(connector_obs), 2)
                    conn_by_home = {obs["before"]["home"]: obs for obs in connector_obs}
                    self.assertEqual(set(conn_by_home.keys()), {home_a, home_b})
                    for phase_key in ("before", "after"):
                        self.assertEqual(conn_by_home[home_a][phase_key]["token"], "conn-tok-a")
                        self.assertEqual(conn_by_home[home_a][phase_key]["a_only"], "secret-only-a")
                        self.assertEqual(
                            conn_by_home[home_a][phase_key]["launch_only"], "launch-only-a"
                        )
                        self.assertEqual(conn_by_home[home_a][phase_key]["env_home"], str(home_a))

                        self.assertEqual(conn_by_home[home_b][phase_key]["token"], "conn-tok-b")
                        self.assertIsNone(conn_by_home[home_b][phase_key]["a_only"])
                        self.assertIsNone(conn_by_home[home_b][phase_key]["launch_only"])
                        self.assertEqual(conn_by_home[home_b][phase_key]["env_home"], str(home_a))
                        self.assertTrue(conn_by_home[home_b][phase_key]["multiplex"])

                    self.assertEqual(len(device_obs), 2)
                    dev_by_home = {obs["before"]["home"]: obs for obs in device_obs}
                    self.assertEqual(set(dev_by_home.keys()), {home_a, home_b})
                    for phase_key in ("before", "after"):
                        self.assertEqual(dev_by_home[home_a][phase_key]["token"], "dev-tok-a")
                        self.assertEqual(dev_by_home[home_a][phase_key]["a_only"], "secret-only-a")
                        self.assertEqual(dev_by_home[home_b][phase_key]["token"], "dev-tok-b")
                        self.assertIsNone(dev_by_home[home_b][phase_key]["a_only"])
                        self.assertIsNone(dev_by_home[home_b][phase_key]["launch_only"])

                    # Verify isolated light-triage memory markers.
                    self.assertEqual(len(light_obs), 2)
                    light_by_home = {obs["home"]: obs for obs in light_obs}
                    self.assertEqual(set(light_by_home.keys()), {home_a, home_b})
                    self.assertIn("PROFILE_A_USER_MARKER", light_by_home[home_a]["prompt"])
                    self.assertIn("PROFILE_A_MEM_MARKER", light_by_home[home_a]["prompt"])
                    self.assertNotIn("PROFILE_B_USER_MARKER", light_by_home[home_a]["prompt"])
                    self.assertIn("PROFILE_B_USER_MARKER", light_by_home[home_b]["prompt"])
                    self.assertIn("PROFILE_B_MEM_MARKER", light_by_home[home_b]["prompt"])
                    self.assertNotIn("PROFILE_A_USER_MARKER", light_by_home[home_b]["prompt"])
                    self.assertIsNone(light_by_home[home_b]["a_only"])

                    # Verify isolated DB event state and delivery destinations.
                    a_event_ids = {
                        ev.item_id
                        for src in ("gmail", "phone_reminders")
                        for ev in runtime_a.store.list_latest_poll_items("shared", src)
                    }
                    b_event_ids = {
                        ev.item_id
                        for src in ("gmail", "phone_reminders")
                        for ev in runtime_b.store.list_latest_poll_items("shared", src)
                    }
                    self.assertEqual(a_event_ids, {"msg-a-1", "rem-a-1"})
                    self.assertEqual(b_event_ids, {"msg-b-1", "rem-b-1"})

                    self.assertEqual(len(ctx_a.injected_messages), 1)
                    self.assertEqual(
                        ctx_a.injected_messages[0]["session_key"], "discord:dm:profile-a"
                    )
                    self.assertIn("trigger=manual", ctx_a.injected_messages[0]["content"])
                    self.assertEqual(len(ctx_b.injected_messages), 1)
                    self.assertEqual(
                        ctx_b.injected_messages[0]["session_key"], "discord:dm:profile-b"
                    )
                    self.assertIn("trigger=poll", ctx_b.injected_messages[0]["content"])

                    # 2. Overlap scheduled wake on A with manual wake on B in full triage mode,
                    #    verifying real child env allowlist and -p pinning for both profiles.
                    cfg_a = json.loads(
                        ctx_a.tools["waltz_configure"]["handler"](
                            {"route_id": "shared", "triage_mode": "full"}
                        )
                    )
                    cfg_b = json.loads(
                        ctx_b.tools["waltz_configure"]["handler"](
                            {"route_id": "shared", "triage_mode": "full"}
                        )
                    )
                    self.assertTrue(cfg_a["ok"])
                    self.assertTrue(cfg_b["ok"])

                    with state_lock:
                        connector_items_by_token["conn-tok-a"].append(
                            {
                                "messageId": "msg-a-2",
                                "subject": "Personal A Full Triage",
                                "sender": "alice@personal.example",
                                "snippet": "Full triage A",
                                "messageTimestamp": "2026-12-18T10:05:00Z",
                            }
                        )
                        connector_items_by_token["conn-tok-b"].append(
                            {
                                "messageId": "msg-b-2",
                                "subject": "Work B Full Triage",
                                "sender": "bob@work.example",
                                "snippet": "Full triage B",
                                "messageTimestamp": "2026-12-18T10:05:00Z",
                            }
                        )

                    ctx_a.inject_event.clear()
                    ctx_b.inject_event.clear()
                    connector_barrier = threading.Barrier(2, timeout=10.0)
                    device_barrier = threading.Barrier(2, timeout=10.0)

                    clock_a.advance(seconds=3601)
                    manual_b_resp = json.loads(
                        ctx_b.tools["waltz_wake_now"]["handler"]({"route_id": "shared"})
                    )
                    self.assertTrue(ctx_a.inject_event.wait(timeout=10.0))
                    connector_barrier = None
                    device_barrier = None

                    self.assertTrue(manual_b_resp["ok"])
                    self.assertEqual(manual_b_resp["decision"], "DELIVERED")
                    self.assertEqual(len(ctx_a.injected_messages), 2)
                    self.assertEqual(len(ctx_b.injected_messages), 2)
                    self.assertEqual(
                        {m["session_key"] for m in ctx_a.injected_messages},
                        {"discord:dm:profile-a"},
                    )
                    self.assertEqual(
                        {m["session_key"] for m in ctx_b.injected_messages},
                        {"discord:dm:profile-b"},
                    )

                    audit = _read_audit()
                    chat_by_home = {e["effective_home"]: e for e in audit if e["subcmd"] == "chat"}
                    del_by_home = {
                        e["effective_home"]: e for e in audit if e["subcmd"] == "sessions_delete"
                    }
                    self.assertEqual(set(chat_by_home.keys()), {str(home_a), str(home_b)})
                    self.assertEqual(set(del_by_home.keys()), {str(home_a), str(home_b)})

                    # Profile A child pinned to -p default (not hijacked by sticky active_profile).
                    self.assertEqual(chat_by_home[str(home_a)]["profile_args"], ["-p", "default"])
                    self.assertEqual(del_by_home[str(home_a)]["profile_args"], ["-p", "default"])
                    self.assertTrue(chat_by_home[str(home_a)]["checks"]["hermes_home_matches_a"])
                    self.assertTrue(
                        chat_by_home[str(home_a)]["checks"]["tmpdir_inside_hermes_home"]
                    )
                    self.assertFalse(chat_by_home[str(home_a)]["checks"]["has_hermes_profile"])
                    self.assertFalse(chat_by_home[str(home_a)]["checks"]["has_hermes_session_key"])
                    self.assertFalse(chat_by_home[str(home_a)]["checks"]["has_pythonpath"])
                    self.assertFalse(chat_by_home[str(home_a)]["checks"]["has_launch_only_var"])

                    # Profile B child pinned to -p work and denied A's launch/profile secrets.
                    self.assertEqual(chat_by_home[str(home_b)]["profile_args"], ["-p", "work"])
                    self.assertEqual(del_by_home[str(home_b)]["profile_args"], ["-p", "work"])
                    self.assertTrue(chat_by_home[str(home_b)]["checks"]["hermes_home_matches_b"])
                    self.assertTrue(
                        chat_by_home[str(home_b)]["checks"]["tmpdir_inside_hermes_home"]
                    )
                    self.assertFalse(chat_by_home[str(home_b)]["checks"]["has_a_only_key"])
                    self.assertFalse(chat_by_home[str(home_b)]["checks"]["has_launch_only_var"])
                    self.assertFalse(chat_by_home[str(home_b)]["checks"]["has_hermes_session_key"])
                    self.assertFalse((home_a / "sessions" / "shared-ephemeral-99.session").exists())
                    self.assertFalse((home_b / "sessions" / "shared-ephemeral-99.session").exists())

                    # 3. Cleared gateway session context (matching clear_session_vars setting "")
                    #    fails closed for waltz_get_wake_payload even if os.environ has stale
                    #    HERMES_SESSION_KEY / SESSION_KEY values.
                    self.assertEqual(os.environ.get("HERMES_SESSION_KEY"), "discord:dm:profile-a")
                    tok_cleared = session_var.set("")
                    try:
                        unbound_a = json.loads(
                            ctx_a.tools["waltz_get_wake_payload"]["handler"]({"outbox_id": 1})
                        )
                        unbound_b = json.loads(
                            ctx_b.tools["waltz_get_wake_payload"]["handler"]({"outbox_id": 1})
                        )
                    finally:
                        session_var.reset(tok_cleared)
                    self.assertFalse(unbound_a["ok"])
                    self.assertEqual(unbound_a["error"], "session_key_required")
                    self.assertNotIn("Personal A Secret Mail", json.dumps(unbound_a))
                    self.assertFalse(unbound_b["ok"])
                    self.assertEqual(unbound_b["error"], "session_key_required")
                    self.assertNotIn("Work B Project Mail", json.dumps(unbound_b))

                    # Matching bound session key succeeds only on its own profile's runtime.
                    tok_b = session_var.set("discord:dm:profile-b")
                    try:
                        ok_b = json.loads(
                            ctx_b.tools["waltz_get_wake_payload"]["handler"]({"outbox_id": 1})
                        )
                        cross_a = json.loads(
                            ctx_a.tools["waltz_get_wake_payload"]["handler"]({"outbox_id": 1})
                        )
                    finally:
                        session_var.reset(tok_b)
                    self.assertTrue(ok_b["ok"])
                    self.assertIn("Work B Project Mail", ok_b["payload"])
                    self.assertNotIn("Personal A Secret Mail", ok_b["payload"])
                    self.assertFalse(cross_a["ok"])
                    self.assertEqual(cross_a["error"], "session_mismatch")

                    # 4. Unloading A stops only A; B's live daemon scheduler continues waking;
                    #    re-registering A creates no duplicate scheduler thread or async task.
                    ctx_a.trigger_unload()
                    self.assertTrue(runtime_a._stopped)
                    self.assertFalse(thread_a_1.is_alive())
                    self.assertFalse(runtime_b._stopped)
                    self.assertTrue(thread_b.is_alive())

                    # Queue a wake on B while A is unloaded -> B's daemon thread delivers cleanly.
                    with state_lock:
                        connector_items_by_token["conn-tok-b"].append(
                            {
                                "messageId": "msg-b-3",
                                "subject": "Work B After A Unload",
                                "sender": "bob@work.example",
                                "snippet": "Still alive",
                                "messageTimestamp": "2026-12-18T11:05:00Z",
                            }
                        )
                    ctx_b.inject_event.clear()
                    runtime_b.store.request_manual_wake("shared")
                    self.assertTrue(ctx_b.inject_event.wait(timeout=5.0))
                    self.assertEqual(len(ctx_b.injected_messages), 3)
                    self.assertEqual(
                        ctx_b.injected_messages[-1]["session_key"], "discord:dm:profile-b"
                    )

                    # Re-register A on the same data_dir -> single fresh thread, persisted state.
                    ctx_a_re = _ProfilePluginContext(
                        data_dir_a,
                        config=common_cfg,
                        llm=_ScopeInspectingLLM(),
                    )
                    runtime_a_re = _register_for_profile(home_a, ctx_a_re)
                    thread_a_2 = runtime_a_re._scheduler_thread
                    self.assertIsNotNone(thread_a_2)
                    assert thread_a_2 is not None
                    self.assertTrue(thread_a_2.is_alive())
                    self.assertIsNot(thread_a_2, thread_a_1)
                    self.assertFalse(thread_a_1.is_alive())
                    live_waltz_threads = [
                        t
                        for t in threading.enumerate()
                        if t.name == "waltz-scheduler" and t.is_alive()
                    ]
                    self.assertEqual(
                        {t.ident for t in live_waltz_threads},
                        {thread_a_2.ident, thread_b.ident},
                    )
                    self.assertIsNotNone(runtime_a_re.store.get_route("shared"))

                    # Also verify async event-loop unload + re-register leaves no duplicate task.
                    async def _verify_async_reload_no_duplicate_task() -> None:
                        async_data = home_a / "plugin-data" / "agent-plugin-hermes-waltz-async"
                        ctx_1 = _ProfilePluginContext(
                            async_data,
                            config={"tick_interval_sec": 3600.0},
                        )
                        rt_1 = _register_for_profile(home_a, ctx_1)
                        task_1 = rt_1._scheduler_task
                        self.assertIsNotNone(task_1)
                        assert task_1 is not None
                        self.assertFalse(task_1.done())

                        ctx_1.trigger_unload()
                        await asyncio.gather(task_1, return_exceptions=True)
                        self.assertTrue(task_1.done())

                        ctx_2 = _ProfilePluginContext(
                            async_data,
                            config={"tick_interval_sec": 3600.0},
                        )
                        rt_2 = _register_for_profile(home_a, ctx_2)
                        try:
                            task_2 = rt_2._scheduler_task
                            self.assertIsNotNone(task_2)
                            assert task_2 is not None
                            self.assertIsNot(task_2, task_1)
                            self.assertFalse(task_2.done())
                            live_tasks = [
                                t
                                for t in asyncio.all_tasks()
                                if t.get_name() == "waltz-scheduler" and not t.done()
                            ]
                            self.assertEqual(len(live_tasks), 1)
                            self.assertIs(live_tasks[0], task_2)
                        finally:
                            ctx_2.trigger_unload()
                            if rt_2._scheduler_task is not None:
                                await asyncio.gather(rt_2._scheduler_task, return_exceptions=True)

                    asyncio.run(_verify_async_reload_no_duplicate_task())
                finally:
                    if connector_barrier is not None:
                        connector_barrier.abort()
                    if device_barrier is not None:
                        device_barrier.abort()
                    runtime_a.close()
                    runtime_b.close()
                    if runtime_a_re is not None:
                        runtime_a_re.close()


class ResolveBoundSessionKeyTests(unittest.TestCase):
    def test_reads_public_get_session_env_and_strips_whitespace(self) -> None:
        from waltz.hermes_adapter.context_guard import _resolve_bound_session_key

        seen_calls: list[tuple[str, str]] = []
        fake_gateway = types.ModuleType("gateway")
        fake_session_ctx = types.ModuleType("gateway.session_context")

        def _fake_get_session_env(name: str, default: str = "") -> str:
            seen_calls.append((name, default))
            return "  discord:thread:123  " if name == "HERMES_SESSION_KEY" else default

        fake_session_ctx.get_session_env = _fake_get_session_env  # type: ignore[attr-defined]
        fake_gateway.session_context = fake_session_ctx  # type: ignore[attr-defined]

        with mock.patch.dict(
            sys.modules,
            {"gateway": fake_gateway, "gateway.session_context": fake_session_ctx},
        ):
            self.assertEqual(_resolve_bound_session_key(), "discord:thread:123")
        self.assertEqual(seen_calls, [("HERMES_SESSION_KEY", "")])

    def test_returns_none_on_blank_non_string_error_or_missing_module(self) -> None:
        from waltz.hermes_adapter.context_guard import _resolve_bound_session_key

        fake_gateway = types.ModuleType("gateway")
        fake_session_ctx = types.ModuleType("gateway.session_context")
        fake_gateway.session_context = fake_session_ctx  # type: ignore[attr-defined]

        for bad_value in ("", "   ", None, 42):
            fake_session_ctx.get_session_env = (  # type: ignore[attr-defined]
                lambda name, default="", _v=bad_value: _v
            )
            with mock.patch.dict(
                sys.modules,
                {"gateway": fake_gateway, "gateway.session_context": fake_session_ctx},
            ):
                self.assertIsNone(_resolve_bound_session_key())

        def _boom(name: str, default: str = "") -> str:
            raise RuntimeError("session context failure")

        fake_session_ctx.get_session_env = _boom  # type: ignore[attr-defined]
        with mock.patch.dict(
            sys.modules,
            {"gateway": fake_gateway, "gateway.session_context": fake_session_ctx},
        ):
            self.assertIsNone(_resolve_bound_session_key())

        with mock.patch.dict(sys.modules, {"gateway.session_context": None}):
            self.assertIsNone(_resolve_bound_session_key())


if __name__ == "__main__":
    unittest.main()
