"""Proactive Outbox delivery adapter backed by PluginContext.inject_message."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class HermesDeliveryAdapter:
    """DeliveryAdapter delegating proactive wake payloads to ctx.inject_message."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx

    def deliver(self, session_key: str, content: str) -> bool:
        """Inject a wake payload into session_key and return gateway acceptance."""
        if not session_key or not session_key.strip():
            return False
        if not content:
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
