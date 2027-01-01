"""Generic read-only Hermes plugin tool Inbox source adapter."""

from __future__ import annotations

from typing import Any

from waltz.kernel.ports import Clock
from waltz.sources.generic_base import _GenericToolSource
from waltz.sources.item_mapping import MAX_SNIPPET_LENGTH, FieldMapping
from waltz.sources.plugin_port import PluginToolPort, validate_plugin_tool_policy


class GenericPluginSource(_GenericToolSource):
    """Read-only generic plugin source backed by any read-only PluginToolPort tool."""

    _envelope_key = "result"
    _source_label = "plugin response"
    _item_kind = "plugin_item"

    def __init__(
        self,
        plugin_port: PluginToolPort,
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
        self._plugin_port = plugin_port

    def _validate_policy(self) -> dict[str, Any] | None:
        return validate_plugin_tool_policy(self._tool)

    def _invoke_tool(self, arguments: dict[str, Any], call_id: str) -> Any:
        return self._plugin_port.call_readonly(self._tool, arguments, call_id)
