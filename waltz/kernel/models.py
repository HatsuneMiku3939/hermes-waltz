"""Immutable data models and deterministic hashing for the Waltz Kernel."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any


def compute_snapshot_hash(stable_fields: dict[str, Any]) -> str:
    """Return a 16-char lowercase SHA-256 hex digest over canonical JSON."""
    canonical = json.dumps(
        stable_fields,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class InboxItem:
    """Normalized observation emitted by a read-only Inbox source."""

    source: str
    item_id: str
    kind: str
    snapshot_hash: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RouteConfig:
    """Configuration binding a set of Inbox sources to one Outbox session."""

    route_id: str
    session_key: str
    sources: tuple[str, ...] = ()
    poll_interval_sec: int = 600
    daily_brief_time: str | None = None
    timezone: str = "UTC"

    def __post_init__(self) -> None:
        if not isinstance(self.sources, tuple):
            object.__setattr__(self, "sources", tuple(self.sources))


@dataclass(frozen=True)
class TimerRecord:
    """Durable timer entry for follow-ups or scheduled triggers."""

    id: str
    route_id: str
    kind: str
    due_at: str
    title: str
    payload: dict[str, Any] = field(default_factory=dict)
    status: str = "pending"
    created_at: str = ""
    completed_at: str | None = None


@dataclass(frozen=True)
class TriageDecision:
    """Output of the lightweight triage filter for ordinary Inbox changes."""

    should_notify: bool
    urgency: str = "normal"
    reason: str = ""
    brief_hint: str = ""


@dataclass(frozen=True)
class SourceError:
    """Isolated error reported by a single source adapter during a wake."""

    source: str
    error: str


@dataclass(frozen=True)
class WakeResult:
    """Structured outcome of a single route wake execution."""

    route_id: str
    trigger: str
    decision: str
    changed_events: int = 0
    due_timers: int = 0
    delivered: bool = False
    digest_hash: str | None = None
    source_errors: tuple[SourceError, ...] = ()
    triage_decision: TriageDecision | None = None
