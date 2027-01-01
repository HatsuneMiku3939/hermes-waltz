"""Shared base class for generic read-only tool-backed Inbox sources."""

from __future__ import annotations

from datetime import UTC
from typing import Any

from waltz.kernel.models import InboxItem
from waltz.kernel.ports import Clock, SystemClock
from waltz.sources.item_mapping import (
    MAX_SNIPPET_LENGTH,
    FieldMapping,
    discover_items,
    normalize_mapped_items,
)
from waltz.sources.tool_policy import extract_tool_error


class _GenericToolSource:
    """Base polling pipeline for generic read-only connector, MCP, and plugin sources."""

    _envelope_key: str = "result"
    _source_label: str = "tool response"
    _item_kind: str = "generic_item"

    def __init__(
        self,
        *,
        tool: str,
        name: str,
        params: dict[str, Any] | None = None,
        field_mapping: FieldMapping | None = None,
        clock: Clock | None = None,
        max_snippet_length: int = MAX_SNIPPET_LENGTH,
    ) -> None:
        self.name = name.strip()
        self._tool = tool.strip()
        self._params: dict[str, Any] = dict(params) if isinstance(params, dict) else {}
        self._mapping = field_mapping if field_mapping is not None else FieldMapping()
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._max_snippet_length = max(0, int(max_snippet_length))

    def _validate_policy(self) -> dict[str, Any] | None:
        return None

    def _extract_error(self, response: Any) -> str | None:
        return extract_tool_error(response)

    def _invoke_tool(self, arguments: dict[str, Any], call_id: str) -> Any:
        raise NotImplementedError

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Validate policy, invoke the underlying read-only tool, and normalize items."""
        denied = self._validate_policy()
        if denied is not None:
            return [], self._extract_error(denied)

        now_utc = self._clock.now_utc().astimezone(UTC)
        call_id = f"{self.name}-poll-{int(now_utc.timestamp())}"

        try:
            response = self._invoke_tool(dict(self._params), call_id)
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"

        error = self._extract_error(response)
        if error is not None:
            return [], error

        try:
            payload = (
                response[self._envelope_key]
                if isinstance(response.get(self._envelope_key), (dict, list))
                else response
            )
            raw_items, discover_err = discover_items(
                payload,
                self._mapping.items_path,
                source_label=self._source_label,
            )
            if discover_err is not None or raw_items is None:
                return [], discover_err or "INVALID_RESPONSE: items is not a list"

            inbox_items = normalize_mapped_items(
                raw_items,
                source_name=self.name,
                item_kind=self._item_kind,
                mapping=self._mapping,
                max_snippet_length=self._max_snippet_length,
            )
            return inbox_items, None
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"
