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
from collections import deque
from dataclasses import dataclass
from typing import Any, Literal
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
_WAKE_POINTER_RE = re.compile(
    r"\[hermes-waltz\]\s+route=(?P<route>\S+)\s+trigger=(?P<trigger>\S+)\s+outbox_id=(?P<outbox_id>\d+)"
)
_HUMAN_BASELINE_MARKER = "[e2e-human-baseline]"
_BENIGN_NOT_FOUND_PATHS = frozenset({"/api/v1/models"})


@dataclass(frozen=True)
class _QueuedFault:
    kind: Literal["http_500", "malformed_json", "timeout"]
    delay_sec: float = 0.0
    path_filter: str = "/v1/chat/completions"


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


def _extract_wake_payload_result(
    obj: Any, expected_outbox_id: int, *, depth: int = 0
) -> dict[str, Any] | None:
    """Extract a verified ``waltz_get_wake_payload`` tool result dict from direct or bridge JSON."""
    if depth > 8:
        return None
    if isinstance(obj, str):
        stripped = obj.strip()
        if not stripped or not (stripped.startswith("{") or stripped.startswith("[")):
            return None
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            return None
        return _extract_wake_payload_result(parsed, expected_outbox_id, depth=depth + 1)
    if isinstance(obj, dict):
        if (
            obj.get("ok") is True
            and obj.get("outbox_id") == expected_outbox_id
            and isinstance(obj.get("payload"), str)
        ):
            return obj
        for val in obj.values():
            found = _extract_wake_payload_result(val, expected_outbox_id, depth=depth + 1)
            if found is not None:
                return found
        return None
    if isinstance(obj, list):
        for item in obj:
            found = _extract_wake_payload_result(item, expected_outbox_id, depth=depth + 1)
            if found is not None:
                return found
    return None


def _last_user_message(messages: list[dict[str, Any]]) -> tuple[int, str]:
    """Return ``(index, flattened_text)`` for the latest ``role == 'user'`` message."""
    for idx in range(len(messages) - 1, -1, -1):
        if messages[idx].get("role") == "user":
            return idx, _message_text(messages[idx].get("content"))
    return -1, ""


def _is_non_triage_json_schema(response_format: Any) -> bool:
    """Return True when a ``json_schema`` request clearly targets an auxiliary non-triage schema."""
    if not isinstance(response_format, dict) or response_format.get("type") != "json_schema":
        return False
    json_schema = response_format.get("json_schema")
    if not isinstance(json_schema, dict):
        return False
    schema = json_schema.get("schema")
    if not isinstance(schema, dict):
        return False
    props = schema.get("properties")
    return bool(isinstance(props, dict) and props and "should_notify" not in props)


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
        allow_streaming: bool = False,
    ) -> None:
        self.model_name = model_name
        self.context_length = max(int(context_length), 1)
        self.allow_streaming = allow_streaming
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
        self._wake_bridge_turns: int = 0
        self._wake_direct_turns: int = 0
        self._wake_final_turns: int = 0
        self._human_baseline_turns: int = 0
        self._tool_result_verified: int = 0
        self._completion_seq: int = 0
        self._errors: list[str] = []
        self._fault_queue: deque[_QueuedFault] = deque()
        self._recorded_wake_payloads: list[str] = []

    def reset(self) -> None:
        """Clear per-test counters, errors, recorded wake payloads, and queued faults."""
        with self._lock:
            self._request_counts.clear()
            self._light_turns = 0
            self._full_bridge_turns = 0
            self._full_direct_turns = 0
            self._wake_bridge_turns = 0
            self._wake_direct_turns = 0
            self._wake_final_turns = 0
            self._human_baseline_turns = 0
            self._tool_result_verified = 0
            self._errors.clear()
            self._fault_queue.clear()
            self._recorded_wake_payloads.clear()

    def queue_fault(
        self,
        kind: Literal["http_500", "malformed_json", "timeout"],
        *,
        delay_sec: float = 0.0,
        path_filter: str = "/v1/chat/completions",
    ) -> None:
        """Queue a one-shot fault for the next matching request."""
        normalized_path = path_filter.rstrip("/") or "/"
        with self._lock:
            self._fault_queue.append(
                _QueuedFault(
                    kind=kind,
                    delay_sec=max(float(delay_sec), 0.0),
                    path_filter=normalized_path,
                )
            )

    def _pop_fault(self, path: str) -> _QueuedFault | None:
        with self._lock:
            for idx, fault in enumerate(self._fault_queue):
                if fault.path_filter == path:
                    del self._fault_queue[idx]
                    return fault
        return None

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
                "wake_bridge_turns": self._wake_bridge_turns,
                "wake_direct_turns": self._wake_direct_turns,
                "wake_final_turns": self._wake_final_turns,
                "human_baseline_turns": self._human_baseline_turns,
                "tool_result_verified": self._tool_result_verified,
                "recorded_wake_payloads": list(self._recorded_wake_payloads),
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

    def _send_completion(
        self,
        handler: http.server.BaseHTTPRequestHandler,
        *,
        completion_id: str,
        req_model: str,
        message: dict[str, Any],
        finish_reason: str,
        stream: bool,
        usage: dict[str, int] | None = None,
    ) -> None:
        if not stream:
            self._send_json(
                handler,
                200,
                {
                    "id": completion_id,
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": req_model,
                    "choices": [
                        {
                            "index": 0,
                            "message": message,
                            "finish_reason": finish_reason,
                        }
                    ],
                    "usage": usage
                    or {"prompt_tokens": 64, "completion_tokens": 32, "total_tokens": 96},
                },
            )
            return

        delta: dict[str, Any] = {"role": "assistant"}
        if message.get("content") is not None:
            delta["content"] = message["content"]
        if message.get("tool_calls"):
            delta["tool_calls"] = [
                {"index": idx, **tc} for idx, tc in enumerate(message["tool_calls"])
            ]

        chunk1 = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": 1700000000,
            "model": req_model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
        }
        chunk2 = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": 1700000000,
            "model": req_model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
        }
        sse_body = (
            f"data: {json.dumps(chunk1)}\n\ndata: {json.dumps(chunk2)}\n\ndata: [DONE]\n\n"
        ).encode()
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Content-Length", str(len(sse_body)))
        handler.end_headers()
        handler.wfile.write(sse_body)

    def _apply_fault(
        self,
        handler: http.server.BaseHTTPRequestHandler,
        fault: _QueuedFault,
    ) -> None:
        if fault.kind == "http_500":
            self._send_error(
                handler,
                500,
                "Injected synthetic HTTP 500 fault",
                record=False,
            )
            return
        if fault.kind == "malformed_json":
            raw = b"{not-valid-json"
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(raw)))
            handler.end_headers()
            handler.wfile.write(raw)
            return
        if fault.kind == "timeout":
            if fault.delay_sec > 0:
                time.sleep(fault.delay_sec)
            try:
                self._send_error(
                    handler,
                    504,
                    "Injected synthetic timeout fault",
                    record=False,
                )
            except (BrokenPipeError, ConnectionResetError):
                return

    def _handle_request(
        self,
        handler: http.server.BaseHTTPRequestHandler,
        *,
        method: str,
        raw_body: bytes,
    ) -> None:
        path = urlsplit(handler.path).path.rstrip("/") or "/"
        self._record_request(method, path)

        fault = self._pop_fault(path)
        if fault is not None:
            self._apply_fault(handler, fault)
            return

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

        if method == "GET" and path == "/api/ps":
            self._send_json(
                handler,
                200,
                {
                    "models": [
                        {
                            "name": self.model_name,
                            "model": self.model_name,
                            "context_length": self.context_length,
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

        stream = payload.get("stream") is True
        if stream and not self.allow_streaming:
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
        last_user_idx, last_user_text = _last_user_message(messages)

        # Light Triage path: structured JSON completion with response_format and no tools.
        if not tools:
            if _HUMAN_BASELINE_MARKER in last_user_text:
                seq = self._next_seq()
                with self._lock:
                    self._human_baseline_turns += 1
                self._send_completion(
                    handler,
                    completion_id=f"chatcmpl-fake-human-{seq}",
                    req_model=req_model,
                    message={"role": "assistant", "content": "ack:human-baseline"},
                    finish_reason="stop",
                    stream=stream,
                )
                return

            fmt_type = response_format.get("type") if isinstance(response_format, dict) else None
            if fmt_type not in {"json_schema", "json_object"}:
                self._send_error(
                    handler,
                    400,
                    "Unexpected /v1/chat/completions request with neither tools nor "
                    f"structured response_format (got response_format={response_format!r})",
                )
                return

            if _is_non_triage_json_schema(response_format):
                seq = self._next_seq()
                self._send_completion(
                    handler,
                    completion_id=f"chatcmpl-fake-aux-{seq}",
                    req_model=req_model,
                    message={"role": "assistant", "content": json.dumps({"title": "Synthetic"})},
                    finish_reason="stop",
                    stream=stream,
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
            self._send_completion(
                handler,
                completion_id=f"chatcmpl-fake-light-{seq}",
                req_model=req_model,
                message={"role": "assistant", "content": decision_json},
                finish_reason="stop",
                stream=stream,
            )
            return

        # Tool-calling conversation paths (Wake Turn, Human Baseline, or Full Triage).
        offered = _extract_offered_tools(tools)
        if not offered:
            self._send_error(
                handler,
                400,
                "/v1/chat/completions provided malformed tools list with no valid function names",
            )
            return

        # 1. Human baseline turn (used in E2E to establish SessionAuthority with a real agent).
        if _HUMAN_BASELINE_MARKER in last_user_text:
            seq = self._next_seq()
            with self._lock:
                self._human_baseline_turns += 1
            self._send_completion(
                handler,
                completion_id=f"chatcmpl-fake-human-{seq}",
                req_model=req_model,
                message={"role": "assistant", "content": "ack:human-baseline"},
                finish_reason="stop",
                stream=stream,
            )
            return

        # 2. Bound-agent Two-Step Wake turn anchored on the latest user message.
        wake_match = _WAKE_POINTER_RE.search(last_user_text) if last_user_idx >= 0 else None
        if wake_match is not None:
            route_id = wake_match.group("route")
            trigger = wake_match.group("trigger")
            outbox_id = int(wake_match.group("outbox_id"))
            trailing_tools = [m for m in messages[last_user_idx + 1 :] if m.get("role") == "tool"]
            if trailing_tools:
                extracted: dict[str, Any] | None = None
                for msg in trailing_tools:
                    extracted = _extract_wake_payload_result(msg.get("content"), outbox_id)
                    if extracted is not None:
                        break
                if extracted is None:
                    self._send_error(
                        handler,
                        400,
                        "Wake tool-result turn did not contain verified waltz_get_wake_payload "
                        f"success (ok=true, outbox_id={outbox_id})",
                    )
                    return
                payload_text = str(extracted.get("payload") or "")
                has_auto_actions = "Pre-authorized Auto-Actions" in payload_text
                seq = self._next_seq()
                with self._lock:
                    self._wake_final_turns += 1
                    self._recorded_wake_payloads.append(payload_text)
                briefing = (
                    f"Waltz briefing: route={route_id} trigger={trigger} "
                    f"outbox_id={outbox_id} "
                    f"auto_actions={'present' if has_auto_actions else 'absent'}"
                )
                self._send_completion(
                    handler,
                    completion_id=f"chatcmpl-fake-wake-final-{seq}",
                    req_model=req_model,
                    message={"role": "assistant", "content": briefing},
                    finish_reason="stop",
                    stream=stream,
                )
                return

            wake_args = {"outbox_id": outbox_id}
            if "waltz_get_wake_payload" in offered:
                fn_name = "waltz_get_wake_payload"
                fn_args = json.dumps(wake_args, separators=(",", ":"))
                with self._lock:
                    self._wake_direct_turns += 1
            elif "tool_call" in offered:
                tool_call_schema = offered["tool_call"]
                params = tool_call_schema.get("parameters")
                props = params.get("properties") if isinstance(params, dict) else None
                if isinstance(props, dict) and "calls" not in props:
                    self._send_error(
                        handler,
                        400,
                        "Offered tool_call bridge schema does not declare expected 'calls' "
                        f"property: properties={sorted(props.keys())}",
                    )
                    return
                fn_name = "tool_call"
                fn_args = json.dumps(
                    {
                        "calls": [
                            {
                                "name": "waltz_get_wake_payload",
                                "arguments": wake_args,
                            }
                        ]
                    },
                    separators=(",", ":"),
                )
                with self._lock:
                    self._wake_bridge_turns += 1
            else:
                self._send_error(
                    handler,
                    400,
                    "Wake turn offered neither direct 'waltz_get_wake_payload' nor bridge "
                    f"'tool_call' tool (offered={sorted(offered.keys())})",
                )
                return

            seq = self._next_seq()
            self._send_completion(
                handler,
                completion_id=f"chatcmpl-fake-wake-call-{seq}",
                req_model=req_model,
                message={
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": f"call_fake_wake_{seq}",
                            "type": "function",
                            "function": {
                                "name": fn_name,
                                "arguments": fn_args,
                            },
                        }
                    ],
                },
                finish_reason="tool_calls",
                stream=stream,
            )
            return

        # 3. Full Triage path: tool-calling conversation with synthetic triage_token.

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
            self._send_completion(
                handler,
                completion_id=f"chatcmpl-fake-full-final-{seq}",
                req_model=req_model,
                message={"role": "assistant", "content": "Triage decision recorded."},
                finish_reason="stop",
                stream=stream,
                usage={"prompt_tokens": 96, "completion_tokens": 8, "total_tokens": 104},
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
        self._send_completion(
            handler,
            completion_id=f"chatcmpl-fake-full-call-{seq}",
            req_model=req_model,
            message={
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
            finish_reason="tool_calls",
            stream=stream,
            usage={"prompt_tokens": 128, "completion_tokens": 48, "total_tokens": 176},
        )
