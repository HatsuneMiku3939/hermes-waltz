"""Generic read-only plain MCP Inbox source adapter."""

from __future__ import annotations

from typing import Any

from waltz.kernel.ports import Clock
from waltz.sources.generic_base import _GenericToolSource
from waltz.sources.item_mapping import MAX_SNIPPET_LENGTH, FieldMapping
from waltz.sources.mcp_port import McpToolPort, validate_mcp_tool_policy


class GenericMcpSource(_GenericToolSource):
    """Read-only generic MCP source backed by any read-only McpToolPort tool."""

    _envelope_key = "result"
    _source_label = "MCP response"
    _item_kind = "mcp_item"

    def __init__(
        self,
        mcp_port: McpToolPort,
        server: str,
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
        self._mcp_port = mcp_port
        self._server = server.strip()

    def _validate_policy(self) -> dict[str, Any] | None:
        return validate_mcp_tool_policy(self._server, self._tool)

    def _invoke_tool(self, arguments: dict[str, Any], call_id: str) -> Any:
        return self._mcp_port.call_readonly(self._server, self._tool, arguments, call_id)
