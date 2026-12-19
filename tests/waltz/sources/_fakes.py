"""Offline unit tests for waltz.sources."""

from __future__ import annotations

from datetime import datetime
from typing import Any


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now_utc(self) -> datetime:
        return self.current


class StubConnector:
    def __init__(
        self,
        response: dict[str, Any] | None = None,
        *,
        responses: list[dict[str, Any] | Exception] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.response = response or {}
        self.responses = list(responses) if responses is not None else None
        self.error = error
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        self.calls.append((tool_name, arguments, call_id))
        if self.responses is not None:
            idx = min(len(self.calls) - 1, len(self.responses) - 1)
            nxt = self.responses[idx]
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        if self.error is not None:
            raise self.error
        return self.response


class StubDevice:
    def __init__(
        self,
        response: dict[str, Any] | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.response = response if response is not None else {"status": "succeeded"}
        self.error = error
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        self.calls.append((tool_name, arguments, call_id))
        if self.error is not None:
            raise self.error
        return self.response
