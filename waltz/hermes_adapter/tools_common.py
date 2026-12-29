"""Shared JSON serialization and WakeResult formatting helpers for Waltz tool handlers."""

from __future__ import annotations

import json
from typing import Any

from waltz.kernel.models import WakeResult, format_duration_minutes


def json_dumps(payload: dict[str, Any]) -> str:
    """Serialize a tool handler response dictionary as deterministic UTF-8 JSON."""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def error_json(error: str, message: str, **extra: Any) -> str:
    """Serialize a standard Waltz tool error payload."""
    return json_dumps({"ok": False, "error": error, "message": message, **extra})


def wake_result_to_dict(result: WakeResult) -> dict[str, Any]:
    """Convert a WakeResult into a JSON-serializable response dictionary."""
    data: dict[str, Any] = {
        "route_id": result.route_id,
        "trigger": result.trigger,
        "decision": result.decision,
        "changed_events": result.changed_events,
        "due_timers": result.due_timers,
        "delivered": result.delivered,
        "digest_hash": result.digest_hash,
        "source_errors": [
            {"source": err.source, "error": err.error} for err in result.source_errors
        ],
    }
    if result.triage_decision is not None:
        triage_data: dict[str, Any] = {
            "should_notify": result.triage_decision.should_notify,
            "urgency": result.triage_decision.urgency,
            "reason": result.triage_decision.reason,
            "brief_hint": result.triage_decision.brief_hint,
        }
        if result.triage_decision.remind_before:
            triage_data["remind_before"] = {
                item_id: [format_duration_minutes(m) for m in offsets]
                for item_id, offsets in result.triage_decision.remind_before.items()
            }
        data["triage_decision"] = triage_data
    return data
