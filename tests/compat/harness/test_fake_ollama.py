"""Offline unit tests for the deterministic fake loopback Ollama server."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

import pytest

from compat.harness import FakeOllamaServer
from waltz.hermes_adapter.filter_port import TRIAGE_JSON_SCHEMA


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = {"Content-Type": "application/json"} if payload is not None else {}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, json.loads(body) if body.strip().startswith("{") else {"raw": body}


def test_fake_ollama_lifecycle_discovery_and_owned_teardown() -> None:
    """FakeOllamaServer serves local metadata with >=64k context and tears down cleanly."""
    server = FakeOllamaServer(model_name="qwen3:4b-instruct", context_length=65536)
    with server:
        assert server.port > 0
        assert server.base_url == f"http://127.0.0.1:{server.port}"
        assert server.openai_base_url == f"http://127.0.0.1:{server.port}/v1"

        # Benign LM Studio probe in Hermes detect_local_server_type waterfall returns 404,
        # without recording a scenario error.
        status_lms, _ = _http_json(f"{server.base_url}/api/v1/models")
        assert status_lms == 404
        assert server.errors == []

        # Ollama /api/tags discovery.
        status_tags, tags = _http_json(f"{server.base_url}/api/tags")
        assert status_tags == 200
        assert any(m.get("name") == "qwen3:4b-instruct" for m in tags.get("models", []))

        # Ollama /api/show context >= 64000.
        status_show, show = _http_json(
            f"{server.base_url}/api/show",
            method="POST",
            payload={"name": "qwen3:4b-instruct"},
        )
        assert status_show == 200
        assert "num_ctx 65536" in str(show.get("parameters", ""))
        model_info = show.get("model_info", {})
        assert any(
            "context_length" in k and int(v) >= 64000
            for k, v in model_info.items()
            if isinstance(v, (int, float))
        )

        # OpenAI /v1/models listing.
        status_v1, v1_models = _http_json(f"{server.openai_base_url}/models")
        assert status_v1 == 200
        assert any(m.get("id") == "qwen3:4b-instruct" for m in v1_models.get("data", []))
        assert server.errors == []

    server.assert_stopped()
    with pytest.raises((urllib.error.URLError, OSError)):
        urllib.request.urlopen(f"{server.base_url}/api/tags", timeout=1.0)


def test_fake_ollama_light_triage_structured_json_and_no_credential_logging() -> None:
    """Light Triage returns valid schema-matching JSON and never records Authorization headers."""
    with FakeOllamaServer(model_name="qwen3:4b-instruct", context_length=65536) as server:
        status, body = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            headers={"Authorization": "Bearer synthetic-secret-must-not-be-stored"},
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [
                    {"role": "system", "content": "Triage classifier"},
                    {"role": "user", "content": "Route: personal\nFlight OZ102 gate changed"},
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "waltz_triage",
                        "schema": TRIAGE_JSON_SCHEMA,
                    },
                },
            },
        )
        assert status == 200, body
        choice = body["choices"][0]
        assert choice["finish_reason"] == "stop"
        decision = json.loads(choice["message"]["content"])
        assert set(decision.keys()) == {"should_notify", "urgency", "reason", "brief_hint"}
        assert isinstance(decision["should_notify"], bool)
        assert decision["urgency"] in {"high", "normal", "low"}
        assert decision["reason"].strip()
        assert decision["brief_hint"].strip()

        diag = server.diagnostics()
        assert diag["light_turns"] == 1
        assert diag["errors"] == []
        assert "synthetic-secret-must-not-be-stored" not in json.dumps(diag)


def test_fake_ollama_full_triage_bridge_tool_call_and_verified_result() -> None:
    """When Hermes offers bridge tools (tool_call), fake server emits real bridge call and verifies result."""
    token = "personal:0123456789abcdef"
    bridge_tools = [
        {
            "type": "function",
            "function": {
                "name": "tool_search",
                "parameters": {"type": "object", "properties": {"queries": {"type": "array"}}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "tool_describe",
                "parameters": {"type": "object", "properties": {"names": {"type": "array"}}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "tool_call",
                "parameters": {
                    "type": "object",
                    "properties": {"calls": {"type": "array"}},
                    "required": ["calls"],
                },
            },
        },
    ]
    user_prompt = (
        f'REQUIRED DECISION CONTRACT: call `waltz_record_triage` with `triage_token="{token}"`.\n'
        f"Triage token: {token}\n"
        '{"item_id": "evt-full-gate-01", "source": "gmail"}'
    )
    with FakeOllamaServer(model_name="qwen3:4b-instruct", context_length=65536) as server:
        # Turn 1: initial request -> bridge tool_call.
        status1, resp1 = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [{"role": "user", "content": user_prompt}],
                "tools": bridge_tools,
            },
        )
        assert status1 == 200, resp1
        choice1 = resp1["choices"][0]
        assert choice1["finish_reason"] == "tool_calls"
        msg1 = choice1["message"]
        assert msg1["role"] == "assistant"
        assert msg1["content"] is None
        assert len(msg1["tool_calls"]) == 1
        tc = msg1["tool_calls"][0]
        assert tc["type"] == "function"
        assert tc["function"]["name"] == "tool_call"
        outer_args = json.loads(tc["function"]["arguments"])
        assert len(outer_args["calls"]) == 1
        inner = outer_args["calls"][0]
        assert inner["name"] == "waltz_record_triage"
        assert inner["arguments"]["triage_token"] == token
        assert inner["arguments"]["notify"] is True
        assert inner["arguments"]["urgency"] == "high"
        assert inner["arguments"]["selected_item_ids"] == ["evt-full-gate-01"]

        # Turn 2: tool result confirming recorded=True -> short ordinary non-JSON final text.
        tool_result_payload = json.dumps(
            {
                "results": [
                    {
                        "name": "waltz_record_triage",
                        "output": json.dumps({"ok": True, "recorded": True, "triage_token": token}),
                    }
                ]
            }
        )
        status2, resp2 = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [
                    {"role": "user", "content": user_prompt},
                    msg1,
                    {"role": "tool", "tool_call_id": tc["id"], "content": tool_result_payload},
                ],
                "tools": bridge_tools,
            },
        )
        assert status2 == 200, resp2
        choice2 = resp2["choices"][0]
        assert choice2["finish_reason"] == "stop"
        final_text = choice2["message"]["content"]
        assert isinstance(final_text, str) and final_text.strip()
        # Final assistant text must NOT be a JSON decision fallback object.
        with pytest.raises(json.JSONDecodeError):
            json.loads(final_text)

        diag = server.diagnostics()
        assert diag["full_bridge_turns"] == 1
        assert diag["full_direct_turns"] == 0
        assert diag["tool_result_verified"] == 1
        assert diag["errors"] == []


def test_fake_ollama_full_triage_direct_tool_call_and_verified_result() -> None:
    """When Hermes offers waltz_record_triage directly, fake server emits a direct tool call."""
    token = "personal:fedcba9876543210"
    direct_tools = [
        {
            "type": "function",
            "function": {
                "name": "waltz_record_triage",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "triage_token": {"type": "string"},
                        "notify": {"type": "boolean"},
                        "urgency": {"type": "string"},
                        "reason": {"type": "string"},
                        "selected_item_ids": {"type": "array"},
                    },
                },
            },
        }
    ]
    user_prompt = (
        f'REQUIRED DECISION CONTRACT: call `waltz_record_triage` with `triage_token="{token}"`.\n'
        '{"item_id": "evt-full-gate-01"}'
    )
    with FakeOllamaServer(model_name="qwen3:4b-instruct", context_length=65536) as server:
        status1, resp1 = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [{"role": "user", "content": user_prompt}],
                "tools": direct_tools,
            },
        )
        assert status1 == 200, resp1
        tc = resp1["choices"][0]["message"]["tool_calls"][0]
        assert tc["function"]["name"] == "waltz_record_triage"
        args = json.loads(tc["function"]["arguments"])
        assert args["triage_token"] == token
        assert args["selected_item_ids"] == ["evt-full-gate-01"]

        status2, resp2 = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [
                    {"role": "user", "content": user_prompt},
                    resp1["choices"][0]["message"],
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(
                            {"ok": True, "recorded": True, "triage_token": token}
                        ),
                    },
                ],
                "tools": direct_tools,
            },
        )
        assert status2 == 200, resp2
        assert resp2["choices"][0]["finish_reason"] == "stop"
        diag = server.diagnostics()
        assert diag["full_direct_turns"] == 1
        assert diag["full_bridge_turns"] == 0
        assert diag["tool_result_verified"] == 1
        assert diag["errors"] == []


def test_fake_ollama_rejects_unexpected_tools_unverified_results_and_streaming() -> None:
    """Malformed, streaming, missing-tool, and unverified tool-result turns fail with 400."""
    token = "personal:1111222233334444"
    user_prompt = f'Triage token: {token}\n{{"item_id": "evt-full-gate-01"}}'
    unrelated_tools = [
        {
            "type": "function",
            "function": {"name": "unrelated_tool", "parameters": {"type": "object"}},
        }
    ]
    direct_tools = [
        {
            "type": "function",
            "function": {"name": "waltz_record_triage", "parameters": {"type": "object"}},
        }
    ]
    with FakeOllamaServer(model_name="qwen3:4b-instruct", context_length=65536) as server:
        # 1. Neither bridge nor direct tool offered.
        status_no_tool, body_no_tool = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [{"role": "user", "content": user_prompt}],
                "tools": unrelated_tools,
            },
        )
        assert status_no_tool == 400
        assert "waltz_record_triage" in json.dumps(body_no_tool)

        # 2. Streaming explicitly rejected.
        status_stream, body_stream = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "stream": True,
                "messages": [{"role": "user", "content": user_prompt}],
                "tools": direct_tools,
            },
        )
        assert status_stream == 400
        assert "stream" in json.dumps(body_stream).lower()

        # 3. Unverified tool result (recorded=False / wrong token / plain ACK) rejected.
        for bad_tool_content in (
            json.dumps({"ok": False, "error": "INVALID_ARGUMENT"}),
            json.dumps({"ok": True, "recorded": False, "triage_token": token}),
            json.dumps({"ok": True, "recorded": True, "triage_token": "personal:deadbeefdeadbeef"}),
            "acknowledged",
        ):
            status_bad, _ = _http_json(
                f"{server.openai_base_url}/chat/completions",
                method="POST",
                payload={
                    "model": "qwen3:4b-instruct",
                    "messages": [
                        {"role": "user", "content": user_prompt},
                        {"role": "tool", "tool_call_id": "call_1", "content": bad_tool_content},
                    ],
                    "tools": direct_tools,
                },
            )
            assert status_bad == 400

        # 4. Neither response_format nor tools -> rejected.
        status_neither, _ = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [{"role": "user", "content": "hello"}],
            },
        )
        assert status_neither == 400

        # 5. Missing triage token in Full Triage -> rejected.
        status_notok, _ = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [{"role": "user", "content": "no token here"}],
                "tools": direct_tools,
            },
        )
        assert status_notok == 400

        # 6. Unexpected endpoint -> 404 and recorded error.
        status_404, _ = _http_json(f"{server.base_url}/v1/unexpected-endpoint")
        assert status_404 == 404

        assert len(server.errors) >= 8
