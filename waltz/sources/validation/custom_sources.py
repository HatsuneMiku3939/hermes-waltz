"""Custom connector, MCP, and plugin source configuration validation."""

from __future__ import annotations

from typing import Any

from waltz.sources.connector_port import enforce_generic_readonly
from waltz.sources.mcp_port import validate_mcp_tool_policy
from waltz.sources.plugin_port import validate_plugin_tool_policy
from waltz.sources.validation.rules import validate_lifecycle_map

_VALID_CUSTOM_SOURCE_KINDS: tuple[str, ...] = ("connector", "mcp", "plugin")


def validate_custom_sources(raw_custom: Any) -> list[dict[str, Any]]:
    """Validate custom_sources list, enforcing unique names and read-only connector tools."""
    if not isinstance(raw_custom, list):
        raise ValueError("'custom_sources' must be a list of custom source objects.")

    validated: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    def _opt_str(entry: dict[str, Any], idx: int, key: str, default: str) -> str:
        val = entry.get(key, default)
        if val is None:
            return default
        if not isinstance(val, str):
            raise ValueError(f"'custom_sources[{idx}].{key}' must be a string.")
        stripped = val.strip()
        return stripped if stripped else default

    for idx, entry in enumerate(raw_custom):
        if not isinstance(entry, dict):
            raise ValueError(f"'custom_sources[{idx}]' must be a JSON object.")

        raw_name = entry.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError(f"'custom_sources[{idx}].name' must be a non-empty string.")
        name = raw_name.strip()
        name_key = name.lower()
        if name_key in seen_names:
            raise ValueError(f"Duplicate custom source name: {name!r}.")
        seen_names.add(name_key)

        raw_kind = entry.get("kind")
        if raw_kind is None or (isinstance(raw_kind, str) and not raw_kind.strip()):
            kind = "connector"
        elif isinstance(raw_kind, str):
            kind = raw_kind.strip().lower()
        else:
            raise ValueError(f"'custom_sources[{idx}].kind' must be a string.")
        if kind not in _VALID_CUSTOM_SOURCE_KINDS:
            allowed_kinds = ", ".join(_VALID_CUSTOM_SOURCE_KINDS)
            raise ValueError(
                f"Invalid 'custom_sources[{idx}].kind': {raw_kind!r}. Must be one of: {allowed_kinds}."
            )

        raw_tool = entry.get("tool")
        if not isinstance(raw_tool, str) or not raw_tool.strip():
            raise ValueError(f"'custom_sources[{idx}].tool' must be a non-empty string.")
        tool = raw_tool.strip()

        server = ""
        if kind == "connector":
            denied = enforce_generic_readonly(tool)
        elif kind == "mcp":
            raw_server = entry.get("server")
            if not isinstance(raw_server, str) or not raw_server.strip():
                raise ValueError(
                    f"'custom_sources[{idx}].server' must be a non-empty string for kind 'mcp'."
                )
            server = raw_server.strip()
            denied = validate_mcp_tool_policy(server, tool)
        else:
            denied = validate_plugin_tool_policy(tool)

        if denied is not None:
            err_msg = str(denied.get("error", {}).get("message") or f"Blocked tool: {tool}")
            raise ValueError(err_msg)

        raw_params = entry.get("params", {})
        if raw_params is None:
            params: dict[str, Any] = {}
        elif isinstance(raw_params, dict):
            params = dict(raw_params)
        else:
            raise ValueError(f"'custom_sources[{idx}].params' must be a JSON object.")

        lifecycle_map = validate_lifecycle_map(
            entry.get("lifecycle_map"),
            f"custom_sources[{idx}].lifecycle_map",
        )

        normalized_entry: dict[str, Any] = {
            "name": name,
            "kind": kind,
            "tool": tool,
            "params": params,
            "items_path": _opt_str(entry, idx, "items_path", ""),
            "id_field": _opt_str(entry, idx, "id_field", "id"),
            "title_field": _opt_str(entry, idx, "title_field", "title"),
            "timestamp_field": _opt_str(entry, idx, "timestamp_field", ""),
            "snippet_field": _opt_str(entry, idx, "snippet_field", ""),
            "thread_field": _opt_str(entry, idx, "thread_field", ""),
            "participants_field": _opt_str(entry, idx, "participants_field", ""),
            "due_field": _opt_str(entry, idx, "due_field", ""),
            "status_field": _opt_str(entry, idx, "status_field", ""),
            "lifecycle_map": lifecycle_map,
        }
        if kind == "mcp":
            normalized_entry["server"] = server
        validated.append(normalized_entry)

    return validated
