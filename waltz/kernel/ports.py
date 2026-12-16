"""Protocol interfaces (ports) decoupling the Waltz Kernel from external runtimes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from waltz.kernel.models import DEFAULT_TRIAGE_TIMEOUT_SEC, InboxItem, TriageDecision


class Clock(Protocol):
    """Injectable UTC clock for deterministic scheduling and tests."""

    def now_utc(self) -> datetime: ...


class SystemClock:
    """Default production clock returning the current UTC datetime."""

    def now_utc(self) -> datetime:
        return datetime.now(UTC)


class SourceAdapter(Protocol):
    """Read-only Inbox source adapter."""

    name: str

    def poll(self) -> tuple[list[InboxItem], str | None]: ...


class FilterPort(Protocol):
    """Semantic triage classifier for ordinary Inbox changes."""

    def triage(
        self,
        route_id: str,
        items: list[InboxItem],
        context_summary: str,
        *,
        triage_mode: str = "light",
        workspace_dir: str = "",
        triage_timeout_sec: int = DEFAULT_TRIAGE_TIMEOUT_SEC,
        model: str = "",
        provider: str = "",
    ) -> TriageDecision: ...


class DeliveryAdapter(Protocol):
    """Proactive Outbox delivery port."""

    def deliver(self, session_key: str, content: str) -> bool: ...
