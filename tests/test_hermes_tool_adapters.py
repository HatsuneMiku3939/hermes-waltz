"""Unit and integration tests for HermesMcpToolAdapter, HermesPluginToolAdapter, and M3 wiring."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from dashboard.plugin_api import WaltzDashboardService
from waltz.hermes_adapter.mcp_port import HermesMcpToolAdapter
from waltz.hermes_adapter.plugin import WaltzPluginRuntime
from waltz.hermes_adapter.plugin_port import HermesPluginToolAdapter
from waltz.hermes_adapter.redaction import sanitize_error_detail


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


class TestHermesMcpToolAdapter(unittest.TestCase):
    def test_prefers_structured_content_and_parses_json_result(self) -> None:
        adapter_sc = HermesMcpToolAdapter(
            call_mcp_fn=lambda *_a: {
                "ok": True,
                "result": "ignored",
                "structuredContent": [{"id": "n1", "title": "Structured"}],
            }
        )
        res = adapter_sc.call_readonly("github", "list_notifications", {}, "c1")
        self.assertEqual(res, {"ok": True, "result": [{"id": "n1", "title": "Structured"}]})

        adapter_str = HermesMcpToolAdapter(
            call_mcp_fn=lambda *_a: {
                "ok": True,
                "result": json.dumps([{"id": "n2", "title": "Parsed"}]),
            }
        )
        res2 = adapter_str.call_readonly("github", "list_notifications", {}, "c2")
        self.assertEqual(res2, {"ok": True, "result": [{"id": "n2", "title": "Parsed"}]})

    def test_truncated_response_fails_closed(self) -> None:
        adapter = HermesMcpToolAdapter(
            call_mcp_fn=lambda *_a: {
                "ok": True,
                "result": '[{"id": "1"}… [truncated]',
                "truncated": True,
            }
        )
        res = adapter.call_readonly("github", "list_notifications", {}, "c1")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "TRUNCATED_RESPONSE")

    def test_maps_permission_error_to_policy_denied_and_redacts_secrets(self) -> None:
        def deny(*_a: Any) -> Any:
            raise PermissionError("Denied with token ghp_secret1234567890abcdef")

        adapter = HermesMcpToolAdapter(call_mcp_fn=deny)
        res = adapter.call_readonly("github", "list_notifications", {}, "c1")
        self.assertEqual(res["error"]["code"], "POLICY_DENIED")
        self.assertNotIn("ghp_secret1234567890abcdef", res["error"]["message"])
        self.assertIn("[REDACTED]", res["error"]["message"])

        def boom(*_a: Any) -> Any:
            raise RuntimeError("Auth failed: Bearer super_secret_token_value")

        adapter_boom = HermesMcpToolAdapter(call_mcp_fn=boom)
        res_boom = adapter_boom.call_readonly("github", "list_notifications", {}, "c2")
        self.assertEqual(res_boom["error"]["code"], "PROVIDER_ERROR")
        self.assertNotIn("super_secret_token_value", res_boom["error"]["message"])
        self.assertIn("[REDACTED]", res_boom["error"]["message"])

        adapter_env_str = HermesMcpToolAdapter(
            call_mcp_fn=lambda *_a: {"ok": False, "error": "Upstream error ghp_envtoken1234567890"}
        )
        res_env_str = adapter_env_str.call_readonly("github", "list_notifications", {}, "c3")
        self.assertEqual(res_env_str["error"]["code"], "PROVIDER_ERROR")
        self.assertNotIn("ghp_envtoken1234567890", res_env_str["error"]["message"])
        self.assertIn("[REDACTED]", res_env_str["error"]["message"])

        adapter_env_dict = HermesMcpToolAdapter(
            call_mcp_fn=lambda *_a: {
                "ok": False,
                "error": {"code": "RATE_LIMITED", "message": "Token Bearer abcdef1234567890"},
            }
        )
        res_env_dict = adapter_env_dict.call_readonly("github", "list_notifications", {}, "c4")
        self.assertEqual(res_env_dict["error"]["code"], "RATE_LIMITED")
        self.assertNotIn("abcdef1234567890", res_env_dict["error"]["message"])
        self.assertIn("[REDACTED]", res_env_dict["error"]["message"])

    def test_invalid_json_unavailable_ctx_and_pre_dispatch_policy(self) -> None:
        adapter_bad_json = HermesMcpToolAdapter(
            call_mcp_fn=lambda *_a: {"ok": True, "result": "not-json"}
        )
        res = adapter_bad_json.call_readonly("github", "list_notifications", {}, "c1")
        self.assertEqual(res["error"]["code"], "INVALID_RESPONSE")

        adapter_no_ctx = HermesMcpToolAdapter()
        res_no_ctx = adapter_no_ctx.call_readonly("github", "list_notifications", {}, "c2")
        self.assertEqual(res_no_ctx["error"]["code"], "PROVIDER_ERROR")

        called: list[str] = []
        adapter_policy = HermesMcpToolAdapter(
            call_mcp_fn=lambda *a: called.append(a[1]) or {"ok": True, "result": []}
        )
        denied = adapter_policy.call_readonly("github", "delete_issue", {}, "c3")
        self.assertEqual(denied["error"]["code"], "WRITE_TOOL_BLOCKED")
        self.assertEqual(called, [])

    def test_binds_owner_home_profile_scope(self) -> None:
        observed_homes: list[Path | None] = []

        @contextmanager
        def fake_bind(owner_home: Path | None) -> Any:
            observed_homes.append(owner_home)
            yield

        with patch("waltz.hermes_adapter.mcp_port.bind_profile_scope", side_effect=fake_bind):
            adapter = HermesMcpToolAdapter(
                owner_home="/profiles/profile-b",
                call_mcp_fn=lambda *_a: {"ok": True, "result": []},
            )
            res = adapter.call_readonly("github", "list_notifications", {}, "c1")
        self.assertTrue(res["ok"])
        self.assertEqual(observed_homes, [Path("/profiles/profile-b")])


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


class TestRuntimeAndDashboardM3Wiring(unittest.TestCase):
    def test_configure_seed_poll_revoke_and_sibling_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            owner_home = Path(tmp) / "home"
            data_dir = owner_home / "plugin-data" / "hermes-waltz"
            data_dir.mkdir(parents=True)

            allow_github = True
            mcp_items = [
                {
                    "id": "notif-1",
                    "subject": {"title": "Initial PR"},
                    "updated_at": "2026-12-19T10:05:00Z",
                    "repository": {"full_name": "org/repo"},
                }
            ]

            def fake_call_mcp(
                server: str,
                tool: str,
                arguments: dict[str, Any],
                timeout: float,
            ) -> dict[str, Any]:
                del tool, arguments, timeout
                if not allow_github or server != "github":
                    raise PermissionError(f"Server {server!r} not in mcp_allowlist")
                return {"ok": True, "result": json.dumps(mcp_items)}

            def fake_dispatch_tool(tool: str, arguments: dict[str, Any]) -> str:
                del tool, arguments
                return json.dumps(
                    {
                        "items": [
                            {
                                "id": "t1",
                                "title": "Plugin task",
                                "updated": "2026-12-19T10:05:00Z",
                            }
                        ]
                    }
                )

            ctx = FakeCtx(
                data_dir,
                owner_home,
                call_mcp_fn=fake_call_mcp,
                dispatch_tool_fn=fake_dispatch_tool,
            )
            connector = FakeConnector(
                messages=[
                    {
                        "messageId": "m1",
                        "subject": "Hello",
                        "messageTimestamp": "2026-12-19T09:00:00Z",
                    }
                ]
            )
            runtime = WaltzPluginRuntime(
                ctx,
                clock=FakeClock(),
                connector=connector,
            )
            try:
                bind_res = json.loads(
                    runtime.handle_bind(
                        {
                            "route_id": "personal",
                            "session_key": "discord:123",
                            "sources": ["gmail"],
                            "seed": True,
                        }
                    )
                )
                self.assertTrue(bind_res["ok"])

                # Reject unsafe MCP tool via waltz_configure.
                bad_cfg = json.loads(
                    runtime.handle_configure(
                        {
                            "route_id": "personal",
                            "custom_sources": [
                                {
                                    "name": "bad",
                                    "kind": "mcp",
                                    "server": "github",
                                    "tool": "mark_all_notifications_read",
                                }
                            ],
                        }
                    )
                )
                self.assertFalse(bad_cfg["ok"])

                # Configure valid MCP and plugin custom sources via waltz_configure.
                ok_cfg = json.loads(
                    runtime.handle_configure(
                        {
                            "route_id": "personal",
                            "triage_enabled": False,
                            "custom_sources": [
                                {
                                    "name": "github_notifications",
                                    "kind": "mcp",
                                    "server": "github",
                                    "tool": "list_notifications",
                                    "id_field": "id",
                                    "title_field": "subject.title",
                                    "timestamp_field": "updated_at",
                                    "snippet_field": "repository.full_name",
                                },
                                {
                                    "name": "custom_tasks",
                                    "kind": "plugin",
                                    "tool": "custom_list_tasks",
                                },
                            ],
                        }
                    )
                )
                self.assertTrue(ok_cfg["ok"])

                # First non-seed wake detects new MCP + plugin items.
                wake1 = json.loads(runtime.handle_wake_now({"route_id": "personal"}))
                self.assertTrue(wake1["ok"])
                self.assertEqual(wake1["decision"], "DELIVERED")
                self.assertEqual(wake1["changed_events"], 2)

                # Unchanged poll stays silent.
                wake2 = json.loads(runtime.handle_wake_now({"route_id": "personal"}))
                self.assertEqual(wake2["decision"], "SILENT")

                # Revoke github from mcp_allowlist without restarting runtime.
                allow_github = False
                connector.messages.append(
                    {
                        "messageId": "m2",
                        "subject": "New Gmail",
                        "messageTimestamp": "2026-12-19T10:10:00Z",
                    }
                )
                wake3 = json.loads(runtime.handle_wake_now({"route_id": "personal"}))
                self.assertEqual(wake3["decision"], "DELIVERED")
                # Sibling Gmail still delivered despite revoked MCP source error.
                self.assertEqual(wake3["changed_events"], 1)
                errors_by_source = {
                    entry["source"]: entry["error"] for entry in wake3["source_errors"]
                }
                self.assertIn("github_notifications", errors_by_source)
                self.assertIn("POLICY_DENIED", errors_by_source["github_notifications"])

                # Dashboard API shares the same save-time validation.
                svc = WaltzDashboardService(db_path=runtime.db_path)
                with self.assertRaises(ValueError):
                    svc.update_route(
                        "personal",
                        {
                            "custom_sources": [
                                {
                                    "name": "bad_plugin",
                                    "kind": "plugin",
                                    "tool": "mcp_github_list_notifications",
                                }
                            ]
                        },
                    )
                dash_ok = svc.update_route(
                    "personal",
                    {
                        "custom_sources": [
                            {
                                "name": "github_notifications",
                                "kind": "mcp",
                                "server": "github",
                                "tool": "list_notifications",
                            }
                        ]
                    },
                )
                self.assertTrue(dash_ok["ok"])
            finally:
                runtime.close()

    def test_builtin_phone_calendar_works_while_custom_plugin_rejects_mobile_calendar_events(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            owner_home = Path(tmp) / "home"
            data_dir = owner_home / "plugin-data" / "hermes-waltz"
            data_dir.mkdir(parents=True)

            def fake_dispatch(tool: str, arguments: dict[str, Any]) -> str:
                del arguments
                if tool == "mobile_calendar_events":
                    return json.dumps(
                        {
                            "status": "succeeded",
                            "result": {
                                "status": "succeeded",
                                "data": {
                                    "events": [
                                        {
                                            "id": "ev-1",
                                            "summary": "Dentist",
                                            "start": "2026-12-19T12:00:00Z",
                                        }
                                    ]
                                },
                            },
                        }
                    )
                return json.dumps({"items": []})

            ctx = FakeCtx(data_dir, owner_home, dispatch_tool_fn=fake_dispatch)
            runtime = WaltzPluginRuntime(ctx, clock=FakeClock(), connector=FakeConnector())
            try:
                bind_res = json.loads(
                    runtime.handle_bind(
                        {
                            "route_id": "personal",
                            "session_key": "discord:123",
                            "sources": ["phone_calendar"],
                            "seed": True,
                        }
                    )
                )
                self.assertTrue(bind_res["ok"])
                self.assertEqual(bind_res["wake"]["source_errors"], [])

                bad_custom = json.loads(
                    runtime.handle_configure(
                        {
                            "route_id": "personal",
                            "custom_sources": [
                                {
                                    "name": "sneaky_cal",
                                    "kind": "plugin",
                                    "tool": "mobile_calendar_events",
                                }
                            ],
                        }
                    )
                )
                self.assertFalse(bad_custom["ok"])
            finally:
                runtime.close()

    def test_sanitize_error_detail_redacts_github_pat(self) -> None:
        out = sanitize_error_detail("token=github_pat_11AA22BB33CC44DD55EE")
        self.assertEqual(out, "token=[REDACTED]")


if __name__ == "__main__":
    unittest.main()
