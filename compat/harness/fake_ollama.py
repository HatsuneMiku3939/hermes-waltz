"""Deterministic test-only fake loopback Ollama HTTP server for compatibility testing.

Serves only the local metadata and OpenAI-compatible ``/v1/chat/completions`` endpoints
exercised by Hermes Light and Full Triage, with zero external network calls, zero
credential recording, and strict verification of offered tool schemas and tool results.
"""

from __future__ import annotations

import http.server
import json
import re
import socket
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from compat.harness.config import DEFAULT_OLLAMA_CONTEXT_LENGTH, DEFAULT_OLLAMA_MODEL


@dataclass
class OllamaModelInfo:
    """Identity and metadata reported by the loopback Fake LLM server."""

    name: str
    digest: str = ""
    size_bytes: int = 0
    parameter_size: str = ""
    quantization_level: str = ""
    family: str = ""
    pulled: bool = False
    pull_duration_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "digest": self.digest,
            "size_bytes": self.size_bytes,
            "parameter_size": self.parameter_size,
            "quantization_level": self.quantization_level,
            "family": self.family,
            "pulled": self.pulled,
            "pull_duration_sec": round(self.pull_duration_sec, 3),
        }


_TRIAGE_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r'triage_token="([A-Za-z0-9_.-]+:[0-9a-f]{16})"'),
    re.compile(r"(?im)^\s*Triage token:\s*([A-Za-z0-9_.-]+:[0-9a-f]{16})\s*$"),
    re.compile(r"\b([A-Za-z0-9_.-]+:[0-9a-f]{16})\b"),
)
_ITEM_ID_RE = re.compile(r'"item_id"\s*:\s*"([^"]+)"')
_SELECTED_ITEM_ID_RE = re.compile(r"selected_item_ids=\['([^']+)'\]")
_BENIGN_NOT_FOUND_PATHS = frozenset({"/api/v1/models"})


def _message_text(content: Any) -> str:
    """Flatten OpenAI message content (string or content-part list) into plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return ""


def _extract_triage_token(messages: list[dict[str, Any]]) -> str | None:
    """Extract the current synthetic triage token from request messages."""
    for msg in messages:
        if msg.get("role") not in {"user", "system"}:
            continue
        text = _message_text(msg.get("content"))
        if not text:
            continue
        for pattern in _TRIAGE_TOKEN_PATTERNS:
            match = pattern.search(text)
            if match:
                return match.group(1)
    return None


def _extract_selected_item_ids(messages: list[dict[str, Any]]) -> list[str]:
    """Extract synthetic item IDs from the user prompt for deterministic triage arguments."""
    item_ids: list[str] = []
    for msg in messages:
        if msg.get("role") != "user":
            continue
        text = _message_text(msg.get("content"))
        for match in _ITEM_ID_RE.findall(text):
            if match and match not in item_ids:
                item_ids.append(match)
        if not item_ids:
            for match in _SELECTED_ITEM_ID_RE.findall(text):
                if match and match not in item_ids:
                    item_ids.append(match)
    return item_ids or ["evt-full-gate-01"]


def _extract_offered_tools(tools: Any) -> dict[str, dict[str, Any]]:
    """Map offered OpenAI function tool names to their function definitions."""
    if not isinstance(tools, list):
        return {}
    offered: dict[str, dict[str, Any]] = {}
    for entry in tools:
        if not isinstance(entry, dict):
            continue
        fn = entry.get("function")
        if isinstance(fn, dict) and isinstance(fn.get("name"), str) and fn["name"].strip():
            offered[fn["name"].strip()] = fn
    return offered


def _contains_recorded_triage_success(obj: Any, expected_token: str, *, depth: int = 0) -> bool:
    """Return True iff ``obj`` contains a structured ``waltz_record_triage`` success payload.

    Handles both direct JSON tool output and bridge-wrapped results where inner tool
    outputs may be serialized as nested JSON strings or dicts.
    """
    if depth > 8:
        return False
    if isinstance(obj, str):
        stripped = obj.strip()
        if not stripped or not (stripped.startswith("{") or stripped.startswith("[")):
            return False
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            return False
        return _contains_recorded_triage_success(parsed, expected_token, depth=depth + 1)
    if isinstance(obj, dict):
        if (
            obj.get("ok") is True
            and obj.get("recorded") is True
            and obj.get("triage_token") == expected_token
        ):
            return True
        return any(
            _contains_recorded_triage_success(val, expected_token, depth=depth + 1)
            for val in obj.values()
        )
    if isinstance(obj, list):
        return any(
            _contains_recorded_triage_success(item, expected_token, depth=depth + 1) for item in obj
        )
    return False


class FakeOllamaServer:
    """Loopback-only deterministic fake Ollama/OpenAI HTTP server for compat tests.

    Binds an ephemeral port on ``127.0.0.1``, never forwards to external providers,
    never stores credentials/headers, and fails loudly on malformed or unexpected
    requests instead of inventing fallback responses.
    """

    def __init__(
        self,
        *,
        model_name: str = DEFAULT_OLLAMA_MODEL,
        context_length: int = DEFAULT_OLLAMA_CONTEXT_LENGTH,
    ) -> None:
        self.model_name = model_name
        self.context_length = max(int(context_length), 1)
        self.port: int = 0
        self.host: str = ""
        self.base_url: str = ""
        self.openai_base_url: str = ""
        self.start_duration_sec: float = 0.0

        self._lock = threading.Lock()
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._request_counts: dict[str, int] = {}
        self._light_turns: int = 0
        self._full_bridge_turns: int = 0
        self._full_direct_turns: int = 0
        self._tool_result_verified: int = 0
        self._completion_seq: int = 0
        self._errors: list[str] = []

    @property
    def errors(self) -> list[str]:
        with self._lock:
            return list(self._errors)

    def model_info(self) -> OllamaModelInfo:
        """Return synthetic model metadata clearly marked as non-real fake fixture."""
        return OllamaModelInfo(
            name=self.model_name,
            digest="",
            size_bytes=0,
            parameter_size="synthetic",
            quantization_level="synthetic",
            family="fake",
            pulled=False,
            pull_duration_sec=0.0,
        )

    def diagnostics(self) -> dict[str, Any]:
        """Return non-sensitive counters and diagnostic errors for assertions/reporting."""
        with self._lock:
            return {
                "model": self.model_name,
                "context_length": self.context_length,
                "request_counts": dict(self._request_counts),
                "light_turns": self._light_turns,
                "full_bridge_turns": self._full_bridge_turns,
                "full_direct_turns": self._full_direct_turns,
                "tool_result_verified": self._tool_result_verified,
                "errors": list(self._errors),
            }

    def start(self) -> None:
        if self._server is not None:
            return
        t0 = time.monotonic()
        owner = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                owner._handle_request(self, method="GET", raw_body=b"")

            def do_POST(self) -> None:
                content_length_raw = self.headers.get("Content-Length", "0")
                try:
                    content_length = max(0, int(content_length_raw))
                except ValueError:
                    owner._send_error(self, 400, f"Invalid Content-Length: {content_length_raw!r}")
                    return
                raw_body = self.rfile.read(content_length) if content_length > 0 else b""
                owner._handle_request(self, method="POST", raw_body=raw_body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.daemon_threads = True
        self._server = server
        self.port = int(server.server_address[1])
        self.host = f"127.0.0.1:{self.port}"
        self.base_url = f"http://{self.host}"
        self.openai_base_url = f"{self.base_url}/v1"

        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.05},
            name=f"fake-ollama-{self.port}",
            daemon=True,
        )
        self._thread = thread
        thread.start()
        self.start_duration_sec = time.monotonic() - t0

    def stop(self) -> None:
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5.0)
            if thread.is_alive():
                raise RuntimeError(
                    f"FakeOllamaServer thread {thread.name!r} failed to exit during stop()"
                )

    def assert_stopped(self) -> None:
        """Assert that the fake server thread is stopped and loopback port is closed."""
        assert self._server is None, "FakeOllamaServer._server was not cleared"
        assert self._thread is None or not self._thread.is_alive(), (
            "FakeOllamaServer background thread is still alive"
        )
        if self.port > 0:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.5)
                rc = sock.connect_ex(("127.0.0.1", self.port))
            assert rc != 0, f"FakeOllamaServer port 127.0.0.1:{self.port} still accepts connections"

    def __enter__(self) -> FakeOllamaServer:
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()

    def _record_request(self, method: str, path: str) -> None:
        key = f"{method} {path}"
        with self._lock:
            self._request_counts[key] = self._request_counts.get(key, 0) + 1

    def _record_error(self, message: str) -> None:
        with self._lock:
            self._errors.append(message)

    def _next_seq(self) -> int:
        with self._lock:
            self._completion_seq += 1
            return self._completion_seq

    def _send_json(
        self,
        handler: http.server.BaseHTTPRequestHandler,
        status: int,
        payload: dict[str, Any],
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    def _send_error(
        self,
        handler: http.server.BaseHTTPRequestHandler,
        status: int,
        message: str,
        *,
        record: bool = True,
    ) -> None:
        if record:
            self._record_error(f"HTTP {status}: {message}")
        self._send_json(
            handler,
            status,
            {"error": {"message": message, "type": "invalid_request_error"}},
        )

    def _handle_request(
        self,
        handler: http.server.BaseHTTPRequestHandler,
        *,
        method: str,
        raw_body: bytes,
    ) -> None:
        path = urlsplit(handler.path).path.rstrip("/") or "/"
        self._record_request(method, path)

        if method == "GET" and path == "/api/tags":
            self._send_json(
                handler,
                200,
                {
                    "models": [
                        {
                            "name": self.model_name,
                            "model": self.model_name,
                            "size": 0,
                            "digest": "fake-deterministic-ollama",
                            "details": {
                                "family": "fake",
                                "parameter_size": "synthetic",
                                "quantization_level": "synthetic",
                            },
                        }
                    ]
                },
            )
            return

        if method == "POST" and path == "/api/show":
            self._send_json(
                handler,
                200,
                {
                    "modelfile": "",
                    "parameters": f"num_ctx {self.context_length}",
                    "template": "",
                    "details": {
                        "family": "fake",
                        "parameter_size": "synthetic",
                        "quantization_level": "synthetic",
                    },
                    "model_info": {
                        "general.architecture": "fake",
                        "fake.context_length": self.context_length,
                    },
                },
            )
            return

        if method == "GET" and path == "/v1/models":
            self._send_json(
                handler,
                200,
                {
                    "object": "list",
                    "data": [
                        {
                            "id": self.model_name,
                            "object": "model",
                            "owned_by": "fake-ollama",
                            "context_length": self.context_length,
                            "max_model_len": self.context_length,
                        }
                    ],
                },
            )
            return

        if method == "GET" and path in _BENIGN_NOT_FOUND_PATHS:
            self._send_error(handler, 404, f"Not an LM Studio endpoint: {path}", record=False)
            return

        if method == "POST" and path == "/v1/chat/completions":
            self._handle_chat_completions(handler, raw_body)
            return

        self._send_error(handler, 404, f"Unexpected fake Ollama request: {method} {path}")

    def _handle_chat_completions(
        self,
        handler: http.server.BaseHTTPRequestHandler,
        raw_body: bytes,
    ) -> None:
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_error(handler, 400, f"Malformed JSON in /v1/chat/completions: {exc}")
            return
        if not isinstance(payload, dict):
            self._send_error(handler, 400, "/v1/chat/completions body must be a JSON object")
            return

        if payload.get("stream") is True:
            self._send_error(
                handler,
                400,
                "FakeOllamaServer does not support streaming requests (stream=true)",
            )
            return

        messages = payload.get("messages")
        if (
            not isinstance(messages, list)
            or not messages
            or not all(isinstance(m, dict) for m in messages)
        ):
            self._send_error(
                handler,
                400,
                "/v1/chat/completions requires a non-empty list of message objects",
            )
            return

        req_model = str(payload.get("model") or self.model_name)
        tools = payload.get("tools")
        response_format = payload.get("response_format")

        # Light Triage path: structured JSON completion with response_format and no tools.
        if not tools:
            fmt_type = response_format.get("type") if isinstance(response_format, dict) else None
            if fmt_type not in {"json_schema", "json_object"}:
                self._send_error(
                    handler,
                    400,
                    "Unexpected /v1/chat/completions request with neither tools nor "
                    f"structured response_format (got response_format={response_format!r})",
                )
                return

            seq = self._next_seq()
            with self._lock:
                self._light_turns += 1
            decision_json = json.dumps(
                {
                    "should_notify": True,
                    "urgency": "high",
                    "reason": "Synthetic flight gate change requires immediate notification.",
                    "brief_hint": "Flight OZ102 gate changed to B12; boarding in 20 minutes.",
                }
            )
            self._send_json(
                handler,
                200,
                {
                    "id": f"chatcmpl-fake-light-{seq}",
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": req_model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": decision_json,
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 64,
                        "completion_tokens": 32,
                        "total_tokens": 96,
                    },
                },
            )
            return

        # Full Triage path: tool-calling conversation.
        offered = _extract_offered_tools(tools)
        if not offered:
            self._send_error(
                handler,
                400,
                "/v1/chat/completions provided malformed tools list with no valid function names",
            )
            return

        triage_token = _extract_triage_token(messages)
        if not triage_token:
            self._send_error(
                handler,
                400,
                "Full Triage request missing synthetic triage_token in prompt messages",
            )
            return

        tool_messages = [m for m in messages if m.get("role") == "tool"]
        if tool_messages:
            # Turn 2+: Verify actual recorded-tool success before returning ordinary assistant text.
            verified = any(
                _contains_recorded_triage_success(m.get("content"), triage_token)
                for m in tool_messages
            )
            if not verified:
                self._send_error(
                    handler,
                    400,
                    "Tool-result turn did not contain verified waltz_record_triage success "
                    f"(ok=true, recorded=true, triage_token={triage_token!r})",
                )
                return

            seq = self._next_seq()
            with self._lock:
                self._tool_result_verified += 1
            self._send_json(
                handler,
                200,
                {
                    "id": f"chatcmpl-fake-full-final-{seq}",
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": req_model,
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": "Triage decision recorded.",
                            },
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 96,
                        "completion_tokens": 8,
                        "total_tokens": 104,
                    },
                },
            )
            return

        # Turn 1: Choose direct vs bridge call strictly from the actual offered schemas.
        selected_item_ids = _extract_selected_item_ids(messages)
        triage_args: dict[str, Any] = {
            "triage_token": triage_token,
            "notify": True,
            "urgency": "high",
            "reason": "Synthetic flight gate change requires immediate notification.",
            "selected_item_ids": selected_item_ids,
        }

        if "waltz_record_triage" in offered:
            fn_name = "waltz_record_triage"
            fn_args = json.dumps(triage_args, separators=(",", ":"))
            with self._lock:
                self._full_direct_turns += 1
        elif "tool_call" in offered:
            tool_call_schema = offered["tool_call"]
            params = tool_call_schema.get("parameters")
            props = params.get("properties") if isinstance(params, dict) else None
            if isinstance(props, dict) and "calls" not in props:
                self._send_error(
                    handler,
                    400,
                    "Offered tool_call bridge schema does not declare expected 'calls' property: "
                    f"properties={sorted(props.keys())}",
                )
                return
            fn_name = "tool_call"
            fn_args = json.dumps(
                {
                    "calls": [
                        {
                            "name": "waltz_record_triage",
                            "arguments": triage_args,
                        }
                    ]
                },
                separators=(",", ":"),
            )
            with self._lock:
                self._full_bridge_turns += 1
        else:
            self._send_error(
                handler,
                400,
                "Full Triage request offered neither direct 'waltz_record_triage' nor bridge "
                f"'tool_call' tool (offered={sorted(offered.keys())})",
            )
            return

        seq = self._next_seq()
        self._send_json(
            handler,
            200,
            {
                "id": f"chatcmpl-fake-full-call-{seq}",
                "object": "chat.completion",
                "created": 1700000000,
                "model": req_model,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": f"call_fake_triage_{seq}",
                                    "type": "function",
                                    "function": {
                                        "name": fn_name,
                                        "arguments": fn_args,
                                    },
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
                "usage": {
                    "prompt_tokens": 128,
                    "completion_tokens": 48,
                    "total_tokens": 176,
                },
            },
        )
