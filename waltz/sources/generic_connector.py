"""Generic read-only connector Inbox source adapter."""

from __future__ import annotations

from typing import Any

from waltz.kernel.ports import Clock
from waltz.sources.connector_port import (
    ConnectorPort,
    enforce_generic_readonly,
    extract_connector_error,
)
from waltz.sources.generic_base import _GenericToolSource
from waltz.sources.item_mapping import MAX_PARTICIPANTS, MAX_SNIPPET_LENGTH, FieldMapping

__all__ = ["GenericConnectorSource", "MAX_PARTICIPANTS", "MAX_SNIPPET_LENGTH"]


class GenericConnectorSource(_GenericToolSource):
    """Read-only generic connector source backed by any read-only ConnectorPort tool."""

    _envelope_key = "response"
    _source_label = "connector response"
    _item_kind = "connector_item"

    def __init__(
        self,
        connector: ConnectorPort,
        tool: str,
        name: str,
        params: dict[str, Any] | None = None,
        field_mapping: FieldMapping | None = None,
        clock: Clock | None = None,
        max_snippet_length: int = MAX_SNIPPET_LENGTH,
    ) -> None:
        super().__init__(
            tool=tool,
            name=name,
            params=params,
            field_mapping=field_mapping,
            clock=clock,
            max_snippet_length=max_snippet_length,
        )
        self._connector = connector

    def _validate_policy(self) -> dict[str, Any] | None:
        return enforce_generic_readonly(self._tool)

    def _extract_error(self, response: Any) -> str | None:
        return extract_connector_error(response)

    def _invoke_tool(self, arguments: dict[str, Any], call_id: str) -> Any:
        return self._connector.call_readonly(self._tool, arguments, call_id)
