"""Proactive Outbox delivery adapter backed by PluginContext.inject_message."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def local_chat_session_id(session_key: str) -> str:
    """Return the session id for canonical local keys agent:<ns>:local:dm:<sid>."""
    if not isinstance(session_key, str):
        return ""
    parts = session_key.split(":")
    if (
        len(parts) == 5
        and parts[0] == "agent"
        and parts[1].strip()
        and parts[2] == "local"
        and parts[3] == "dm"
        and parts[4].strip()
    ):
        return parts[4]
    return ""


class HermesDeliveryAdapter:
    """DeliveryAdapter that submits local chat turns and falls back to ctx.inject_message."""

    def __init__(
        self,
        ctx: Any,
        chat_port: Any | None = None,
        store: Any | None = None,
    ) -> None:
        self._ctx = ctx
        self._chat_port = chat_port
        self._store = store

    def _bound_session_id(self, session_key: str) -> str:
        local_id = local_chat_session_id(session_key)
        if not local_id:
            return ""
        if self._store is not None:
            try:
                routes = self._store.list_routes()
            except Exception as exc:
                logger.warning("HermesDeliveryAdapter list_routes failed: %s", exc)
                routes = []
            for route in routes:
                if getattr(route, "session_key", None) != session_key:
                    continue
                settings = getattr(route, "settings", None)
                raw_id = settings.get("bound_chat_id") if isinstance(settings, dict) else None
                if isinstance(raw_id, str) and raw_id.strip():
                    return raw_id.strip()
        return local_id

    def deliver(self, session_key: str, content: str) -> bool:
        """Deliver a wake payload to session_key and return gateway acceptance."""
        if not session_key or not session_key.strip():
            return False
        if not content:
            return False
        session_id = self._bound_session_id(session_key)
        if self._chat_port is not None and session_id:
            try:
                result = self._chat_port.submit(session_id, content, hidden=True)
            except Exception as exc:
                logger.warning(
                    "HermesDeliveryAdapter chat submit failed for session %s: %s",
                    session_key,
                    exc,
                )
                return False
            if result.ok:
                return True
            if result.error in {"CHAT_UNAVAILABLE", "HERMES_TOO_OLD"}:
                logger.info(
                    "HermesDeliveryAdapter chat port unavailable (%s); using inject_message",
                    result.error,
                )
            else:
                # Deleted chat (CHAT_NOT_FOUND) returns False so the kernel outbox retries;
                # re-running waltz_bind with ensure_chat recreates the chat.
                logger.warning(
                    "HermesDeliveryAdapter chat submit failed for %s: %s",
                    session_id,
                    result.error or "CHAT_SUBMIT_FAILED",
                )
                return False
        try:
            return bool(
                self._ctx.inject_message(
                    content,
                    role="user",
                    session_key=session_key,
                )
            )
        except Exception as exc:
            logger.warning(
                "HermesDeliveryAdapter inject_message failed for session %s: %s",
                session_key,
                exc,
            )
            return False
