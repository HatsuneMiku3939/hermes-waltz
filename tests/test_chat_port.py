"""Offline unit tests for waltz.hermes_adapter.chat_port (no Hermes imports required)."""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from waltz.hermes_adapter.chat_port import ChatResult, HermesChatPort


def _start_loop() -> tuple[asyncio.AbstractEventLoop, threading.Thread]:
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def run() -> None:
        asyncio.set_event_loop(loop)
        loop.call_soon(ready.set)
        loop.run_forever()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    ready.wait(2.0)
    return loop, thread


def _stop_loop(loop: asyncio.AbstractEventLoop, thread: threading.Thread) -> None:
    async def cancel_all() -> None:
        tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        loop.stop()

    if loop.is_running():
        asyncio.run_coroutine_threadsafe(cancel_all(), loop)
    thread.join(timeout=2.0)
    loop.close()


HANG = object()


class FakeAuthority:
    def __init__(
        self,
        profile_id: str,
        *,
        instance_id: str = "inst-1",
        sessions: dict | None = None,
    ) -> None:
        self.profile_id = profile_id
        self.instance_id = instance_id
        self.sessions = sessions if sessions is not None else {}


class FakeRunner:
    def __init__(self, authority: object | None, loop: asyncio.AbstractEventLoop) -> None:
        self.session_authority = authority
        self._gateway_loop = loop


class FakeConnection:
    def __init__(self, authority, transport, identity, responses, *, close_error=None) -> None:
        self.authority = authority
        self.transport = transport
        self.identity = identity
        self.requests: list[dict] = []
        self.closed = False
        self.close_calls = 0
        self.dispatch_done = threading.Event()
        self._responses = list(responses)
        self._close_error = close_error

    async def dispatch(self, frame: dict):
        self.requests.append(frame)
        if not self._responses:
            raise AssertionError(f"unexpected request: {frame}")
        response = self._responses.pop(0)
        if response is HANG:
            try:
                await asyncio.sleep(1)
            finally:
                self.dispatch_done.set()
            return ok({})
        if callable(response):
            response = response(frame)
        if isinstance(response, BaseException):
            raise response
        return response

    async def close(self) -> None:
        self.close_calls += 1
        self.closed = True
        if self._close_error is not None:
            raise self._close_error


def ok(result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": "r", "result": result}


def err(reason: str | None = None, *, code: int = 4001, message: str = "refused", **data) -> dict:
    payload: dict = {"code": code, "message": message}
    if reason is not None:
        payload["data"] = {"reason": reason, **data}
    elif data:
        payload["data"] = data
    return {"jsonrpc": "2.0", "id": "r", "error": payload}


def make_state_db(home: Path, rows: list[tuple]) -> None:
    conn = sqlite3.connect(home / "state.db")
    try:
        conn.execute(
            "CREATE TABLE sessions (id TEXT, title TEXT, pinned INTEGER, archived INTEGER, "
            "hidden INTEGER, session_key TEXT)"
        )
        conn.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()


class ChatPortTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        self.loop, self.thread = _start_loop()
        self.addCleanup(self._cleanup_loop)
        self.authority = FakeAuthority(str(self.home))
        self.runner = FakeRunner(self.authority, self.loop)
        self.connections: list[FakeConnection] = []

    def _cleanup_loop(self) -> None:
        _stop_loop(self.loop, self.thread)

    def _port(
        self,
        responses: list,
        *,
        runner: object | None = None,
        close_error: Exception | None = None,
        **kwargs,
    ) -> HermesChatPort:
        def factory(authority, transport, identity):
            conn = FakeConnection(
                authority, transport, identity, responses, close_error=close_error
            )
            self.connections.append(conn)
            return conn

        runner_value = self.runner if runner is None else runner
        return HermesChatPort(
            runner_getter=lambda: runner_value,
            connection_factory=factory,
            **kwargs,
        )

    def test_ensure_new_chat_creates_and_pins(self) -> None:
        port = self._port(
            [
                ok(
                    {
                        "session_id": "s-new",
                        "stored_session_id": "tip-1",
                        "revision": 7,
                        "execution_generation": 2,
                        "info": {"profile_name": "default"},
                    }
                ),
                ok({"session_id": "s-new", "operation": "sidebar", "revision": 8}),
            ],
            owner_home=str(self.home),
        )

        result = port.ensure_pinned_chat("Waltz")

        self.assertIsInstance(result, ChatResult)
        self.assertTrue(result.ok)
        self.assertEqual(result.session_id, "s-new")
        self.assertEqual(result.title, "Waltz")
        self.assertEqual(result.session_key, "agent:main:local:dm:s-new")
        self.assertTrue(result.pinned)
        self.assertFalse(result.existed)

        self.assertEqual(len(self.connections), 1)
        conn = self.connections[0]
        self.assertEqual(
            conn.identity,
            {
                "user_id": "hermes-waltz",
                "provider": "server-internal",
                "profile_scope": "host",
                "instance_id": "inst-1",
                "profile_id": str(self.home),
            },
        )
        self.assertTrue(conn.transport.write({"event": "x"}))
        self.assertEqual([r["method"] for r in conn.requests], ["session.create", "session.mutate"])

        create = conn.requests[0]
        self.assertEqual(create["jsonrpc"], "2.0")
        self.assertTrue(create["id"].startswith("waltz-"))
        self.assertEqual(create["params"]["title"], "Waltz")
        self.assertEqual(create["params"]["source"], "gui")
        self.assertIs(create["params"]["follow_profile_config"], True)
        self.assertEqual(len(create["params"]["request_id"]), 32)

        mutate = conn.requests[1]
        self.assertEqual(mutate["params"]["session_id"], "s-new")
        self.assertEqual(mutate["params"]["expected_revision"], 7)
        self.assertEqual(mutate["params"]["operation"], "sidebar")
        self.assertEqual(mutate["params"]["payload"], {"pinned": True, "hidden": False})
        self.assertTrue(mutate["params"]["request_id"].startswith("waltz-"))
        self.assertTrue(conn.closed)
        self.assertEqual(conn.close_calls, 1)

    def test_ensure_adopts_existing_pinned_chat_without_mutation(self) -> None:
        make_state_db(
            self.home,
            [("s2", "Waltz", 1, 0, 0, "agent:work:local:dm:s2")],
        )
        port = self._port([ok({"session_id": "s2", "revision": 3})])

        result = port.ensure_pinned_chat("Waltz")

        self.assertTrue(result.ok)
        self.assertEqual(result.session_id, "s2")
        self.assertTrue(result.pinned)
        self.assertTrue(result.existed)
        self.assertEqual(result.session_key, "agent:work:local:dm:s2")
        conn = self.connections[0]
        self.assertEqual([r["method"] for r in conn.requests], ["session.resume"])
        self.assertEqual(conn.requests[0]["params"], {"session_id": "s2", "omit_messages": True})
        self.assertTrue(conn.closed)

    def test_ensure_adopts_existing_unpinned_chat_then_pins(self) -> None:
        make_state_db(self.home, [("s3", "Waltz", 0, 0, 0, "key-s3")])
        port = self._port(
            [
                ok({"session_id": "s3", "revision": 5}),
                ok({"session_id": "s3", "operation": "sidebar", "revision": 6}),
            ]
        )

        result = port.ensure_pinned_chat("Waltz")

        self.assertTrue(result.ok)
        self.assertEqual(result.session_id, "s3")
        self.assertTrue(result.pinned)
        self.assertTrue(result.existed)
        self.assertEqual(result.session_key, "key-s3")
        conn = self.connections[0]
        self.assertEqual([r["method"] for r in conn.requests], ["session.resume", "session.mutate"])
        self.assertEqual(conn.requests[1]["params"]["expected_revision"], 5)
        self.assertTrue(conn.closed)

    def test_ensure_rejects_archived_and_hidden_exact_titles_before_connecting(self) -> None:
        for row, expected in (
            (("s-arch", "Waltz", 1, 1, 0, "k"), "CHAT_TITLE_ARCHIVED"),
            (("s-hid", "Waltz", 0, 0, 1, "k"), "CHAT_TITLE_HIDDEN"),
        ):
            with self.subTest(expected=expected):
                db = self.home / "state.db"
                db.unlink(missing_ok=True)
                make_state_db(self.home, [row])
                self.connections.clear()
                port = self._port([])

                result = port.ensure_pinned_chat("Waltz")

                self.assertFalse(result.ok)
                self.assertEqual(result.error, expected)
                self.assertEqual(self.connections, [])

    def test_ensure_new_chat_without_pin_skips_mutation(self) -> None:
        port = self._port([ok({"session_id": "s4", "revision": 1})])

        result = port.ensure_pinned_chat("Waltz", pin=False)

        self.assertTrue(result.ok)
        self.assertFalse(result.pinned)
        self.assertFalse(result.existed)
        conn = self.connections[0]
        self.assertEqual([r["method"] for r in conn.requests], ["session.create"])
        self.assertTrue(conn.closed)

    def test_ensure_rejects_title_over_100_chars_without_connecting(self) -> None:
        port = self._port([])

        result = port.ensure_pinned_chat("x" * 101)

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_ENSURE_FAILED")
        self.assertEqual(result.message, "title must be at most 100 characters")
        self.assertEqual(self.connections, [])

    def test_ensure_revision_conflict_retries_once_with_fresh_revision(self) -> None:
        seen_mutate_revisions: list[int] = []

        def conflict(frame):
            seen_mutate_revisions.append(frame["params"]["expected_revision"])
            return err("revision_conflict", revision=4)

        def success(frame):
            seen_mutate_revisions.append(frame["params"]["expected_revision"])
            return ok({"session_id": "s5", "operation": "sidebar", "revision": 5})

        port = self._port(
            [
                ok({"session_id": "s5", "revision": 7}),
                conflict,
                success,
            ]
        )

        result = port.ensure_pinned_chat("Waltz")

        self.assertTrue(result.ok)
        self.assertTrue(result.pinned)
        self.assertEqual(seen_mutate_revisions, [7, 4])
        methods = [r["method"] for r in self.connections[0].requests]
        self.assertEqual(methods, ["session.create", "session.mutate", "session.mutate"])
        self.assertTrue(self.connections[0].closed)

    def test_ensure_revision_conflict_without_fresh_revision_fails(self) -> None:
        port = self._port(
            [
                ok({"session_id": "s6", "revision": 7}),
                err("stale_generation", message="stale"),
            ]
        )

        result = port.ensure_pinned_chat("Waltz")

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_ENSURE_FAILED")
        methods = [r["method"] for r in self.connections[0].requests]
        self.assertEqual(methods, ["session.create", "session.mutate"])
        self.assertTrue(self.connections[0].closed)

    def test_ensure_second_revision_conflict_fails_after_one_retry(self) -> None:
        port = self._port(
            [
                ok({"session_id": "s7", "revision": 7}),
                err("revision_conflict", revision=4),
                err("revision_conflict", revision=5),
            ]
        )

        result = port.ensure_pinned_chat("Waltz")

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_ENSURE_FAILED")
        methods = [r["method"] for r in self.connections[0].requests]
        self.assertEqual(methods, ["session.create", "session.mutate", "session.mutate"])
        self.assertTrue(self.connections[0].closed)

    def test_ensure_adopt_resume_not_found_falls_back_to_create(self) -> None:
        make_state_db(self.home, [("gone", "Waltz", 1, 0, 0, "k")])
        port = self._port(
            [
                err("not_found"),
                ok({"session_id": "s8", "revision": 2}),
                ok({"session_id": "s8", "operation": "sidebar", "revision": 3}),
            ]
        )

        result = port.ensure_pinned_chat("Waltz")

        self.assertTrue(result.ok)
        self.assertEqual(result.session_id, "s8")
        self.assertFalse(result.existed)
        self.assertTrue(result.pinned)
        methods = [r["method"] for r in self.connections[0].requests]
        self.assertEqual(methods, ["session.resume", "session.create", "session.mutate"])
        self.assertTrue(self.connections[0].closed)

    def test_ensure_session_key_uses_live_route_then_profile_name(self) -> None:
        self.authority.sessions = {"s9": SimpleNamespace(route="agent:live:local:dm:s9")}
        port = self._port(
            [
                ok({"session_id": "s9", "revision": 1}),
                ok({"session_id": "s9", "operation": "sidebar", "revision": 2}),
            ]
        )

        result = port.ensure_pinned_chat("Waltz")

        self.assertTrue(result.ok)
        self.assertEqual(result.session_key, "agent:live:local:dm:s9")

        # Without live route or DB row, a non-default profile name becomes the namespace.
        self.authority.sessions = {}
        port = self._port(
            [
                ok({"session_id": "s10", "revision": 1, "info": {"profile_name": "work"}}),
                ok({"session_id": "s10", "operation": "sidebar", "revision": 2}),
            ]
        )

        result = port.ensure_pinned_chat("Waltz")

        self.assertTrue(result.ok)
        self.assertEqual(result.session_key, "agent:work:local:dm:s10")

        # Hermes reserves "main" as "main~" in the default namespace.
        self.authority.sessions = {}
        port = self._port(
            [ok({"session_id": "s17", "revision": 1, "info": {"profile_name": "main"}})]
        )

        result = port.ensure_pinned_chat("Waltz", pin=False)

        self.assertTrue(result.ok)
        self.assertEqual(result.session_key, "agent:main~:local:dm:s17")

    def test_submit_hidden_resumes_then_submits_on_same_connection(self) -> None:
        port = self._port(
            [
                ok({"session_id": "snap-id", "revision": 1}),
                ok({"admission_id": "a1", "status": "queued"}),
            ]
        )

        result = port.submit("requested-id", "hello there")

        self.assertTrue(result.ok)
        self.assertEqual(result.session_id, "snap-id")
        self.assertEqual(result.status, "queued")
        conn = self.connections[0]
        self.assertEqual([r["method"] for r in conn.requests], ["session.resume", "prompt.submit"])
        self.assertEqual(
            conn.requests[0]["params"], {"session_id": "requested-id", "omit_messages": True}
        )
        submit = conn.requests[1]["params"]
        self.assertEqual(submit["session_id"], "snap-id")
        self.assertEqual(submit["text"], "hello there")
        self.assertTrue(submit["submission_id"].startswith("waltz-"))
        self.assertIs(submit["queued"], True)
        self.assertEqual(submit["display_kind"], "hidden")
        self.assertTrue(conn.closed)

    def test_submit_visible_omits_display_kind_and_started_ok(self) -> None:
        port = self._port(
            [
                ok({"session_id": "s11", "revision": 1}),
                ok({"admission_id": "a2", "status": "started"}),
            ]
        )

        result = port.submit("s11", "hello", hidden=False)

        self.assertTrue(result.ok)
        self.assertEqual(result.status, "started")
        submit = self.connections[0].requests[1]["params"]
        self.assertNotIn("display_kind", submit)
        self.assertTrue(self.connections[0].closed)

    def test_submit_terminal_status_fails(self) -> None:
        port = self._port(
            [
                ok({"session_id": "s12", "revision": 1}),
                ok({"admission_id": "a3", "status": "terminal"}),
            ]
        )

        result = port.submit("s12", "hello")

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_SUBMIT_FAILED")
        self.assertIn("settled the turn without running it", result.message)
        self.assertTrue(self.connections[0].closed)

    def test_submit_unconfirmed_admission_status_fails(self) -> None:
        for payload in ({"status": "unknown"}, {}, {"status": ""}):
            with self.subTest(payload=payload):
                self.connections.clear()
                port = self._port(
                    [
                        ok({"session_id": "s12", "revision": 1}),
                        ok(payload),
                    ]
                )

                result = port.submit("s12", "hello")

                self.assertFalse(result.ok)
                self.assertEqual(result.error, "CHAT_SUBMIT_FAILED")
                self.assertIn("unconfirmed admission status", result.message)
                self.assertTrue(self.connections[0].closed)

    def test_submit_not_found_and_validation(self) -> None:
        port = self._port([err("not_found")])
        result = port.submit("missing", "hello")
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_NOT_FOUND")
        self.assertTrue(self.connections[0].closed)

        self.connections.clear()
        port = self._port([])
        self.assertEqual(port.submit("", "hello").error, "CHAT_NOT_FOUND")
        self.assertEqual(port.submit("s", "  ").error, "CHAT_SUBMIT_FAILED")
        self.assertEqual(port.submit("s", None).error, "CHAT_SUBMIT_FAILED")
        self.assertEqual(self.connections, [])

    def test_submit_refusal_not_found_maps(self) -> None:
        port = self._port(
            [
                ok({"session_id": "s13", "revision": 1}),
                err("not_found"),
            ]
        )

        result = port.submit("s13", "hello")

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_NOT_FOUND")
        self.assertTrue(self.connections[0].closed)

    def test_timeout_returns_chat_timeout_quickly(self) -> None:
        port = self._port(
            [ok({"session_id": "s-timeout", "revision": 1}), HANG],
            timeout_sec=0.05,
        )
        started = time.monotonic()
        result = port.submit("s-timeout", "hello")
        elapsed = time.monotonic() - started

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_TIMEOUT")
        self.assertEqual(result.message, "gateway did not answer in time")
        self.assertLess(elapsed, 1.0)
        conn = self.connections[0]
        self.assertEqual([r["method"] for r in conn.requests], ["session.resume", "prompt.submit"])
        self.assertTrue(conn.dispatch_done.wait(1.0))

        port = self._port([HANG], timeout_sec=0.05)
        started = time.monotonic()
        result = port.ensure_pinned_chat("Waltz")
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(result.error, "CHAT_TIMEOUT")
        self.assertTrue(self.connections[-1].dispatch_done.wait(1.0))

    def test_connection_closed_in_finally_on_dispatch_exception(self) -> None:
        port = self._port([RuntimeError("boom")])

        result = port.ensure_pinned_chat("Waltz")

        self.assertIsInstance(result, ChatResult)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_UNAVAILABLE")
        self.assertEqual(len(self.connections), 1)
        self.assertTrue(self.connections[0].closed)
        self.assertEqual(self.connections[0].close_calls, 1)

    def test_close_exception_is_suppressed(self) -> None:
        port = self._port([RuntimeError("boom")], close_error=RuntimeError("close failed"))

        result = port.ensure_pinned_chat("Waltz")

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_UNAVAILABLE")
        self.assertTrue(self.connections[0].closed)

    def test_missing_runner_or_authority_returns_unavailable(self) -> None:
        port = HermesChatPort(
            runner_getter=lambda: None,
            connection_factory=lambda authority, transport, identity: self.fail("no connection"),
        )
        self.assertEqual(port.ensure_pinned_chat("Waltz").error, "CHAT_UNAVAILABLE")
        self.assertEqual(port.submit("s", "hello").error, "CHAT_UNAVAILABLE")
        self.assertEqual(port.pin_session("s").error, "CHAT_UNAVAILABLE")

        runner_without_authority = FakeRunner(None, self.loop)
        port = self._port([], runner=runner_without_authority)
        self.assertEqual(port.ensure_pinned_chat("Waltz").error, "CHAT_UNAVAILABLE")
        self.assertEqual(self.connections, [])

    def test_called_on_gateway_loop_returns_unavailable(self) -> None:
        port = self._port([ok({"session_id": "s", "revision": 1})])

        async def call() -> ChatResult:
            return port.ensure_pinned_chat("Waltz")

        result = asyncio.run_coroutine_threadsafe(call(), self.loop).result(2.0)

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_UNAVAILABLE")
        self.assertEqual(self.connections, [])

    def test_old_hermes_maps_to_hermes_too_old(self) -> None:
        port = self._port([err("unknown_method")])
        self.assertEqual(port.ensure_pinned_chat("Waltz").error, "HERMES_TOO_OLD")
        self.assertTrue(self.connections[-1].closed)

        port = self._port([err(code=-32601, message="unknown method: session.create")])
        self.assertEqual(port.ensure_pinned_chat("Waltz").error, "HERMES_TOO_OLD")
        self.assertTrue(self.connections[-1].closed)

        port = self._port([err("invalid_params")])
        self.assertEqual(port.submit("s", "hello").error, "HERMES_TOO_OLD")
        self.assertTrue(self.connections[-1].closed)

    def test_pin_session_success_and_not_found(self) -> None:
        port = self._port(
            [
                ok({"session_id": "s14", "revision": 2, "info": {"title": "Waltz"}}),
                ok({"session_id": "s14", "operation": "sidebar", "revision": 3}),
            ]
        )

        result = port.pin_session("s14")

        self.assertTrue(result.ok)
        self.assertEqual(result.session_id, "s14")
        self.assertTrue(result.pinned)
        self.assertTrue(result.existed)
        self.assertEqual(result.title, "Waltz")
        conn = self.connections[0]
        self.assertEqual([r["method"] for r in conn.requests], ["session.resume", "session.mutate"])
        self.assertEqual(conn.requests[1]["params"]["expected_revision"], 2)
        self.assertTrue(conn.closed)

        self.connections.clear()
        port = self._port([err("not_found")])
        result = port.pin_session("missing")
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_NOT_FOUND")
        self.assertEqual([r["method"] for r in self.connections[0].requests], ["session.resume"])
        self.assertTrue(self.connections[0].closed)

        self.connections.clear()
        self.assertEqual(port.pin_session("").error, "CHAT_NOT_FOUND")
        self.assertEqual(self.connections, [])

    def test_default_runner_getter_reads_active_runner_lazily(self) -> None:
        module = types.ModuleType("gateway.run_api")
        module._ACTIVE_RUNNER = self.runner
        created = self.connections

        def factory(authority, transport, identity):
            conn = FakeConnection(
                authority,
                transport,
                identity,
                [
                    ok({"session_id": "s15", "revision": 1}),
                    ok({"session_id": "s15", "operation": "sidebar", "revision": 2}),
                ],
            )
            created.append(conn)
            return conn

        with mock.patch.dict(
            sys.modules,
            {"gateway": types.ModuleType("gateway"), "gateway.run_api": module},
        ):
            port = HermesChatPort(connection_factory=factory)
            result = port.ensure_pinned_chat("Waltz")

        self.assertTrue(result.ok)
        self.assertEqual(result.session_id, "s15")
        self.assertTrue(created[0].closed)

    def test_owner_home_uses_authority_for_home_when_loaded(self) -> None:
        other = FakeAuthority(str(self.home), instance_id="inst-2")
        module = types.ModuleType("gateway.session_authorities")
        calls = []

        def authority_for_home(runner, home):
            calls.append((runner, home))
            return other

        module.authority_for_home = authority_for_home

        def factory(authority, transport, identity):
            self.assertEqual(authority, other)
            conn = FakeConnection(
                authority, transport, identity, [ok({"session_id": "s16", "revision": 2})]
            )
            self.connections.append(conn)
            return conn

        port = HermesChatPort(
            owner_home=str(self.home),
            runner_getter=lambda: self.runner,
            connection_factory=factory,
        )
        with mock.patch.dict(
            sys.modules,
            {"gateway": types.ModuleType("gateway"), "gateway.session_authorities": module},
        ):
            result = port.ensure_pinned_chat("Waltz", pin=False)

        self.assertTrue(result.ok)
        self.assertEqual(result.session_id, "s16")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], self.home)
        self.assertEqual(self.connections[-1].identity["profile_id"], str(self.home))

    def test_owner_home_rejects_mismatched_authority_profile(self) -> None:
        other_home = self.home / "other"
        runner = FakeRunner(FakeAuthority(str(other_home)), self.loop)
        port = self._port([], runner=runner, owner_home=str(self.home))

        result = port.ensure_pinned_chat("Waltz")

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_UNAVAILABLE")
        self.assertEqual(self.connections, [])

        # An authority without a profile_id is still allowed as before.
        authority = SimpleNamespace(profile_id=None, instance_id="inst-x", sessions={})
        runner = FakeRunner(authority, self.loop)
        port = self._port(
            [ok({"session_id": "s18", "revision": 1})],
            runner=runner,
            owner_home=str(self.home),
        )

        result = port.ensure_pinned_chat("Waltz", pin=False)

        self.assertTrue(result.ok)
        self.assertEqual(result.session_id, "s18")

    def test_connection_factory_error_returns_unavailable(self) -> None:
        def broken_factory(authority, transport, identity):
            raise RuntimeError("no connection")

        port = HermesChatPort(
            runner_getter=lambda: self.runner,
            connection_factory=broken_factory,
        )

        result = port.ensure_pinned_chat("Waltz")

        self.assertFalse(result.ok)
        self.assertEqual(result.error, "CHAT_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
