"""Shared route settings validation and normalization for Dashboard API and chat tools."""

from __future__ import annotations

import re
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from waltz.kernel.models import (
    DEFAULT_BRIEF_INSTRUCTIONS,
    DEFAULT_TRIAGE_INSTRUCTIONS,
    MAX_AUTO_ACTION_INSTRUCTION_LEN,
    MAX_AUTO_ACTION_TITLE_LEN,
    MAX_AUTO_ACTIONS,
    MAX_INSTRUCTIONS_LEN,
    MAX_REFETCH_PER_POLL_CAP,
    MAX_TRIAGE_MODEL_LEN,
    MAX_TRIAGE_PROVIDER_LEN,
    MAX_TRIAGE_RULE_INSTRUCTION_LEN,
    MAX_TRIAGE_RULE_TITLE_LEN,
    MAX_TRIAGE_RULES,
    MAX_TRIAGE_TIMEOUT_SEC,
    MAX_WORKSPACE_DIR_LEN,
    MIN_TRIAGE_TIMEOUT_SEC,
    VALID_TRIAGE_MODES,
    RouteConfig,
    normalize_route_settings,
)
from waltz.sources.connector_port import enforce_generic_readonly
from waltz.sources.device_port import PHONE_LOOKAHEAD_HOURS_MAX
from waltz.sources.mcp_port import validate_mcp_tool_policy
from waltz.sources.plugin_port import validate_plugin_tool_policy

_CUSTOM_ONLY_SOURCE_TYPES: frozenset[str] = frozenset({"connector", "mcp", "plugin"})
_VALID_CUSTOM_SOURCE_KINDS: tuple[str, ...] = ("connector", "mcp", "plugin")

_HHMM_RE = re.compile(r"^(\d{2}):(\d{2})$")
_MAX_RESULTS_MIN = 1
_MAX_RESULTS_MAX = 100
_LOOKAHEAD_HOURS_MIN = 1
_LOOKAHEAD_HOURS_MAX = 720


def validate_sources(raw_sources: Any, available_types: tuple[str, ...]) -> tuple[str, ...]:
    """Validate and deduplicate a list of built-in/registered source names."""
    if not isinstance(raw_sources, list):
        raise ValueError("'sources' must be a list of source type names.")
    allowed_types = tuple(t for t in available_types if t not in _CUSTOM_ONLY_SOURCE_TYPES)
    allowed = set(allowed_types)
    normalized: list[str] = []
    seen: set[str] = set()
    for entry in raw_sources:
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError("Each entry in 'sources' must be a non-empty string.")
        source_name = entry.strip().lower()
        if source_name not in allowed:
            available = ", ".join(allowed_types)
            raise ValueError(f"Unknown source type: {source_name!r}. Available: {available}")
        if source_name not in seen:
            seen.add(source_name)
            normalized.append(source_name)
    return tuple(normalized)


def validate_poll_interval(raw_poll: Any) -> int:
    """Validate a non-negative integer poll interval in seconds."""
    if isinstance(raw_poll, bool) or not isinstance(raw_poll, int):
        raise ValueError("'poll_interval_sec' must be a non-negative integer.")
    if raw_poll < 0:
        raise ValueError("'poll_interval_sec' must be >= 0.")
    return raw_poll


def validate_hhmm(raw_time: Any, field_name: str) -> str:
    """Validate a 24-hour HH:MM string."""
    if not isinstance(raw_time, str):
        raise ValueError(f"'{field_name}' must be a string in HH:MM format.")
    stripped = raw_time.strip()
    match = _HHMM_RE.fullmatch(stripped)
    if match is None:
        raise ValueError(f"Invalid HH:MM {field_name}: {raw_time!r}")
    hour = int(match.group(1))
    minute = int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Out-of-range HH:MM {field_name}: {raw_time!r}")
    return f"{hour:02d}:{minute:02d}"


def validate_daily_brief_time(raw_time: Any) -> str | None:
    """Validate an optional daily brief HH:MM time (None or empty string clears it)."""
    if raw_time is None:
        return None
    if not isinstance(raw_time, str):
        raise ValueError("'daily_brief_time' must be a string in HH:MM format or null.")
    if not raw_time.strip():
        return None
    return validate_hhmm(raw_time, "daily_brief_time")


def validate_timezone(raw_tz: Any) -> str:
    """Validate an IANA timezone name."""
    if not isinstance(raw_tz, str) or not raw_tz.strip():
        raise ValueError("'timezone' must be a non-empty IANA timezone name.")
    tz_name = raw_tz.strip()
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ValueError(f"Invalid IANA timezone: {tz_name!r}") from exc
    return tz_name


def _validate_int_bounds(raw: Any, field_name: str, *, minimum: int, maximum: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"'{field_name}' must be an integer between {minimum} and {maximum}.")
    if raw < minimum or raw > maximum:
        raise ValueError(f"'{field_name}' must be between {minimum} and {maximum}.")
    return raw


def _validate_extra_params(raw: Any, field_name: str) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"'{field_name}' must be a JSON object.")
    return dict(raw)


def validate_quiet_hours(raw_quiet: Any, existing: dict[str, Any]) -> dict[str, Any]:
    """Validate quiet_hours dict merged over existing values."""
    if not isinstance(raw_quiet, dict):
        raise ValueError("'quiet_hours' must be a JSON object.")
    enabled = existing.get("enabled", False)
    if "enabled" in raw_quiet:
        if not isinstance(raw_quiet["enabled"], bool):
            raise ValueError("'quiet_hours.enabled' must be a boolean.")
        enabled = raw_quiet["enabled"]

    start = str(existing.get("start", "23:00"))
    if "start" in raw_quiet:
        start = validate_hhmm(raw_quiet["start"], "quiet_hours.start")

    end = str(existing.get("end", "07:00"))
    if "end" in raw_quiet:
        end = validate_hhmm(raw_quiet["end"], "quiet_hours.end")

    return {"enabled": enabled, "start": start, "end": end}


def validate_daily_brief_enabled(raw_enabled: Any) -> bool:
    """Validate daily_brief_enabled boolean."""
    if not isinstance(raw_enabled, bool):
        raise ValueError("'daily_brief_enabled' must be a boolean.")
    return raw_enabled


def validate_brief_instructions(raw_instructions: Any) -> str:
    """Validate brief_instructions string (None resets to default; '' clears)."""
    if raw_instructions is None:
        return DEFAULT_BRIEF_INSTRUCTIONS
    if not isinstance(raw_instructions, str):
        raise ValueError("'brief_instructions' must be a string.")
    if len(raw_instructions) > MAX_INSTRUCTIONS_LEN:
        raise ValueError(f"'brief_instructions' must be at most {MAX_INSTRUCTIONS_LEN} characters.")
    return raw_instructions


def validate_triage_enabled(raw_triage: Any) -> bool:
    """Validate triage_enabled boolean."""
    if not isinstance(raw_triage, bool):
        raise ValueError("'triage_enabled' must be a boolean.")
    return raw_triage


def validate_triage_mode(raw_mode: Any) -> str:
    """Validate triage_mode ('light' or 'full')."""
    if not isinstance(raw_mode, str) or not raw_mode.strip():
        allowed = ", ".join(VALID_TRIAGE_MODES)
        raise ValueError(f"'triage_mode' must be one of: {allowed}.")
    normalized = raw_mode.strip().lower()
    if normalized not in VALID_TRIAGE_MODES:
        allowed = ", ".join(VALID_TRIAGE_MODES)
        raise ValueError(f"Invalid 'triage_mode': {raw_mode!r}. Must be one of: {allowed}.")
    return normalized


def validate_triage_timeout_sec(raw_timeout: Any) -> int:
    """Validate triage_timeout_sec (integer between MIN_TRIAGE_TIMEOUT_SEC and MAX_TRIAGE_TIMEOUT_SEC)."""
    return _validate_int_bounds(
        raw_timeout,
        "triage_timeout_sec",
        minimum=MIN_TRIAGE_TIMEOUT_SEC,
        maximum=MAX_TRIAGE_TIMEOUT_SEC,
    )


def _validate_triage_cli_value(raw: Any, field_name: str, *, max_len: int) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError(f"'{field_name}' must be a string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError(f"'{field_name}' must not contain control characters or newlines.")
    trimmed = raw.strip()
    if len(trimmed) > max_len:
        raise ValueError(f"'{field_name}' must be at most {max_len} characters.")
    if trimmed.startswith("-"):
        raise ValueError(f"'{field_name}' must not start with '-'.")
    return trimmed


def validate_triage_model(raw: Any) -> str:
    """Validate optional triage_model string (trimmed, bounded, CLI-safe)."""
    return _validate_triage_cli_value(raw, "triage_model", max_len=MAX_TRIAGE_MODEL_LEN)


def validate_triage_provider(raw: Any) -> str:
    """Validate optional triage_provider string (trimmed, bounded, CLI-safe)."""
    return _validate_triage_cli_value(raw, "triage_provider", max_len=MAX_TRIAGE_PROVIDER_LEN)


def validate_triage_instructions(raw_instructions: Any) -> str:
    """Validate triage_instructions string (None resets to default; '' clears)."""
    if raw_instructions is None:
        return DEFAULT_TRIAGE_INSTRUCTIONS
    if not isinstance(raw_instructions, str):
        raise ValueError("'triage_instructions' must be a string.")
    if len(raw_instructions) > MAX_INSTRUCTIONS_LEN:
        raise ValueError(
            f"'triage_instructions' must be at most {MAX_INSTRUCTIONS_LEN} characters."
        )
    return raw_instructions


def validate_workspace_dir(raw_workspace_dir: Any) -> str:
    """Validate optional workspace_dir path string (trimmed, max 1024 chars)."""
    if raw_workspace_dir is None:
        return ""
    if not isinstance(raw_workspace_dir, str):
        raise ValueError("'workspace_dir' must be a string.")
    trimmed = raw_workspace_dir.strip()
    if len(trimmed) > MAX_WORKSPACE_DIR_LEN:
        raise ValueError(f"'workspace_dir' must be at most {MAX_WORKSPACE_DIR_LEN} characters.")
    return trimmed


def _validate_source_scoped_rules(
    raw: Any,
    *,
    field_name: str,
    item_label: str,
    max_items: int,
    max_title_len: int,
    max_instruction_len: int,
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ValueError(f"'{field_name}' must be a list of {item_label} objects.")
    if len(raw) > max_items:
        raise ValueError(f"'{field_name}' must contain at most {max_items} entries.")

    validated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ValueError(f"'{field_name}[{idx}]' must be a JSON object.")

        raw_title = entry.get("title")
        if not isinstance(raw_title, str) or not raw_title.strip():
            raise ValueError(f"'{field_name}[{idx}].title' must be a non-empty string.")
        title = raw_title.strip()
        if len(title) > max_title_len:
            raise ValueError(
                f"'{field_name}[{idx}].title' must be at most {max_title_len} characters."
            )

        raw_instruction = entry.get("instruction")
        if not isinstance(raw_instruction, str) or not raw_instruction.strip():
            raise ValueError(f"'{field_name}[{idx}].instruction' must be a non-empty string.")
        instruction = raw_instruction.strip()
        if len(instruction) > max_instruction_len:
            raise ValueError(
                f"'{field_name}[{idx}].instruction' must be at most "
                f"{max_instruction_len} characters."
            )

        if "enabled" in entry:
            raw_enabled = entry["enabled"]
            if not isinstance(raw_enabled, bool):
                raise ValueError(f"'{field_name}[{idx}].enabled' must be a boolean.")
            enabled = raw_enabled
        else:
            enabled = True

        raw_id = entry.get("id")
        if raw_id is None:
            rule_id = uuid4().hex[:8]
            while rule_id in seen_ids:
                rule_id = uuid4().hex[:8]
        elif isinstance(raw_id, str):
            stripped_id = raw_id.strip()
            if stripped_id:
                if stripped_id in seen_ids:
                    raise ValueError(f"Duplicate '{field_name}' id: {stripped_id!r}.")
                rule_id = stripped_id
            else:
                rule_id = uuid4().hex[:8]
                while rule_id in seen_ids:
                    rule_id = uuid4().hex[:8]
        else:
            raise ValueError(f"'{field_name}[{idx}].id' must be a string.")
        seen_ids.add(rule_id)

        raw_sources = entry.get("sources")
        rule_sources: list[str] = []
        if raw_sources is not None:
            if not isinstance(raw_sources, list):
                raise ValueError(
                    f"'{field_name}[{idx}].sources' must be a list of non-empty source names."
                )
            seen_sources: set[str] = set()
            for src_idx, src in enumerate(raw_sources):
                if not isinstance(src, str) or not src.strip():
                    raise ValueError(
                        f"'{field_name}[{idx}].sources[{src_idx}]' must be a non-empty string."
                    )
                src_norm = src.strip().lower()
                if src_norm not in seen_sources:
                    seen_sources.add(src_norm)
                    rule_sources.append(src_norm)

        validated.append(
            {
                "id": rule_id,
                "title": title,
                "enabled": enabled,
                "sources": rule_sources,
                "instruction": instruction,
            }
        )

    return validated


def validate_auto_actions(raw: Any) -> list[dict[str, Any]]:
    """Validate per-route auto_actions list (up to MAX_AUTO_ACTIONS rules)."""
    return _validate_source_scoped_rules(
        raw,
        field_name="auto_actions",
        item_label="auto-action",
        max_items=MAX_AUTO_ACTIONS,
        max_title_len=MAX_AUTO_ACTION_TITLE_LEN,
        max_instruction_len=MAX_AUTO_ACTION_INSTRUCTION_LEN,
    )


def validate_triage_rules(raw: Any) -> list[dict[str, Any]]:
    """Validate per-route triage_rules list (up to MAX_TRIAGE_RULES rules)."""
    return _validate_source_scoped_rules(
        raw,
        field_name="triage_rules",
        item_label="triage-rule",
        max_items=MAX_TRIAGE_RULES,
        max_title_len=MAX_TRIAGE_RULE_TITLE_LEN,
        max_instruction_len=MAX_TRIAGE_RULE_INSTRUCTION_LEN,
    )


def validate_source_configs(
    raw_configs: Any,
    available_types: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    """Validate per-source configuration dicts including extra_params and calendar defaults."""
    if not isinstance(raw_configs, dict):
        raise ValueError("'source_configs' must be a JSON object.")
    allowed_types = tuple(t for t in available_types if t not in _CUSTOM_ONLY_SOURCE_TYPES)
    allowed = set(allowed_types)
    validated: dict[str, dict[str, Any]] = {}

    for raw_name, raw_cfg in raw_configs.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError("Each key in 'source_configs' must be a non-empty source name.")
        source_name = raw_name.strip().lower()
        if source_name not in allowed:
            available = ", ".join(allowed_types)
            raise ValueError(
                f"Unknown source type in 'source_configs': {source_name!r}. Available: {available}"
            )
        if not isinstance(raw_cfg, dict):
            raise ValueError(f"'source_configs.{source_name}' must be a JSON object.")

        cleaned: dict[str, Any] = dict(raw_cfg)
        if source_name == "gmail":
            if "query" in cleaned:
                raw_query = cleaned["query"]
                if raw_query is not None and not isinstance(raw_query, str):
                    raise ValueError("'source_configs.gmail.query' must be a string or null.")
            if "max_results" in cleaned:
                cleaned["max_results"] = _validate_int_bounds(
                    cleaned["max_results"],
                    "source_configs.gmail.max_results",
                    minimum=_MAX_RESULTS_MIN,
                    maximum=_MAX_RESULTS_MAX,
                )
            if "extra_params" in cleaned:
                cleaned["extra_params"] = _validate_extra_params(
                    cleaned["extra_params"],
                    "source_configs.gmail.extra_params",
                )
            if "track_vanished" in cleaned and not isinstance(cleaned["track_vanished"], bool):
                raise ValueError("'source_configs.gmail.track_vanished' must be a boolean.")
            if "max_refetch_per_poll" in cleaned:
                cleaned["max_refetch_per_poll"] = _validate_int_bounds(
                    cleaned["max_refetch_per_poll"],
                    "source_configs.gmail.max_refetch_per_poll",
                    minimum=1,
                    maximum=MAX_REFETCH_PER_POLL_CAP,
                )
        elif source_name == "googlecalendar":
            if "calendar_id" in cleaned:
                raw_cal = cleaned["calendar_id"]
                if not isinstance(raw_cal, str) or not raw_cal.strip():
                    raise ValueError(
                        "'source_configs.googlecalendar.calendar_id' must be a non-empty string."
                    )
                cleaned["calendar_id"] = raw_cal.strip()
            if "lookahead_hours" in cleaned:
                cleaned["lookahead_hours"] = _validate_int_bounds(
                    cleaned["lookahead_hours"],
                    "source_configs.googlecalendar.lookahead_hours",
                    minimum=_LOOKAHEAD_HOURS_MIN,
                    maximum=_LOOKAHEAD_HOURS_MAX,
                )
            if "max_results" in cleaned:
                cleaned["max_results"] = _validate_int_bounds(
                    cleaned["max_results"],
                    "source_configs.googlecalendar.max_results",
                    minimum=_MAX_RESULTS_MIN,
                    maximum=_MAX_RESULTS_MAX,
                )
            if "single_events" in cleaned and not isinstance(cleaned["single_events"], bool):
                raise ValueError("'source_configs.googlecalendar.single_events' must be a boolean.")
            if "order_by" in cleaned:
                raw_order = cleaned["order_by"]
                if raw_order is not None and not isinstance(raw_order, str):
                    raise ValueError(
                        "'source_configs.googlecalendar.order_by' must be a string or null."
                    )
                cleaned["order_by"] = (
                    raw_order.strip() if isinstance(raw_order, str) and raw_order.strip() else None
                )
            if "extra_params" in cleaned:
                cleaned["extra_params"] = _validate_extra_params(
                    cleaned["extra_params"],
                    "source_configs.googlecalendar.extra_params",
                )
            if "track_vanished" in cleaned and not isinstance(cleaned["track_vanished"], bool):
                raise ValueError(
                    "'source_configs.googlecalendar.track_vanished' must be a boolean."
                )
            if "max_refetch_per_poll" in cleaned:
                cleaned["max_refetch_per_poll"] = _validate_int_bounds(
                    cleaned["max_refetch_per_poll"],
                    "source_configs.googlecalendar.max_refetch_per_poll",
                    minimum=1,
                    maximum=MAX_REFETCH_PER_POLL_CAP,
                )
        elif source_name == "phone_reminders":
            if "max_results" in cleaned:
                cleaned["max_results"] = _validate_int_bounds(
                    cleaned["max_results"],
                    "source_configs.phone_reminders.max_results",
                    minimum=_MAX_RESULTS_MIN,
                    maximum=_MAX_RESULTS_MAX,
                )
            if "wait_seconds" in cleaned:
                cleaned["wait_seconds"] = _validate_int_bounds(
                    cleaned["wait_seconds"],
                    "source_configs.phone_reminders.wait_seconds",
                    minimum=0,
                    maximum=20,
                )
            if "include_undated" in cleaned and not isinstance(cleaned["include_undated"], bool):
                raise ValueError(
                    "'source_configs.phone_reminders.include_undated' must be a boolean."
                )
            if "status" in cleaned:
                raw_status = cleaned["status"]
                if not isinstance(raw_status, str) or raw_status not in {
                    "incomplete",
                    "completed",
                    "all",
                }:
                    raise ValueError(
                        "'source_configs.phone_reminders.status' must be one of: "
                        "incomplete, completed, all."
                    )
        elif source_name == "phone_calendar":
            if "lookahead_hours" in cleaned:
                cleaned["lookahead_hours"] = _validate_int_bounds(
                    cleaned["lookahead_hours"],
                    "source_configs.phone_calendar.lookahead_hours",
                    minimum=_LOOKAHEAD_HOURS_MIN,
                    maximum=PHONE_LOOKAHEAD_HOURS_MAX,
                )
            if "max_results" in cleaned:
                cleaned["max_results"] = _validate_int_bounds(
                    cleaned["max_results"],
                    "source_configs.phone_calendar.max_results",
                    minimum=_MAX_RESULTS_MIN,
                    maximum=_MAX_RESULTS_MAX,
                )
            if "wait_seconds" in cleaned:
                cleaned["wait_seconds"] = _validate_int_bounds(
                    cleaned["wait_seconds"],
                    "source_configs.phone_calendar.wait_seconds",
                    minimum=0,
                    maximum=20,
                )

        validated[source_name] = cleaned

    return validated


def deep_merge_source_configs(
    existing: dict[str, dict[str, Any]],
    incoming: Any,
) -> dict[str, dict[str, Any]]:
    """Deep-merge incoming per-source config dicts onto existing source_configs."""
    if not isinstance(incoming, dict):
        raise ValueError("'source_configs' must be a JSON object.")

    merged: dict[str, dict[str, Any]] = {k: dict(v) for k, v in existing.items()}
    for raw_name, raw_cfg in incoming.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError("Each key in 'source_configs' must be a non-empty source name.")
        source_name = raw_name.strip().lower()
        if not isinstance(raw_cfg, dict):
            raise ValueError(f"'source_configs.{source_name}' must be a JSON object.")
        base = dict(merged.get(source_name, {}))
        for key, value in raw_cfg.items():
            if (
                key == "extra_params"
                and isinstance(value, dict)
                and isinstance(base.get("extra_params"), dict)
            ):
                base["extra_params"] = {**base["extra_params"], **value}
            else:
                base[key] = value
        merged[source_name] = base
    return merged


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
        }
        if kind == "mcp":
            normalized_entry["server"] = server
        validated.append(normalized_entry)

    return validated


def apply_route_update(
    existing: RouteConfig,
    body: dict[str, Any],
    available_types: tuple[str, ...],
    *,
    merge_source_configs: bool = False,
) -> RouteConfig:
    """Validate a partial route update against existing RouteConfig and return updated config."""
    if not isinstance(body, dict):
        raise ValueError("Route update payload must be a JSON object.")

    sources = (
        validate_sources(body["sources"], available_types)
        if "sources" in body
        else existing.sources
    )
    poll_interval_sec = (
        validate_poll_interval(body["poll_interval_sec"])
        if "poll_interval_sec" in body
        else existing.poll_interval_sec
    )
    daily_brief_time = (
        validate_daily_brief_time(body["daily_brief_time"])
        if "daily_brief_time" in body
        else existing.daily_brief_time
    )
    timezone = validate_timezone(body["timezone"]) if "timezone" in body else existing.timezone

    existing_settings = normalize_route_settings(existing.settings)
    nested_settings = body.get("settings")
    if nested_settings is not None and not isinstance(nested_settings, dict):
        raise ValueError("'settings' must be a JSON object.")

    merged_input: dict[str, Any] = {}
    if isinstance(nested_settings, dict):
        merged_input.update(nested_settings)
    for key in (
        "source_configs",
        "custom_sources",
        "quiet_hours",
        "daily_brief_enabled",
        "brief_instructions",
        "triage_enabled",
        "triage_mode",
        "triage_timeout_sec",
        "triage_model",
        "triage_provider",
        "triage_instructions",
        "triage_rules",
        "auto_actions",
        "workspace_dir",
    ):
        if key in body:
            merged_input[key] = body[key]

    if "source_configs" in merged_input:
        raw_sc = merged_input["source_configs"]
        if merge_source_configs:
            allowed_types = {t for t in available_types if t not in _CUSTOM_ONLY_SOURCE_TYPES}
            existing_sc = {
                k: v for k, v in existing_settings["source_configs"].items() if k in allowed_types
            }
            raw_sc = deep_merge_source_configs(existing_sc, raw_sc)
        source_configs = validate_source_configs(raw_sc, available_types)
    else:
        source_configs = existing_settings["source_configs"]

    custom_sources = (
        validate_custom_sources(merged_input["custom_sources"])
        if "custom_sources" in merged_input
        else existing_settings["custom_sources"]
    )
    quiet_hours = (
        validate_quiet_hours(merged_input["quiet_hours"], existing_settings["quiet_hours"])
        if "quiet_hours" in merged_input
        else existing_settings["quiet_hours"]
    )
    daily_brief_enabled = (
        validate_daily_brief_enabled(merged_input["daily_brief_enabled"])
        if "daily_brief_enabled" in merged_input
        else existing_settings["daily_brief_enabled"]
    )
    brief_instructions = (
        validate_brief_instructions(merged_input["brief_instructions"])
        if "brief_instructions" in merged_input
        else existing_settings["brief_instructions"]
    )
    triage_enabled = (
        validate_triage_enabled(merged_input["triage_enabled"])
        if "triage_enabled" in merged_input
        else existing_settings["triage_enabled"]
    )
    triage_mode = (
        validate_triage_mode(merged_input["triage_mode"])
        if "triage_mode" in merged_input
        else existing_settings["triage_mode"]
    )
    triage_timeout_sec = (
        validate_triage_timeout_sec(merged_input["triage_timeout_sec"])
        if "triage_timeout_sec" in merged_input
        else existing_settings["triage_timeout_sec"]
    )
    triage_model = (
        validate_triage_model(merged_input["triage_model"])
        if "triage_model" in merged_input
        else existing_settings["triage_model"]
    )
    triage_provider = (
        validate_triage_provider(merged_input["triage_provider"])
        if "triage_provider" in merged_input
        else existing_settings["triage_provider"]
    )
    triage_instructions = (
        validate_triage_instructions(merged_input["triage_instructions"])
        if "triage_instructions" in merged_input
        else existing_settings["triage_instructions"]
    )
    triage_rules = (
        validate_triage_rules(merged_input["triage_rules"])
        if "triage_rules" in merged_input
        else existing_settings["triage_rules"]
    )
    auto_actions = (
        validate_auto_actions(merged_input["auto_actions"])
        if "auto_actions" in merged_input
        else existing_settings["auto_actions"]
    )
    workspace_dir = (
        validate_workspace_dir(merged_input["workspace_dir"])
        if "workspace_dir" in merged_input
        else existing_settings["workspace_dir"]
    )

    return RouteConfig(
        route_id=existing.route_id,
        session_key=existing.session_key,
        sources=sources,
        poll_interval_sec=poll_interval_sec,
        daily_brief_time=daily_brief_time,
        timezone=timezone,
        settings={
            "source_configs": source_configs,
            "custom_sources": custom_sources,
            "quiet_hours": quiet_hours,
            "daily_brief_enabled": daily_brief_enabled,
            "brief_instructions": brief_instructions,
            "triage_enabled": triage_enabled,
            "triage_mode": triage_mode,
            "triage_timeout_sec": triage_timeout_sec,
            "triage_model": triage_model,
            "triage_provider": triage_provider,
            "triage_instructions": triage_instructions,
            "triage_rules": triage_rules,
            "auto_actions": auto_actions,
            "workspace_dir": workspace_dir,
        },
    )
