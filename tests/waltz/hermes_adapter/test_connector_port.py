"""Offline unit tests for waltz.hermes_adapter and root plugin entrypoint."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import types
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

from tests.waltz.hermes_adapter.test_profile_scope import FakeHermesRuntime
from waltz.hermes_adapter import (
    HermesConnectorAdapter,
    HermesPluginToolAdapter,
)
from waltz.sources.phone import (
    READONLY_PHONE_TOOLS,
)


class TestHermesConnectorAdapter(unittest.TestCase):
    def test_enforces_readonly_allowlist_before_dispatch(self) -> None:
        dispatched: list[tuple[str, dict[str, Any], str]] = []

        def fake_dispatch(name: str, arguments: dict[str, Any], call_id: str) -> str:
            dispatched.append((name, arguments, call_id))
            return json.dumps({"ok": True})

        adapter = HermesConnectorAdapter(dispatch_fn=fake_dispatch)
        result = adapter.call_readonly(
            "connectors__gmail__SEND_EMAIL",
            {"to": "someone@example.com"},
            "call-1",
        )
        self.assertEqual(result["error"]["code"], "POLICY_DENIED")
        self.assertEqual(dispatched, [])

    def test_allows_generic_readonly_tools_and_blocks_writes(self) -> None:
        dispatched: list[tuple[str, dict[str, Any], str]] = []

        def fake_dispatch(name: str, arguments: dict[str, Any], call_id: str) -> str:
            dispatched.append((name, arguments, call_id))
            return json.dumps({"response": {"data": {"items": []}}})

        adapter = HermesConnectorAdapter(dispatch_fn=fake_dispatch)

        ok_res = adapter.call_readonly(
            "connectors__github__LIST_ISSUES",
            {"owner": "acme"},
            "call-gh-1",
        )
        self.assertIn("response", ok_res)
        self.assertEqual(len(dispatched), 1)
        self.assertEqual(dispatched[0][0], "connectors__github__LIST_ISSUES")

        for write_tool in (
            "connectors__github__DELETE_ISSUE",
            "connectors__linear__CREATE_ISSUE",
            "connectors__slack__POST_MESSAGE",
        ):
            denied = adapter.call_readonly(write_tool, {}, "call-bad")
            self.assertEqual(denied["error"]["code"], "POLICY_DENIED")
        self.assertEqual(len(dispatched), 1)

    def test_preserves_hermes_home_during_dispatch_and_restores_on_exit(self) -> None:
        observed_homes: list[tuple[Path, str | None]] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            process_home = Path(tmpdir) / "process-home"
            owner_home = Path(tmpdir) / "owner-home"
            prior_home = "/tmp/prior-hermes-home"
            fake_hermes = FakeHermesRuntime(
                process_home=process_home,
                profile_secrets={
                    process_home: {"CONNECTOR_KEY": "process-secret"},
                    owner_home: {"CONNECTOR_KEY": "owner-secret"},
                },
            )
            modules = fake_hermes.build_modules()
            hermes_constants = modules["hermes_constants"]
            secret_scope = modules["agent.secret_scope"]

            def fake_dispatch(name: str, arguments: dict[str, Any], call_id: str) -> str:
                del name, arguments, call_id
                observed_homes.append(
                    (hermes_constants.get_hermes_home(), os.environ.get("HERMES_HOME"))
                )
                self.assertEqual(secret_scope.get_secret("CONNECTOR_KEY"), "owner-secret")
                return json.dumps({"response": {"successful": True, "data": {"messages": []}}})

            with (
                mock.patch.dict(sys.modules, modules),
                mock.patch.dict(os.environ, {"HERMES_HOME": prior_home}, clear=False),
            ):
                adapter = HermesConnectorAdapter(
                    owner_home=owner_home,
                    dispatch_fn=fake_dispatch,
                )
                result = adapter.call_readonly(
                    "connectors__gmail__FETCH_EMAILS",
                    {"max_results": 5},
                    "call-2",
                )
                self.assertEqual(observed_homes, [(owner_home, prior_home)])
                self.assertEqual(hermes_constants.get_hermes_home(), process_home)
                self.assertEqual(os.environ.get("HERMES_HOME"), prior_home)
                self.assertTrue(result["response"]["successful"])

    def test_restores_absent_hermes_home_even_when_dispatch_raises(self) -> None:
        observed_homes: list[tuple[Path, str | None]] = []

        with tempfile.TemporaryDirectory() as tmpdir:
            process_home = Path(tmpdir) / "process-home"
            owner_home = Path(tmpdir) / "owner-home"
            fake_hermes = FakeHermesRuntime(
                process_home=process_home,
                profile_secrets={owner_home: {"CONNECTOR_KEY": "owner-secret"}},
            )
            modules = fake_hermes.build_modules()
            hermes_constants = modules["hermes_constants"]

            def failing_dispatch(name: str, arguments: dict[str, Any], call_id: str) -> str:
                del name, arguments, call_id
                observed_homes.append(
                    (hermes_constants.get_hermes_home(), os.environ.get("HERMES_HOME"))
                )
                raise RuntimeError("boom")

            with (
                mock.patch.dict(sys.modules, modules),
                mock.patch.dict(os.environ, {}, clear=False),
            ):
                os.environ.pop("HERMES_HOME", None)
                adapter = HermesConnectorAdapter(
                    owner_home=owner_home,
                    dispatch_fn=failing_dispatch,
                )
                result = adapter.call_readonly(
                    "connectors__googlecalendar__EVENTS_LIST",
                    {},
                    "call-3",
                )
                self.assertEqual(observed_homes, [(owner_home, None)])
                self.assertEqual(hermes_constants.get_hermes_home(), process_home)
                self.assertNotIn("HERMES_HOME", os.environ)
                self.assertEqual(result["error"]["code"], "PROVIDER_ERROR")

    def test_handles_non_json_string_response(self) -> None:
        adapter = HermesConnectorAdapter(dispatch_fn=lambda *_args: "not-json")
        result = adapter.call_readonly("connectors__gmail__FETCH_EMAILS", {}, "call-4")
        self.assertEqual(result["error"]["code"], "INVALID_RESPONSE")

    def test_overlapping_profile_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home_a = Path(tmpdir) / "profile-a"
            home_b = Path(tmpdir) / "profile-b"
            ambient_env_home = str(home_a)
            fake_hermes = FakeHermesRuntime(
                process_home=home_a,
                profile_secrets={
                    home_a: {"SHARED_TOKEN": "token-a", "A_ONLY_KEY": "secret-only-a"},
                    home_b: {"SHARED_TOKEN": "token-b"},
                },
                launch_only_env={"LAUNCH_ONLY_KEY": "launch-only-a"},
                process_multiplex=True,
            )
            modules = fake_hermes.build_modules()
            hermes_constants = modules["hermes_constants"]
            secret_scope = modules["agent.secret_scope"]

            # 1. Verify scope is active BEFORE lazy dispatcher resolution (connector import & device ctx lookup).
            resolution_observations: dict[str, tuple[Path, str | None, str | None]] = {}

            class LazyConnectorDispatchModule(types.ModuleType):
                @property
                def dispatch_connector_call(self) -> Callable[..., Any]:
                    resolution_observations["connector"] = (
                        hermes_constants.get_hermes_home(),
                        secret_scope.get_secret("SHARED_TOKEN"),
                        os.environ.get("HERMES_HOME"),
                    )

                    def _call(tool_name: str, arguments: dict[str, Any], call_id: str) -> str:
                        del tool_name, arguments, call_id
                        return json.dumps(
                            {"ok": True, "owner": str(hermes_constants.get_hermes_home())}
                        )

                    return _call

            tools_pkg = types.ModuleType("tools")
            connectors_pkg = types.ModuleType("tools.connectors")
            dispatch_mod = LazyConnectorDispatchModule("tools.connectors.dispatch")
            connectors_pkg.dispatch = dispatch_mod  # type: ignore[attr-defined]
            tools_pkg.connectors = connectors_pkg  # type: ignore[attr-defined]
            lazy_modules = {
                **modules,
                "tools": tools_pkg,
                "tools.connectors": connectors_pkg,
                "tools.connectors.dispatch": dispatch_mod,
            }

            class LazyDeviceCtx:
                @property
                def dispatch_tool(self) -> Callable[[str, dict[str, Any]], str]:
                    resolution_observations["device"] = (
                        hermes_constants.get_hermes_home(),
                        secret_scope.get_secret("SHARED_TOKEN"),
                        os.environ.get("HERMES_HOME"),
                    )

                    def _dispatch_tool(tool_name: str, arguments: dict[str, Any]) -> str:
                        del tool_name, arguments
                        return json.dumps(
                            {
                                "status": "succeeded",
                                "result": {
                                    "status": "succeeded",
                                    "owner": str(hermes_constants.get_hermes_home()),
                                },
                            }
                        )

                    return _dispatch_tool

            with (
                mock.patch.dict(sys.modules, lazy_modules),
                mock.patch.dict(os.environ, {"HERMES_HOME": ambient_env_home}, clear=False),
            ):
                conn_res = HermesConnectorAdapter(owner_home=home_b).call_readonly(
                    "connectors__gmail__FETCH_EMAILS", {}, "lazy-conn"
                )
                dev_res = HermesPluginToolAdapter(
                    ctx=LazyDeviceCtx(),
                    owner_home=home_b,
                    builtin_allowlist=READONLY_PHONE_TOOLS,
                ).call_readonly("mobile_reminders_list", {}, "lazy-dev")
                self.assertEqual(conn_res["owner"], str(home_b))
                self.assertEqual(dev_res["result"]["owner"], str(home_b))
                self.assertEqual(
                    resolution_observations["connector"],
                    (home_b, "token-b", ambient_env_home),
                )
                self.assertEqual(
                    resolution_observations["device"],
                    (home_b, "token-b", ambient_env_home),
                )
                self.assertEqual(hermes_constants.get_hermes_home(), home_a)
                self.assertEqual(os.environ.get("HERMES_HOME"), ambient_env_home)

            # 2. Barrier-synchronized overlapping dispatches across profile A and profile B
            #    for both HermesConnectorAdapter and HermesDeviceAdapter (success & failure).
            def _run_overlapping_case(adapter_kind: str, should_fail: bool) -> None:
                barrier = threading.Barrier(2, timeout=10.0)
                observations: dict[str, dict[str, Any]] = {}
                results: dict[str, dict[str, Any]] = {}
                errors: list[BaseException] = []

                def _make_dispatch(label: str) -> Callable[[str, dict[str, Any], str], str]:
                    def _dispatch(tool_name: str, arguments: dict[str, Any], call_id: str) -> str:
                        del tool_name, arguments, call_id
                        before_home = hermes_constants.get_hermes_home()
                        before_token = secret_scope.get_secret("SHARED_TOKEN")
                        before_a_only = secret_scope.get_secret("A_ONLY_KEY")
                        before_launch = secret_scope.get_secret("LAUNCH_ONLY_KEY")
                        before_env = os.environ.get("HERMES_HOME")
                        barrier.wait()
                        after_home = hermes_constants.get_hermes_home()
                        after_token = secret_scope.get_secret("SHARED_TOKEN")
                        after_a_only = secret_scope.get_secret("A_ONLY_KEY")
                        after_launch = secret_scope.get_secret("LAUNCH_ONLY_KEY")
                        after_env = os.environ.get("HERMES_HOME")
                        observations[label] = {
                            "before_home": before_home,
                            "after_home": after_home,
                            "before_token": before_token,
                            "after_token": after_token,
                            "before_a_only": before_a_only,
                            "after_a_only": after_a_only,
                            "before_launch": before_launch,
                            "after_launch": after_launch,
                            "before_env": before_env,
                            "after_env": after_env,
                        }
                        if should_fail:
                            raise RuntimeError(f"boom-{label}")
                        if adapter_kind == "connector":
                            return json.dumps({"ok": True, "profile": label, "token": after_token})
                        return json.dumps(
                            {
                                "status": "succeeded",
                                "result": {
                                    "status": "succeeded",
                                    "profile": label,
                                    "token": after_token,
                                },
                            }
                        )

                    return _dispatch

                def _run_worker(label: str, owner: Path) -> None:
                    try:
                        if adapter_kind == "connector":
                            adapter: Any = HermesConnectorAdapter(
                                owner_home=owner,
                                dispatch_fn=_make_dispatch(label),
                            )
                            results[label] = adapter.call_readonly(
                                "connectors__gmail__FETCH_EMAILS",
                                {"profile": label},
                                f"call-{label}",
                            )
                        else:
                            adapter = HermesPluginToolAdapter(
                                owner_home=owner,
                                builtin_allowlist=READONLY_PHONE_TOOLS,
                                dispatch_tool_fn=_make_dispatch(label),
                            )
                            results[label] = adapter.call_readonly(
                                "mobile_reminders_list",
                                {"profile": label},
                                f"call-{label}",
                            )
                        observations[label]["post_exit_home"] = hermes_constants.get_hermes_home()
                        observations[label]["post_exit_env"] = os.environ.get("HERMES_HOME")
                    except BaseException as exc:  # pragma: no cover - surfaced below
                        errors.append(exc)

                with (
                    mock.patch.dict(sys.modules, modules),
                    mock.patch.dict(os.environ, {"HERMES_HOME": ambient_env_home}, clear=False),
                ):
                    t_a = threading.Thread(target=_run_worker, args=("A", home_a))
                    t_b = threading.Thread(target=_run_worker, args=("B", home_b))
                    t_a.start()
                    t_b.start()
                    t_a.join(timeout=15.0)
                    t_b.join(timeout=15.0)
                    self.assertFalse(t_a.is_alive())
                    self.assertFalse(t_b.is_alive())
                    self.assertEqual(errors, [])
                    self.assertEqual(os.environ.get("HERMES_HOME"), ambient_env_home)

                self.assertEqual(observations["A"]["before_home"], home_a)
                self.assertEqual(observations["A"]["after_home"], home_a)
                self.assertEqual(observations["A"]["before_token"], "token-a")
                self.assertEqual(observations["A"]["after_token"], "token-a")
                self.assertEqual(observations["A"]["before_a_only"], "secret-only-a")
                self.assertEqual(observations["A"]["after_a_only"], "secret-only-a")
                self.assertEqual(observations["A"]["before_launch"], "launch-only-a")
                self.assertEqual(observations["A"]["after_launch"], "launch-only-a")
                self.assertEqual(observations["A"]["before_env"], ambient_env_home)
                self.assertEqual(observations["A"]["after_env"], ambient_env_home)
                self.assertEqual(observations["A"]["post_exit_home"], home_a)
                self.assertEqual(observations["A"]["post_exit_env"], ambient_env_home)

                self.assertEqual(observations["B"]["before_home"], home_b)
                self.assertEqual(observations["B"]["after_home"], home_b)
                self.assertEqual(observations["B"]["before_token"], "token-b")
                self.assertEqual(observations["B"]["after_token"], "token-b")
                self.assertIsNone(observations["B"]["before_a_only"])
                self.assertIsNone(observations["B"]["after_a_only"])
                self.assertIsNone(observations["B"]["before_launch"])
                self.assertIsNone(observations["B"]["after_launch"])
                self.assertEqual(observations["B"]["before_env"], ambient_env_home)
                self.assertEqual(observations["B"]["after_env"], ambient_env_home)
                self.assertEqual(observations["B"]["post_exit_home"], home_a)
                self.assertEqual(observations["B"]["post_exit_env"], ambient_env_home)

                if should_fail:
                    self.assertEqual(results["A"]["error"]["code"], "PROVIDER_ERROR")
                    self.assertIn("boom-A", results["A"]["error"]["message"])
                    self.assertEqual(results["B"]["error"]["code"], "PROVIDER_ERROR")
                    self.assertIn("boom-B", results["B"]["error"]["message"])
                elif adapter_kind == "connector":
                    self.assertEqual(results["A"]["profile"], "A")
                    self.assertEqual(results["A"]["token"], "token-a")
                    self.assertEqual(results["B"]["profile"], "B")
                    self.assertEqual(results["B"]["token"], "token-b")
                else:
                    self.assertEqual(results["A"]["result"]["profile"], "A")
                    self.assertEqual(results["A"]["result"]["token"], "token-a")
                    self.assertEqual(results["B"]["result"]["profile"], "B")
                    self.assertEqual(results["B"]["result"]["token"], "token-b")

            for adapter_kind in ("connector", "device"):
                for should_fail in (False, True):
                    _run_overlapping_case(adapter_kind, should_fail)


if __name__ == "__main__":
    unittest.main()
