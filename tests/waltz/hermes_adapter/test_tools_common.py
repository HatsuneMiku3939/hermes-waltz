"""Unit tests for waltz.hermes_adapter.tools_common."""

from __future__ import annotations

import json

from waltz.hermes_adapter.tools_common import error_json, json_dumps, wake_result_to_dict
from waltz.kernel.models import SourceError, TriageDecision, WakeResult


def test_json_dumps_and_error_json_produce_sorted_utf8_payloads() -> None:
    raw = json_dumps({"b": 1, "a": "한글"})
    assert raw == '{"a": "한글", "b": 1}'

    err = json.loads(error_json("NOT_FOUND", "Missing item", missing_items=["gmail:m1"]))
    assert err == {
        "ok": False,
        "error": "NOT_FOUND",
        "message": "Missing item",
        "missing_items": ["gmail:m1"],
    }


def test_wake_result_to_dict_serializes_triage_decision_and_remind_before() -> None:
    result = WakeResult(
        route_id="personal",
        trigger="poll",
        decision="DELIVERED",
        changed_events=2,
        due_timers=1,
        delivered=True,
        digest_hash="abc123",
        source_errors=[SourceError(source="gmail", error="timeout")],
        triage_decision=TriageDecision(
            should_notify=True,
            urgency="high",
            reason="Meeting soon",
            brief_hint="Join now",
            remind_before={"ev-1": [60, 15]},
        ),
    )
    payload = wake_result_to_dict(result)
    assert payload["route_id"] == "personal"
    assert payload["source_errors"] == [{"source": "gmail", "error": "timeout"}]
    assert payload["triage_decision"] == {
        "should_notify": True,
        "urgency": "high",
        "reason": "Meeting soon",
        "brief_hint": "Join now",
        "remind_before": {"ev-1": ["1h", "15m"]},
    }
