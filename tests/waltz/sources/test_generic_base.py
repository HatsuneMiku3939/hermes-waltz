"""Unit tests for waltz.sources.generic_base._GenericToolSource."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from tests.waltz.sources._fakes import FakeClock
from waltz.sources.generic_base import _GenericToolSource
from waltz.sources.item_mapping import FieldMapping


class _DummyToolSource(_GenericToolSource):
    _envelope_key = "result"
    _source_label = "dummy response"
    _item_kind = "dummy_item"

    def __init__(
        self,
        response: Any,
        *,
        policy_error: dict[str, Any] | None = None,
        field_mapping: FieldMapping | None = None,
    ) -> None:
        super().__init__(
            tool="list_dummy",
            name=" dummy ",
            params={"limit": 5},
            field_mapping=field_mapping,
            clock=FakeClock(datetime(2026, 12, 20, 10, 0, tzinfo=UTC)),
        )
        self._response = response
        self._policy_error = policy_error
        self.invoked: list[tuple[dict[str, Any], str]] = []

    def _validate_policy(self) -> dict[str, Any] | None:
        return self._policy_error

    def _invoke_tool(self, arguments: dict[str, Any], call_id: str) -> Any:
        self.invoked.append((arguments, call_id))
        return self._response


def test_generic_tool_source_poll_maps_and_enforces_policy() -> None:
    blocked = _DummyToolSource(
        {"ok": True, "result": []},
        policy_error={"ok": False, "error": {"code": "DENIED", "message": "blocked"}},
    )
    items, err = blocked.poll()
    assert items == []
    assert err == "DENIED: blocked"
    assert blocked.invoked == []

    src = _DummyToolSource(
        {"ok": True, "result": [{"key": "k1", "label": "Item 1"}]},
        field_mapping=FieldMapping(id_field="key", title_field="label"),
    )
    items, err = src.poll()
    assert err is None
    assert len(items) == 1
    assert items[0].source == "dummy"
    assert items[0].item_id == "k1"
    assert items[0].kind == "dummy_item"
    assert items[0].metadata["title"] == "Item 1"
    assert src.invoked == [({"limit": 5}, "dummy-poll-1797760800")]
