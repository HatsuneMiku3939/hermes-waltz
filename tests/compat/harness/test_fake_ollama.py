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

        # Ollama /api/ps running-model context probe (Hermes v1.1.3+).
        status_ps, ps_body = _http_json(f"{server.base_url}/api/ps")
        assert status_ps == 200
        assert ps_body == {
            "models": [
                {
                    "name": "qwen3:4b-instruct",
                    "model": "qwen3:4b-instruct",
                    "context_length": 65536,
                }
            ]
        }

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


def test_fake_ollama_wake_turn_direct_bridge_multi_turn_and_human_baseline() -> None:
    """Wake turns match the latest user message, support direct & bridge tools, and handle human baseline."""
    direct_wake_tools = [
        {
            "type": "function",
            "function": {
                "name": "waltz_get_wake_payload",
                "parameters": {"type": "object", "properties": {"outbox_id": {"type": "integer"}}},
            },
        }
    ]
    bridge_tools = [
        {
            "type": "function",
            "function": {
                "name": "tool_call",
                "parameters": {"type": "object", "properties": {"calls": {"type": "array"}}},
            },
        }
    ]
    with FakeOllamaServer(model_name="qwen3:4b-instruct", context_length=65536) as server:
        # Human baseline turn returns deterministic ack without error.
        st_h, resp_h = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [{"role": "user", "content": "[e2e-human-baseline] hello"}],
                "tools": direct_wake_tools,
            },
        )
        assert st_h == 200
        assert resp_h["choices"][0]["message"]["content"] == "ack:human-baseline"

        # Wake turn #1 (direct) with prior human turn in history.
        pointer1 = "[hermes-waltz] route=personal trigger=poll outbox_id=42\nCall waltz_get_wake_payload(outbox_id=42)."
        st_w1, resp_w1 = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [
                    {"role": "user", "content": "[e2e-human-baseline] hello"},
                    {"role": "assistant", "content": "ack:human-baseline"},
                    {"role": "user", "content": pointer1},
                ],
                "tools": direct_wake_tools,
            },
        )
        assert st_w1 == 200
        tc1 = resp_w1["choices"][0]["message"]["tool_calls"][0]
        assert tc1["function"]["name"] == "waltz_get_wake_payload"
        assert json.loads(tc1["function"]["arguments"]) == {"outbox_id": 42}

        # Wake turn #1 tool result -> final briefing noting auto_actions present.
        st_w2, resp_w2 = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [
                    {"role": "user", "content": pointer1},
                    resp_w1["choices"][0]["message"],
                    {
                        "role": "tool",
                        "tool_call_id": tc1["id"],
                        "content": json.dumps(
                            {
                                "ok": True,
                                "outbox_id": 42,
                                "payload": "Wake summary\nPre-authorized Auto-Actions:\n- archive",
                            }
                        ),
                    },
                ],
                "tools": direct_wake_tools,
            },
        )
        assert st_w2 == 200
        assert "outbox_id=42" in resp_w2["choices"][0]["message"]["content"]
        assert "auto_actions=present" in resp_w2["choices"][0]["message"]["content"]

        # Wake turn #2 (bridge) in the same session ignores earlier outbox_id=42 tool history.
        pointer2 = "[hermes-waltz] route=personal trigger=followup outbox_id=99\nCall waltz_get_wake_payload(outbox_id=99)."
        st_b1, resp_b1 = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [
                    {"role": "user", "content": pointer1},
                    {
                        "role": "tool",
                        "tool_call_id": "old",
                        "content": '{"ok":true,"outbox_id":42,"payload":"old"}',
                    },
                    {"role": "assistant", "content": "old briefing"},
                    {"role": "user", "content": pointer2},
                ],
                "tools": bridge_tools,
            },
        )
        assert st_b1 == 200
        tc2 = resp_b1["choices"][0]["message"]["tool_calls"][0]
        assert tc2["function"]["name"] == "tool_call"
        assert json.loads(tc2["function"]["arguments"]) == {
            "calls": [{"name": "waltz_get_wake_payload", "arguments": {"outbox_id": 99}}]
        }

        st_b2, resp_b2 = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [
                    {"role": "user", "content": pointer2},
                    resp_b1["choices"][0]["message"],
                    {
                        "role": "tool",
                        "tool_call_id": tc2["id"],
                        "content": json.dumps(
                            {
                                "results": [
                                    {
                                        "name": "waltz_get_wake_payload",
                                        "output": json.dumps(
                                            {
                                                "ok": True,
                                                "outbox_id": 99,
                                                "payload": "Follow-up due",
                                            }
                                        ),
                                    }
                                ]
                            }
                        ),
                    },
                ],
                "tools": bridge_tools,
            },
        )
        assert st_b2 == 200
        assert "outbox_id=99" in resp_b2["choices"][0]["message"]["content"]
        assert "auto_actions=absent" in resp_b2["choices"][0]["message"]["content"]

        diag = server.diagnostics()
        assert diag["human_baseline_turns"] == 1
        assert diag["wake_direct_turns"] == 1
        assert diag["wake_bridge_turns"] == 1
        assert diag["wake_final_turns"] == 2
        assert len(diag["recorded_wake_payloads"]) == 2
        assert diag["errors"] == []

        server.reset()
        after_reset = server.diagnostics()
        assert after_reset["request_counts"] == {}
        assert after_reset["wake_final_turns"] == 0
        assert after_reset["recorded_wake_payloads"] == []


def test_fake_ollama_fault_injection_and_optional_sse_streaming() -> None:
    """Queued one-shot faults trigger http_500, malformed_json, and timeout; optional SSE works."""
    light_payload = {
        "model": "qwen3:4b-instruct",
        "messages": [{"role": "user", "content": "triage item"}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "waltz_triage",
                "schema": {"type": "object", "properties": {"should_notify": {"type": "boolean"}}},
            },
        },
    }
    with FakeOllamaServer(
        model_name="qwen3:4b-instruct",
        context_length=65536,
        allow_streaming=True,
    ) as server:
        server.queue_fault("http_500")
        server.queue_fault("malformed_json")
        server.queue_fault("timeout", delay_sec=0.05)

        st1, _ = _http_json(
            f"{server.openai_base_url}/chat/completions", method="POST", payload=light_payload
        )
        assert st1 == 500

        req = urllib.request.Request(
            f"{server.openai_base_url}/chat/completions",
            data=json.dumps(light_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            assert resp.status == 200
            raw_malformed = resp.read().decode("utf-8")
        with pytest.raises(json.JSONDecodeError):
            json.loads(raw_malformed)

        st3, _ = _http_json(
            f"{server.openai_base_url}/chat/completions", method="POST", payload=light_payload
        )
        assert st3 == 504

        # Next request succeeds normally once fault queue is drained.
        st4, resp4 = _http_json(
            f"{server.openai_base_url}/chat/completions", method="POST", payload=light_payload
        )
        assert st4 == 200
        assert json.loads(resp4["choices"][0]["message"]["content"])["should_notify"] is True
        assert server.errors == []

        # Minimal SSE response when allow_streaming=True.
        sse_req = urllib.request.Request(
            f"{server.openai_base_url}/chat/completions",
            data=json.dumps({**light_payload, "stream": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(sse_req, timeout=5.0) as resp:
            assert resp.status == 200
            assert "text/event-stream" in resp.headers.get("Content-Type", "")
            sse_text = resp.read().decode("utf-8")
        assert "data: [DONE]" in sse_text
        assert "chat.completion.chunk" in sse_text

        # Non-triage auxiliary json_schema (e.g., title generation) does not increment light_turns.
        before_light = server.diagnostics()["light_turns"]
        st_aux, resp_aux = _http_json(
            f"{server.openai_base_url}/chat/completions",
            method="POST",
            payload={
                "model": "qwen3:4b-instruct",
                "messages": [{"role": "user", "content": "Generate a short title"}],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "session_title",
                        "schema": {"type": "object", "properties": {"title": {"type": "string"}}},
                    },
                },
            },
        )
        assert st_aux == 200
        assert json.loads(resp_aux["choices"][0]["message"]["content"])["title"] == "Synthetic"
        assert server.diagnostics()["light_turns"] == before_light

        # SSE tool_calls delta chunk on a wake turn.
        wake_sse_req = urllib.request.Request(
            f"{server.openai_base_url}/chat/completions",
            data=json.dumps(
                {
                    "model": "qwen3:4b-instruct",
                    "stream": True,
                    "messages": [
                        {
                            "role": "user",
                            "content": "[hermes-waltz] route=personal trigger=poll outbox_id=7",
                        }
                    ],
                    "tools": [
                        {
                            "type": "function",
                            "function": {
                                "name": "waltz_get_wake_payload",
                                "parameters": {"type": "object"},
                            },
                        }
                    ],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(wake_sse_req, timeout=5.0) as resp:
            assert resp.status == 200
            wake_sse = resp.read().decode("utf-8")
        assert "waltz_get_wake_payload" in wake_sse
        assert '"finish_reason": "tool_calls"' in wake_sse
        assert "data: [DONE]" in wake_sse
