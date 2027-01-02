"""Unit tests for waltz.hermes_adapter.tool_schemas."""

from __future__ import annotations

from waltz.hermes_adapter import tool_schemas, tools

_ALL_SCHEMA_NAMES = (
    "WALTZ_BIND_SCHEMA",
    "WALTZ_STATUS_SCHEMA",
    "WALTZ_FOLLOWUP_SCHEMA",
    "WALTZ_WAKE_NOW_SCHEMA",
    "WALTZ_CONFIGURE_SCHEMA",
    "WALTZ_RECORD_TRIAGE_SCHEMA",
    "WALTZ_GET_WAKE_PAYLOAD_SCHEMA",
    "WALTZ_LIST_INBOX_SCHEMA",
    "WALTZ_PREVIEW_TRIAGE_SCHEMA",
    "WALTZ_HEALTH_SCHEMA",
    "WALTZ_EXPLAIN_ITEM_SCHEMA",
)


def test_all_tool_schemas_are_strict_object_schemas_and_reexported() -> None:
    for name in _ALL_SCHEMA_NAMES:
        schema = getattr(tool_schemas, name)
        assert isinstance(schema, dict)
        assert schema["type"] == "object"
        assert isinstance(schema["properties"], dict)
        assert schema["additionalProperties"] is False
        assert getattr(tools, name) is schema


def test_required_fields_on_key_schemas() -> None:
    assert tool_schemas.WALTZ_FOLLOWUP_SCHEMA["required"] == ["title"]
    assert tool_schemas.WALTZ_CONFIGURE_SCHEMA["required"] == ["route_id"]
    assert tool_schemas.WALTZ_GET_WAKE_PAYLOAD_SCHEMA["required"] == ["outbox_id"]
    assert set(tool_schemas.WALTZ_RECORD_TRIAGE_SCHEMA["required"]) == {
        "triage_token",
        "notify",
        "urgency",
        "reason",
        "selected_item_ids",
    }
