"""Offline unit tests for waltz.hermes_adapter and root plugin entrypoint."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock
from unittest.mock import patch

from tests.waltz.hermes_adapter._fakes import (
    StubPluginContext,
)
from tests.waltz.hermes_adapter.test_profile_scope import FakeHermesRuntime
from waltz.hermes_adapter import (
    HermesPluginToolAdapter,
    WaltzPluginRuntime,
)
from waltz.sources.phone import (
    READONLY_PHONE_TOOLS,
    PhoneCalendarSource,
    PhoneRemindersSource,
)


class FakeClock:
    def __init__(self, now: datetime | None = None) -> None:
        self._now = now or datetime(2026, 12, 19, 10, 0, 0, tzinfo=UTC)

    def now_utc(self) -> datetime:
        return self._now


class FakeState:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = str(data_dir)


class FakeCtx:
    def __init__(
        self,
        data_dir: Path,
        owner_home: Path,
        *,
        call_mcp_fn: Any = None,
        dispatch_tool_fn: Any = None,
    ) -> None:
        self.state = FakeState(data_dir)
        self._owner_home = owner_home
        self._call_mcp_fn = call_mcp_fn
        self._dispatch_tool_fn = dispatch_tool_fn
        self.injected: list[dict[str, Any]] = []
        self.llm = None

    def get_config(self, key: str, default: Any = None) -> Any:
        if key == "owner_home":
            return str(self._owner_home)
        return default

    def call_mcp(
        self,
        server: str,
        tool: str,
        arguments: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        if self._call_mcp_fn is None:
            raise PermissionError(f"Server {server!r} not in mcp_allowlist")
        return self._call_mcp_fn(server, tool, arguments or {}, timeout)

    def dispatch_tool(self, tool: str, arguments: dict[str, Any]) -> Any:
        if self._dispatch_tool_fn is None:
            raise RuntimeError(f"Unknown tool {tool}")
        return self._dispatch_tool_fn(tool, arguments)

    def inject_message(self, content: str, role: str = "user", **kwargs: Any) -> bool:
        self.injected.append({"content": content, "role": role, **kwargs})
        return True


class FakeConnector:
    def __init__(self, messages: list[dict[str, Any]] | None = None) -> None:
        self.messages = messages or []

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        del tool_name, arguments, call_id
        return {"response": {"successful": True, "data": {"messages": list(self.messages)}}}


class TestHermesPhonePluginToolAdapter(unittest.TestCase):
    def test_blocks_writes_before_dispatch_and_allows_phone_tools(self) -> None:
        dispatched: list[tuple[str, dict[str, Any], str]] = []

        def fake_dispatch(name: str, arguments: dict[str, Any], call_id: str) -> str:
            dispatched.append((name, arguments, call_id))
            return json.dumps({"status": "succeeded", "result": {"status": "succeeded"}})

        adapter = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=fake_dispatch,
        )
        for blocked in (
            "mobile_reminder_create",
            "mobile_reminder_update",
            "mobile_reminder_complete",
            "mobile_calendar_create",
            "mobile_alarm_set",
        ):
            res = adapter.call_readonly(blocked, {"title": "x"}, "call-bad")
            self.assertIn(res["error"]["code"], {"POLICY_DENIED", "WRITE_TOOL_BLOCKED"})
        self.assertEqual(dispatched, [])

        ok = adapter.call_readonly("mobile_reminders_list", {"status": "incomplete"}, "call-1")
        self.assertEqual(ok["status"], "succeeded")
        self.assertEqual(len(dispatched), 1)

    def test_phone_sources_consume_nested_result_and_result_data_envelopes(self) -> None:
        reminders_envelope = {
            "status": "succeeded",
            "result": {
                "status": "succeeded",
                "data": {"reminders": [{"id": "r1", "title": "Pay rent"}]},
            },
        }
        adapter = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=lambda *_a: json.dumps(reminders_envelope),
        )
        items, err = PhoneRemindersSource(adapter).poll()
        self.assertIsNone(err)
        self.assertEqual([item.item_id for item in items], ["r1"])

        calendar_envelope = {
            "status": "succeeded",
            "result": {
                "status": "succeeded",
                "data": {"events": [{"id": "e1", "summary": "Standup"}]},
            },
        }
        adapter2 = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=lambda *_a: json.dumps(calendar_envelope),
        )
        cal_items, cal_err = PhoneCalendarSource(adapter2).poll()
        self.assertIsNone(cal_err)
        self.assertEqual([item.item_id for item in cal_items], ["e1"])

    def test_phone_sources_surface_pending_failed_and_inner_error_statuses(self) -> None:
        adapter_pending = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=lambda *_a: json.dumps({"status": "pending", "result": None}),
        )
        items, err = PhoneRemindersSource(adapter_pending).poll()
        self.assertEqual(items, [])
        self.assertIn("DEVICE_PENDING", err or "")

        adapter_failed = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=lambda *_a: json.dumps(
                {"status": "failed", "error": "device locked", "result": None}
            ),
        )
        _, err_failed = PhoneRemindersSource(adapter_failed).poll()
        self.assertIn("DEVICE_FAILED", err_failed or "")
        self.assertIn("device locked", err_failed or "")

        adapter_inner_err = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=lambda *_a: json.dumps(
                {"status": "unavailable", "result": {"error": "offline"}}
            ),
        )
        _, err_inner = PhoneRemindersSource(adapter_inner_err).poll()
        self.assertIn("DEVICE_UNAVAILABLE", err_inner or "")
        self.assertIn("offline", err_inner or "")

        # Outer status "succeeded" must not mask inner result.status or result.error.
        adapter_outer_ok_inner_fail = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=lambda *_a: json.dumps(
                {
                    "status": "succeeded",
                    "result": {"status": "failed", "error": "permission denied"},
                }
            ),
        )
        _, err_outer_ok_fail = PhoneRemindersSource(adapter_outer_ok_inner_fail).poll()
        self.assertIn("DEVICE_FAILED", err_outer_ok_fail or "")
        self.assertIn("permission denied", err_outer_ok_fail or "")

        adapter_outer_ok_inner_pending = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=lambda *_a: json.dumps(
                {"status": "succeeded", "result": {"status": "pending", "data": {}}}
            ),
        )
        _, err_outer_ok_pending = PhoneRemindersSource(adapter_outer_ok_inner_pending).poll()
        self.assertIn("DEVICE_PENDING", err_outer_ok_pending or "")

        adapter_outer_ok_inner_err = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=lambda *_a: json.dumps(
                {"status": "succeeded", "result": {"error": "bridge error"}}
            ),
        )
        _, err_outer_ok_bridge = PhoneRemindersSource(adapter_outer_ok_inner_err).poll()
        self.assertIn("bridge error", err_outer_ok_bridge or "")

    def test_non_json_exception_and_missing_ctx_return_error_payload(self) -> None:
        adapter = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=lambda *_a: "not-json",
        )
        res = adapter.call_readonly("mobile_reminders_list", {}, "call-1")
        self.assertEqual(res["error"]["code"], "INVALID_RESPONSE")

        def boom(*_a: Any) -> Any:
            raise RuntimeError("dispatch exploded")

        res2 = HermesPluginToolAdapter(
            builtin_allowlist=READONLY_PHONE_TOOLS,
            dispatch_tool_fn=boom,
        ).call_readonly("mobile_calendar_events", {}, "call-2")
        self.assertEqual(res2["error"]["code"], "PROVIDER_ERROR")
        self.assertIn("RuntimeError: dispatch exploded", res2["error"]["message"])

        res3 = HermesPluginToolAdapter(builtin_allowlist=READONLY_PHONE_TOOLS).call_readonly(
            "mobile_reminders_list", {}, "call-3"
        )
        self.assertEqual(res3["error"]["code"], "PROVIDER_ERROR")
        self.assertIn("dispatch unavailable", res3["error"]["message"])

        with tempfile.TemporaryDirectory() as tmpdir:
            ctx = StubPluginContext(Path(tmpdir))
            res4 = HermesPluginToolAdapter(
                ctx=ctx,
                builtin_allowlist=READONLY_PHONE_TOOLS,
            ).call_readonly("mobile_reminders_list", {}, "call-4")
            self.assertEqual(res4["error"]["code"], "PROVIDER_ERROR")

    def test_uses_ctx_dispatch_tool_with_context_home_override(self) -> None:
        observed: list[tuple[str, dict[str, Any], Path, str | None]] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            process_home = Path(tmpdir) / "process-home"
            owner_home = Path(tmpdir) / "owner-home"
            prior_home = "/tmp/prior-hermes-home"
            fake_hermes = FakeHermesRuntime(
                process_home=process_home,
                profile_secrets={owner_home: {"DEVICE_TOKEN": "tok-owner"}},
            )
            fakes = fake_hermes.build_modules()
            hermes_constants = fakes["hermes_constants"]

            class CtxWithDispatch:
                def dispatch_tool(self, tool_name: str, args: dict[str, Any]) -> str:
                    observed.append(
                        (
                            tool_name,
                            args,
                            hermes_constants.get_hermes_home(),
                            os.environ.get("HERMES_HOME"),
                        )
                    )
                    return json.dumps({"status": "succeeded", "result": {"status": "succeeded"}})

            with mock.patch.dict(sys.modules, fakes):
                with mock.patch.dict(os.environ, {"HERMES_HOME": prior_home}, clear=False):
                    adapter = HermesPluginToolAdapter(
                        ctx=CtxWithDispatch(),
                        owner_home=owner_home,
                        builtin_allowlist=READONLY_PHONE_TOOLS,
                    )
                    res = adapter.call_readonly("mobile_reminders_list", {"limit": 5}, "call-1")
                    self.assertEqual(res["status"], "succeeded")
                    self.assertEqual(
                        observed,
                        [
                            (
                                "mobile_reminders_list",
                                {"limit": 5},
                                owner_home,
                                prior_home,
                            )
                        ],
                    )
                    self.assertEqual(os.environ.get("HERMES_HOME"), prior_home)
                self.assertEqual(hermes_constants.get_hermes_home(), process_home)

                with mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("HERMES_HOME", None)

                    def failing_dispatch(name: str, arguments: dict[str, Any], call_id: str) -> str:
                        del name, arguments, call_id
                        raise RuntimeError("boom")

                    adapter_fail = HermesPluginToolAdapter(
                        owner_home=owner_home,
                        builtin_allowlist=READONLY_PHONE_TOOLS,
                        dispatch_tool_fn=failing_dispatch,
                    )
                    res_fail = adapter_fail.call_readonly("mobile_calendar_events", {}, "call-2")
                    self.assertEqual(res_fail["error"]["code"], "PROVIDER_ERROR")
                    self.assertIn("RuntimeError: boom", res_fail["error"]["message"])
                    self.assertNotIn("HERMES_HOME", os.environ)
                self.assertEqual(hermes_constants.get_hermes_home(), process_home)

    def test_dispatch_wraps_dispatch_in_profile_secret_scope(self) -> None:
        def run(
            multiplex: bool, dispatch_raises: bool
        ) -> tuple[dict[str, Any], list[str], list[str | None], str | None]:
            observed_env: list[str | None] = []
            owner_home = Path("/owner/home")
            fake_hermes = FakeHermesRuntime(
                process_home=owner_home,
                profile_secrets={owner_home: {"DEVICE_KEY": "launch-key"}},
                process_multiplex=multiplex,
            )
            fakes = fake_hermes.build_modules()

            def dispatch(name: str, args: dict[str, Any], call_id: str) -> str:
                del name, args, call_id
                fake_hermes.events.append("dispatch")
                observed_env.append(os.environ.get("HERMES_HOME"))
                if dispatch_raises:
                    raise RuntimeError("boom")
                return json.dumps({"status": "succeeded", "result": {"status": "succeeded"}})

            prior_home = "/tmp/prior-hermes-home"
            with (
                mock.patch.dict(sys.modules, fakes),
                mock.patch.dict(os.environ, {"HERMES_HOME": prior_home}, clear=False),
            ):
                adapter = HermesPluginToolAdapter(
                    owner_home=owner_home,
                    builtin_allowlist=READONLY_PHONE_TOOLS,
                    dispatch_tool_fn=dispatch,
                )
                result = adapter.call_readonly("mobile_reminders_list", {}, "call-1")
                after_env = os.environ.get("HERMES_HOME")
            return result, fake_hermes.events, observed_env, after_env

        res, events, observed_env, after_env = run(multiplex=True, dispatch_raises=False)
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(
            events,
            [
                "set_home:/owner/home",
                "set_secret_scope:/owner/home",
                "dispatch",
                "reset_secret_scope",
                "reset_home",
            ],
        )
        self.assertEqual(observed_env, ["/tmp/prior-hermes-home"])
        self.assertEqual(after_env, "/tmp/prior-hermes-home")

        failed, failed_events, failed_env, failed_after_env = run(
            multiplex=True, dispatch_raises=True
        )
        self.assertEqual(failed["error"]["code"], "PROVIDER_ERROR")
        self.assertIn("RuntimeError: boom", failed["error"]["message"])
        self.assertEqual(
            failed_events,
            [
                "set_home:/owner/home",
                "set_secret_scope:/owner/home",
                "dispatch",
                "reset_secret_scope",
                "reset_home",
            ],
        )
        self.assertEqual(failed_env, ["/tmp/prior-hermes-home"])
        self.assertEqual(failed_after_env, "/tmp/prior-hermes-home")

        res_plain, plain_events, plain_env, plain_after_env = run(
            multiplex=False, dispatch_raises=False
        )
        self.assertEqual(res_plain["status"], "succeeded")
        self.assertEqual(
            plain_events,
            [
                "set_home:/owner/home",
                "enter_launch_body",
                "dispatch",
                "exit_launch_body",
                "reset_home",
            ],
        )
        self.assertEqual(plain_env, ["/tmp/prior-hermes-home"])
        self.assertEqual(plain_after_env, "/tmp/prior-hermes-home")

        plain_failed, plain_failed_events, plain_failed_env, plain_failed_after_env = run(
            multiplex=False, dispatch_raises=True
        )
        self.assertEqual(plain_failed["error"]["code"], "PROVIDER_ERROR")
        self.assertIn("RuntimeError: boom", plain_failed["error"]["message"])
        self.assertEqual(
            plain_failed_events,
            [
                "set_home:/owner/home",
                "enter_launch_body",
                "dispatch",
                "exit_launch_body",
                "reset_home",
            ],
        )
        self.assertEqual(plain_failed_env, ["/tmp/prior-hermes-home"])
        self.assertEqual(plain_failed_after_env, "/tmp/prior-hermes-home")

    def test_cleans_up_home_override_when_secret_scope_setup_fails(self) -> None:
        owner_home = Path("/owner/home")
        fake_hermes = FakeHermesRuntime(
            process_home=owner_home,
            profile_secrets={owner_home: {}},
            process_multiplex=True,
        )
        fake_hermes.fail_owner_secret_scope = RuntimeError("scope boom")
        fakes = fake_hermes.build_modules()

        def dispatch(name: str, args: dict[str, Any], call_id: str) -> str:
            del name, args, call_id
            fake_hermes.events.append("dispatch")
            return json.dumps({"status": "succeeded", "result": {"status": "succeeded"}})

        with (
            mock.patch.dict(sys.modules, fakes),
            mock.patch.dict(os.environ, {"HERMES_HOME": "/tmp/prior-hermes-home"}, clear=False),
        ):
            adapter = HermesPluginToolAdapter(
                owner_home=owner_home,
                builtin_allowlist=READONLY_PHONE_TOOLS,
                dispatch_tool_fn=dispatch,
            )
            res = adapter.call_readonly("mobile_reminders_list", {}, "call-1")
            self.assertEqual(os.environ.get("HERMES_HOME"), "/tmp/prior-hermes-home")
        self.assertEqual(res["error"]["code"], "PROVIDER_ERROR")
        self.assertIn("RuntimeError: scope boom", res["error"]["message"])
        self.assertEqual(fake_hermes.events, ["set_home:/owner/home", "reset_home"])

    def test_foreign_owner_home_binds_profile_secret_scope_when_not_multiplexed(self) -> None:
        process_home = Path("/process/home")
        owner_home = Path("/foreign/home")
        fake_hermes = FakeHermesRuntime(
            process_home=process_home,
            profile_secrets={
                process_home: {"DEVICE_KEY": "process-key"},
                owner_home: {"DEVICE_KEY": "foreign-key"},
            },
            launch_only_env={"LAUNCH_ONLY": "launch-secret"},
            process_multiplex=False,
        )
        fakes = fake_hermes.build_modules()
        hermes_constants = fakes["hermes_constants"]
        secret_scope = fakes["agent.secret_scope"]

        observed: list[tuple[Path, str | None, str | None, str | None]] = []

        def dispatch(name: str, args: dict[str, Any], call_id: str) -> str:
            del name, args, call_id
            fake_hermes.events.append("dispatch")
            observed.append(
                (
                    hermes_constants.get_hermes_home(),
                    secret_scope.get_secret("DEVICE_KEY"),
                    secret_scope.get_secret("LAUNCH_ONLY"),
                    os.environ.get("HERMES_HOME"),
                )
            )
            return json.dumps({"status": "succeeded", "result": {"status": "succeeded"}})

        prior_home = "/tmp/prior-hermes-home"
        with (
            mock.patch.dict(sys.modules, fakes),
            mock.patch.dict(os.environ, {"HERMES_HOME": prior_home}, clear=False),
        ):
            adapter = HermesPluginToolAdapter(
                owner_home=owner_home,
                builtin_allowlist=READONLY_PHONE_TOOLS,
                dispatch_tool_fn=dispatch,
            )
            res = adapter.call_readonly("mobile_reminders_list", {}, "call-1")
            after_env = os.environ.get("HERMES_HOME")
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(
            fake_hermes.events,
            [
                "set_home:/foreign/home",
                "set_secret_scope:/foreign/home",
                "dispatch",
                "reset_secret_scope",
                "reset_home",
            ],
        )
        self.assertEqual(observed, [(owner_home, "foreign-key", None, prior_home)])
        self.assertEqual(after_env, prior_home)
        self.assertEqual(fake_hermes.build_calls, [owner_home])
        self.assertEqual(fake_hermes.launch_body_enters, 0)
        self.assertEqual(hermes_constants.get_hermes_home(), process_home)

    def test_import_error_falls_back_to_bare_dispatch(self) -> None:
        dispatched: list[tuple[str, dict[str, Any]]] = []

        def dispatch(name: str, args: dict[str, Any], call_id: str) -> str:
            del call_id
            dispatched.append((name, args))
            return json.dumps({"status": "succeeded", "result": {"status": "succeeded"}})

        # Standalone mode (both hermes_constants and agent.secret_scope absent) dispatches bare.
        standalone_modules = {
            "hermes_constants": None,
            "agent": None,
            "agent.secret_scope": None,
        }
        with (
            mock.patch.dict(sys.modules, standalone_modules),
            mock.patch.dict(os.environ, {"HERMES_HOME": "/tmp/prior-hermes-home"}, clear=False),
        ):
            adapter = HermesPluginToolAdapter(
                owner_home="/owner/home",
                builtin_allowlist=READONLY_PHONE_TOOLS,
                dispatch_tool_fn=dispatch,
            )
            res = adapter.call_readonly("mobile_reminders_list", {"limit": 1}, "call-1")
            self.assertEqual(os.environ.get("HERMES_HOME"), "/tmp/prior-hermes-home")
        self.assertEqual(res["status"], "succeeded")
        self.assertEqual(dispatched, [("mobile_reminders_list", {"limit": 1})])

        # Partially installed Hermes (missing binding APIs) must fail closed without dispatching.
        dispatched.clear()
        incomplete_modules = {
            "agent": types.ModuleType("agent"),
            "agent.secret_scope": types.ModuleType("agent.secret_scope"),
        }
        with (
            mock.patch.dict(sys.modules, incomplete_modules),
            mock.patch.dict(os.environ, {"HERMES_HOME": "/tmp/prior-hermes-home"}, clear=False),
        ):
            adapter_fail = HermesPluginToolAdapter(
                owner_home="/owner/home",
                builtin_allowlist=READONLY_PHONE_TOOLS,
                dispatch_tool_fn=dispatch,
            )
            res_fail = adapter_fail.call_readonly("mobile_reminders_list", {"limit": 1}, "call-2")
            self.assertEqual(os.environ.get("HERMES_HOME"), "/tmp/prior-hermes-home")
        self.assertEqual(res_fail["error"]["code"], "PROVIDER_ERROR")
        self.assertEqual(dispatched, [])

    def test_plugin_runtime_accepts_fake_builtin_plugin_port_for_phone_sources(self) -> None:
        class FakeDevice:
            def __init__(self) -> None:
                self.calls: list[tuple[str, dict[str, Any], str]] = []

            def call_readonly(
                self, tool_name: str, arguments: dict[str, Any], call_id: str
            ) -> dict[str, Any]:
                self.calls.append((tool_name, arguments, call_id))
                return {
                    "status": "succeeded",
                    "reminders": [{"id": "r1", "title": "Pay rent", "list": "Home"}],
                }

        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 16, 9, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            device = FakeDevice()
            runtime = WaltzPluginRuntime(ctx, clock=clock, builtin_plugin_port=device)
            runtime.register_tools()
            try:
                resp = json.loads(
                    ctx.tools["waltz_bind"]["handler"](
                        {
                            "route_id": "personal",
                            "session_key": "discord:dm:7",
                            "sources": ["phone_reminders"],
                            "seed": True,
                        }
                    )
                )
                self.assertTrue(resp["ok"])
                self.assertEqual(resp["sources"], ["phone_reminders"])
                self.assertEqual(resp["wake"]["source_errors"], [])
                self.assertEqual(device.calls[0][0], "mobile_reminders_list")
            finally:
                runtime.close()


class TestHermesPluginToolAdapter(unittest.TestCase):
    def test_parses_json_dict_list_and_redacts_errors(self) -> None:
        adapter_str = HermesPluginToolAdapter(
            dispatch_tool_fn=lambda *_a: json.dumps({"items": [{"id": "1"}]})
        )
        self.assertEqual(
            adapter_str.call_readonly("custom_list_items", {}, "c1"),
            {"items": [{"id": "1"}]},
        )

        adapter_list = HermesPluginToolAdapter(dispatch_tool_fn=lambda *_a: [{"id": "2"}])
        self.assertEqual(
            adapter_list.call_readonly("custom_list_items", {}, "c2"),
            {"ok": True, "result": [{"id": "2"}]},
        )

        adapter_err = HermesPluginToolAdapter(
            dispatch_tool_fn=lambda *_a: {
                "status": "failed",
                "error": "Failed with github_pat_1234567890abcdef",
            }
        )
        res = adapter_err.call_readonly("custom_list_items", {}, "c3")
        self.assertNotIn("github_pat_1234567890abcdef", res["error"])
        self.assertIn("[REDACTED]", res["error"])

        adapter_nested_err = HermesPluginToolAdapter(
            dispatch_tool_fn=lambda *_a: {
                "ok": False,
                "error": {"code": "ERR", "message": "Secret sk-1234567890abcdef"},
            }
        )
        res_nested = adapter_nested_err.call_readonly("custom_list_items", {}, "c4")
        self.assertNotIn("sk-1234567890abcdef", res_nested["error"]["message"])
        self.assertIn("[REDACTED]", res_nested["error"]["message"])

        def boom(*_a: Any) -> Any:
            raise RuntimeError("boom Bearer secret_plugin_token_1234")

        res_boom = HermesPluginToolAdapter(dispatch_tool_fn=boom).call_readonly(
            "custom_list_items", {}, "c5"
        )
        self.assertEqual(res_boom["error"]["code"], "PROVIDER_ERROR")
        self.assertNotIn("secret_plugin_token_1234", res_boom["error"]["message"])

        res_unavail = HermesPluginToolAdapter().call_readonly("custom_list_items", {}, "c6")
        self.assertEqual(res_unavail["error"]["code"], "PROVIDER_ERROR")

        res_bad_json = HermesPluginToolAdapter(
            dispatch_tool_fn=lambda *_a: "not-json"
        ).call_readonly("custom_list_items", {}, "c7")
        self.assertEqual(res_bad_json["error"]["code"], "INVALID_RESPONSE")

        res_scalar = HermesPluginToolAdapter(dispatch_tool_fn=lambda *_a: "42").call_readonly(
            "custom_list_items", {}, "c8"
        )
        self.assertEqual(res_scalar["error"]["code"], "INVALID_RESPONSE")

    def test_blocks_mcp_prefix_and_allows_first_class_builtin_allowlist(self) -> None:
        called: list[str] = []
        strict = HermesPluginToolAdapter(
            dispatch_tool_fn=lambda tool, *_a: called.append(tool) or {"items": []}
        )
        res_mcp = strict.call_readonly("mcp_github_list_notifications", {}, "c1")
        self.assertEqual(res_mcp["error"]["code"], "POLICY_DENIED")
        res_noun = strict.call_readonly("mobile_calendar_events", {}, "c2")
        self.assertEqual(res_noun["error"]["code"], "WRITE_TOOL_BLOCKED")
        self.assertEqual(called, [])

        first_class = HermesPluginToolAdapter(
            builtin_allowlist=frozenset({"mobile_calendar_events"}),
            dispatch_tool_fn=lambda tool, *_a: called.append(tool) or {"events": []},
        )
        res_ok = first_class.call_readonly("mobile_calendar_events", {}, "c3")
        self.assertEqual(res_ok, {"events": []})
        self.assertEqual(called, ["mobile_calendar_events"])

    def test_binds_owner_home_profile_scope(self) -> None:
        observed_homes: list[Path | None] = []

        @contextmanager
        def fake_bind(owner_home: Path | None) -> Any:
            observed_homes.append(owner_home)
            yield

        with patch("waltz.hermes_adapter.plugin_port.bind_profile_scope", side_effect=fake_bind):
            adapter = HermesPluginToolAdapter(
                owner_home="/profiles/profile-b",
                dispatch_tool_fn=lambda *_a: {"items": []},
            )
            res = adapter.call_readonly("custom_list_items", {}, "c1")
        self.assertEqual(res, {"items": []})
        self.assertEqual(observed_homes, [Path("/profiles/profile-b")])


if __name__ == "__main__":
    unittest.main()
