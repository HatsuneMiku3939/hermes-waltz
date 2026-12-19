"""Unit and integration tests for HermesMcpToolAdapter, HermesPluginToolAdapter, and M3 wiring."""

from __future__ import annotations

import json
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from waltz.hermes_adapter.mcp_port import HermesMcpToolAdapter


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


if __name__ == "__main__":
    unittest.main()
