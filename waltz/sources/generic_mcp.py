"""Generic read-only plain MCP Inbox source adapter."""

from __future__ import annotations

from datetime import UTC
from typing import Any

from waltz.kernel.models import InboxItem
from waltz.kernel.ports import Clock, SystemClock
from waltz.sources.item_mapping import FieldMapping, discover_items, normalize_mapped_items
from waltz.sources.mcp_port import McpToolPort, validate_mcp_tool_policy
from waltz.sources.tool_policy import extract_tool_error


class GenericMcpSource:
    """Read-only generic MCP source backed by any read-only McpToolPort tool."""

    def __init__(
        self,
        mcp_port: McpToolPort,
        server: str,
        tool: str,
        name: str,
        params: dict[str, Any] | None = None,
        items_path: str = "",
        id_field: str = "id",
        title_field: str = "title",
        timestamp_field: str = "",
        snippet_field: str = "",
        thread_field: str = "",
        participants_field: str = "",
        due_field: str = "",
        clock: Clock | None = None,
    ) -> None:
        self.name = name.strip()
        self._mcp_port = mcp_port
        self._server = server.strip()
        self._tool = tool.strip()
        self._params: dict[str, Any] = dict(params) if isinstance(params, dict) else {}
        self._mapping = FieldMapping.from_raw(
            items_path=items_path,
            id_field=id_field,
            title_field=title_field,
            timestamp_field=timestamp_field,
            snippet_field=snippet_field,
            thread_field=thread_field,
            participants_field=participants_field,
            due_field=due_field,
        )
        self._clock: Clock = clock if clock is not None else SystemClock()

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll the read-only MCP tool and normalize into stable-hash InboxItems."""
        denied = validate_mcp_tool_policy(self._server, self._tool)
        if denied is not None:
            return [], extract_tool_error(denied)

        now_utc = self._clock.now_utc().astimezone(UTC)
        call_id = f"{self.name}-poll-{int(now_utc.timestamp())}"

        try:
            response = self._mcp_port.call_readonly(
                self._server,
                self._tool,
                dict(self._params),
                call_id,
            )
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"

        error = extract_tool_error(response)
        if error is not None:
            return [], error

        try:
            payload = (
                response["result"] if isinstance(response.get("result"), (dict, list)) else response
            )
            raw_items, discover_err = discover_items(
                payload,
                self._mapping.items_path,
                source_label="MCP response",
            )
            if discover_err is not None or raw_items is None:
                return [], discover_err or "INVALID_RESPONSE: items is not a list"

            inbox_items = normalize_mapped_items(
                raw_items,
                source_name=self.name,
                item_kind="mcp_item",
                mapping=self._mapping,
            )
            return inbox_items, None
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"
