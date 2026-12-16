"""Waltz-side Hermes gateway chat port: create/adopt/pin the "Waltz" chat and submit hidden turns.

Hermes coupling is lazy (inside the default runner getter and connection factory) so this module
imports cleanly outside Hermes.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import sqlite3
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChatResult:
    """Structured outcome of a chat port operation; failures never raise."""

    ok: bool = False
    error: str = ""
    message: str = ""
    session_id: str = ""
    title: str = ""
    session_key: str = ""
    pinned: bool = False
    existed: bool = False
    status: str = ""


def _fail(error: str, message: str) -> ChatResult:
    return ChatResult(ok=False, error=error, message=message)


class _QuietTransport:
    """Minimal transport: receives no pushed events and can always be written to."""

    closed = False

    def write(self, frame: Any) -> bool:
        return True

    def close(self) -> None:
        self.closed = True


def _default_runner_getter() -> Any:
    module = sys.modules.get("gateway.run_api")
    return getattr(module, "_ACTIVE_RUNNER", None)


def _default_connection_factory(authority: Any, transport: Any, identity: dict[str, Any]) -> Any:
    from gateway.session_controls import AuthorityConnection

    return AuthorityConnection(authority, transport, identity)


def _frame(method: str, params: dict[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": f"waltz-{uuid.uuid4().hex[:12]}",
        "method": method,
        "params": params,
    }


def _split(response: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Return ``(result, error)`` from a JSON-RPC response frame."""
    if not isinstance(response, dict):
        return None, None
    error = response.get("error")
    if error is not None:
        return None, error if isinstance(error, dict) else None
    result = response.get("result")
    return (result if isinstance(result, dict) else {}), None


def _refusal_reason(error: dict[str, Any]) -> str:
    data = error.get("data")
    if isinstance(data, dict) and data.get("reason"):
        return str(data["reason"])
    return str(error.get("message") or "")


def _is_too_old(error: dict[str, Any]) -> bool:
    if error.get("code") == -32601:
        return True
    reason = _refusal_reason(error)
    return reason in {"unknown_method", "invalid_params"} or reason.startswith("unknown method")


def _map_refusal(error: dict[str, Any], *, generic: str) -> ChatResult:
    reason = _refusal_reason(error)
    if _is_too_old(error):
        return _fail("HERMES_TOO_OLD", reason or "gateway does not support this session verb")
    if reason == "not_found":
        return _fail("CHAT_NOT_FOUND", reason)
    return _fail(generic, reason or "request refused")


def _open_state_ro(profile_home: Any) -> sqlite3.Connection | None:
    if not profile_home:
        return None
    try:
        db_path = (Path(str(profile_home)) / "state.db").resolve()
        return sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=2.0)
    except Exception:
        return None


def _precheck_exact_title(profile_home: Any, title: str) -> dict[str, Any] | None:
    """Read-only lookup of a chat by exact title; unreadable DB/table is treated as absent."""
    conn = _open_state_ro(profile_home)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT id, title, pinned, archived, hidden, session_key "
            "FROM sessions WHERE title = ? LIMIT 1",
            (title,),
        ).fetchone()
    except Exception:
        return None
    finally:
        conn.close()
    if not row or not row[0]:
        return None
    return {
        "id": str(row[0]),
        "title": str(row[1] or ""),
        "pinned": bool(row[2]),
        "archived": bool(row[3]),
        "hidden": bool(row[4]),
        "session_key": str(row[5] or ""),
    }


def _read_session_key(profile_home: Any, session_id: str) -> str:
    conn = _open_state_ro(profile_home)
    if conn is None:
        return ""
    try:
        row = conn.execute(
            "SELECT session_key FROM sessions WHERE id = ? LIMIT 1", (session_id,)
        ).fetchone()
        return str(row[0]) if row and row[0] else ""
    except Exception:
        return ""
    finally:
        conn.close()


def _live_session_key(authority: Any, session_id: str) -> str:
    try:
        sessions = getattr(authority, "sessions", None)
        getter = getattr(sessions, "get", None)
        if not callable(getter):
            return ""
        live = getter(session_id)
        route = getattr(live, "route", None) if live is not None else None
        return str(route) if route else ""
    except Exception:
        logger.warning("Waltz: couldn't read live session route", exc_info=True)
        return ""


def _resolve_session_key(authority: Any, session_id: str, snapshot: dict[str, Any]) -> str:
    live_key = _live_session_key(authority, session_id)
    if live_key:
        return live_key
    db_key = _read_session_key(getattr(authority, "profile_id", None), session_id)
    if db_key:
        return db_key
    info = snapshot.get("info") if isinstance(snapshot.get("info"), dict) else {}
    raw_name = info.get("profile_name")
    ns = "main"
    if isinstance(raw_name, str):
        name = raw_name.strip()
        if name == "main":
            ns = "main~"
        elif name and name != "default":
            ns = name
    return f"agent:{ns}:local:dm:{session_id}"


async def _mutate_pin(
    connection: Any,
    session_id: str,
    snapshot: dict[str, Any],
    *,
    generic: str,
) -> tuple[ChatResult | None, dict[str, Any]]:
    """Pin and unhide via sidebar mutation, retrying once on a fresh revision conflict."""
    revision = snapshot.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int):
        return _fail(generic, "session snapshot has no revision"), {}
    for attempt in range(2):
        params = {
            "session_id": session_id,
            "request_id": f"waltz-{uuid.uuid4().hex[:12]}",
            "expected_revision": revision,
            "operation": "sidebar",
            "payload": {"pinned": True, "hidden": False},
        }
        response = await connection.dispatch(_frame("session.mutate", params))
        result, error = _split(response)
        if error is not None:
            reason = _refusal_reason(error)
            if reason in {"revision_conflict", "stale_generation"} and attempt == 0:
                data = error.get("data")
                fresh = data.get("revision") if isinstance(data, dict) else None
                if isinstance(fresh, int) and not isinstance(fresh, bool):
                    revision = fresh
                    continue
                return _fail(generic, reason or "revision conflict"), {}
            return _map_refusal(error, generic=generic), {}
        if result is None:
            return _fail("CHAT_UNAVAILABLE", "gateway returned no answer"), {}
        return None, result
    return _fail(generic, "revision conflict"), {}


class HermesChatPort:
    """Create/adopt/pin a Hermes chat and queue hidden turns on it via the gateway authority."""

    def __init__(
        self,
        *,
        owner_home: Path | str | None = None,
        runner_getter: Callable[[], Any] | None = None,
        connection_factory: Callable[[Any, Any, dict[str, Any]], Any] | None = None,
        timeout_sec: float = 60.0,
    ) -> None:
        self._owner_home = Path(owner_home) if owner_home is not None else None
        self._runner_getter = runner_getter or _default_runner_getter
        self._connection_factory = connection_factory or _default_connection_factory
        self._timeout_sec = timeout_sec

    def _resolve_target(self) -> tuple[Any, Any, Any] | ChatResult:
        try:
            runner = self._runner_getter()
        except Exception:
            logger.warning("Waltz: couldn't read the active gateway runner", exc_info=True)
            runner = None
        if runner is None:
            return _fail("CHAT_UNAVAILABLE", "no active Hermes gateway runner")
        authority = self._resolve_authority(runner)
        if authority is None:
            return _fail("CHAT_UNAVAILABLE", "no Hermes session authority available")
        loop = getattr(runner, "_gateway_loop", None)
        is_closed = getattr(loop, "is_closed", None)
        if loop is None or (callable(is_closed) and is_closed()):
            return _fail("CHAT_UNAVAILABLE", "gateway event loop isn't running")
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            return _fail("CHAT_UNAVAILABLE", "cannot block on the gateway event loop")
        return runner, authority, loop

    def _resolve_authority(self, runner: Any) -> Any:
        if self._owner_home is not None:
            module = sys.modules.get("gateway.session_authorities")
            finder = getattr(module, "authority_for_home", None)
            if callable(finder):
                try:
                    return finder(runner, self._owner_home)
                except Exception:
                    logger.warning("Waltz: couldn't resolve session authority", exc_info=True)
                    return None
            authority = getattr(runner, "session_authority", None)
            if authority is None:
                return None
            profile_id = getattr(authority, "profile_id", None)
            if not profile_id:
                return authority
            try:
                if Path(str(profile_id)).resolve() == self._owner_home.resolve():
                    return authority
            except (OSError, RuntimeError, TypeError, ValueError):
                pass
            return None
        return getattr(runner, "session_authority", None)

    async def _with_connection(self, authority: Any, operation: Callable[[Any], Any]) -> Any:
        transport = _QuietTransport()
        connection = None
        try:
            identity = {
                "user_id": "hermes-waltz",
                "provider": "server-internal",
                "profile_scope": "host",
                "instance_id": authority.instance_id,
                "profile_id": authority.profile_id,
            }
            connection = self._connection_factory(authority, transport, identity)
            if connection is None:
                raise RuntimeError("connection factory returned no connection")
            return await operation(connection)
        finally:
            if connection is not None:
                try:
                    await connection.close()
                except Exception:
                    logger.warning("Waltz: chat connection close failed", exc_info=True)

    def _run(self, loop: Any, coro: Any) -> ChatResult:
        try:
            future = asyncio.run_coroutine_threadsafe(coro, loop)
        except Exception as exc:
            coro.close()
            logger.warning("Waltz: couldn't schedule chat request on the gateway loop: %s", exc)
            return _fail("CHAT_UNAVAILABLE", f"couldn't reach the gateway: {exc}")
        try:
            return future.result(self._timeout_sec)
        except concurrent.futures.TimeoutError:
            future.cancel()
            return _fail("CHAT_TIMEOUT", "gateway did not answer in time")
        except Exception as exc:
            logger.warning("Waltz: chat request failed on the gateway loop: %s", exc)
            return _fail("CHAT_UNAVAILABLE", f"gateway call failed: {exc}")

    def ensure_pinned_chat(self, title: str, *, pin: bool = True) -> ChatResult:
        """Resolve-or-create a chat titled *title* and pin it (sidebar pinned, not hidden)."""
        if not isinstance(title, str) or not title.strip():
            return _fail("CHAT_ENSURE_FAILED", "title is required")
        clean_title = title.strip()
        if len(clean_title) > 100:
            return _fail("CHAT_ENSURE_FAILED", "title must be at most 100 characters")
        target = self._resolve_target()
        if isinstance(target, ChatResult):
            return target
        _, authority, loop = target
        row = _precheck_exact_title(getattr(authority, "profile_id", None), clean_title)
        if row is not None:
            if row["archived"]:
                return _fail("CHAT_TITLE_ARCHIVED", f"a chat titled {clean_title!r} is archived")
            if row["hidden"]:
                return _fail("CHAT_TITLE_HIDDEN", f"a chat titled {clean_title!r} is hidden")

        async def op(connection: Any) -> ChatResult:
            return await self._ensure_on_connection(
                connection, authority, clean_title, row, pin=pin
            )

        return self._run(loop, self._with_connection(authority, op))

    async def _ensure_on_connection(
        self,
        connection: Any,
        authority: Any,
        title: str,
        row: dict[str, Any] | None,
        *,
        pin: bool,
    ) -> ChatResult:
        existed = False
        snapshot: dict[str, Any] = {}
        session_id = ""
        current_pinned = False

        if row is not None:
            response = await connection.dispatch(
                _frame("session.resume", {"session_id": row["id"], "omit_messages": True})
            )
            result, error = _split(response)
            if error is not None:
                if _refusal_reason(error) != "not_found":
                    return _map_refusal(error, generic="CHAT_ENSURE_FAILED")
            elif result is None:
                return _fail("CHAT_UNAVAILABLE", "gateway returned no answer")
            else:
                snapshot = result
                session_id = str(snapshot.get("session_id") or row["id"])
                existed = True
                if str(snapshot.get("session_id") or "") == str(row["id"]):
                    current_pinned = bool(row.get("pinned"))

        if not existed:
            params = {
                "request_id": uuid.uuid4().hex,
                "title": title,
                "source": "gui",
                "follow_profile_config": True,
            }
            response = await connection.dispatch(_frame("session.create", params))
            result, error = _split(response)
            if error is not None:
                return _map_refusal(error, generic="CHAT_ENSURE_FAILED")
            if result is None:
                return _fail("CHAT_UNAVAILABLE", "gateway returned no answer")
            snapshot = result
            session_id = str(snapshot.get("session_id") or snapshot.get("stored_session_id") or "")
            if not session_id:
                return _fail("CHAT_ENSURE_FAILED", "session.create returned no session id")
            current_pinned = False

        pinned_now = current_pinned
        if pin and not current_pinned:
            failure, _ = await _mutate_pin(
                connection, session_id, snapshot, generic="CHAT_ENSURE_FAILED"
            )
            if failure is not None:
                return failure
            pinned_now = True

        return ChatResult(
            ok=True,
            session_id=session_id,
            title=title,
            session_key=_resolve_session_key(authority, session_id, snapshot),
            pinned=pinned_now,
            existed=existed,
        )

    def pin_session(self, session_id: str) -> ChatResult:
        """Pin and unhide an already-bound local chat by id."""
        sid_in = session_id.strip() if isinstance(session_id, str) else ""
        if not sid_in:
            return _fail("CHAT_NOT_FOUND", "session_id is required")
        target = self._resolve_target()
        if isinstance(target, ChatResult):
            return target
        _, authority, loop = target

        async def op(connection: Any) -> ChatResult:
            response = await connection.dispatch(
                _frame("session.resume", {"session_id": sid_in, "omit_messages": True})
            )
            snapshot, error = _split(response)
            if error is not None:
                return _map_refusal(error, generic="CHAT_ENSURE_FAILED")
            if snapshot is None:
                return _fail("CHAT_UNAVAILABLE", "gateway returned no answer")
            sid = str(snapshot.get("session_id") or sid_in)
            failure, _ = await _mutate_pin(connection, sid, snapshot, generic="CHAT_ENSURE_FAILED")
            if failure is not None:
                return failure
            info = snapshot.get("info") if isinstance(snapshot.get("info"), dict) else {}
            title = str(info.get("title") or "")
            return ChatResult(ok=True, session_id=sid, title=title, pinned=True, existed=True)

        return self._run(loop, self._with_connection(authority, op))

    def submit(self, session_id: str, text: str, *, hidden: bool = True) -> ChatResult:
        """Queue a turn on *session_id* on a fresh connection (hidden display by default)."""
        sid_in = session_id.strip() if isinstance(session_id, str) else ""
        if not sid_in:
            return _fail("CHAT_NOT_FOUND", "session_id is required")
        if not isinstance(text, str) or not text.strip():
            return _fail("CHAT_SUBMIT_FAILED", "text is required")
        target = self._resolve_target()
        if isinstance(target, ChatResult):
            return target
        _, authority, loop = target

        async def op(connection: Any) -> ChatResult:
            response = await connection.dispatch(
                _frame("session.resume", {"session_id": sid_in, "omit_messages": True})
            )
            snapshot, error = _split(response)
            if error is not None:
                return _map_refusal(error, generic="CHAT_SUBMIT_FAILED")
            if snapshot is None:
                return _fail("CHAT_UNAVAILABLE", "gateway returned no answer")
            target_sid = str(snapshot.get("session_id") or sid_in)
            params: dict[str, Any] = {
                "session_id": target_sid,
                "text": text,
                "submission_id": f"waltz-{uuid.uuid4().hex}",
                "queued": True,
            }
            if hidden:
                params["display_kind"] = "hidden"
            response = await connection.dispatch(_frame("prompt.submit", params))
            result, error = _split(response)
            if error is not None:
                return _map_refusal(error, generic="CHAT_SUBMIT_FAILED")
            if result is None:
                return _fail("CHAT_UNAVAILABLE", "gateway returned no answer")
            raw_status = result.get("status")
            status = str(raw_status) if raw_status is not None else ""
            if status == "terminal":
                return _fail("CHAT_SUBMIT_FAILED", "settled the turn without running it")
            if status not in {"queued", "started"}:
                return _fail(
                    "CHAT_SUBMIT_FAILED",
                    f"unconfirmed admission status: {status or 'empty'}",
                )
            return ChatResult(ok=True, session_id=target_sid, status=status)

        return self._run(loop, self._with_connection(authority, op))
