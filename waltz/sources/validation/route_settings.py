"""Route-level schedule, timezone, quiet hours, brief, triage, and workspace validation."""

from __future__ import annotations

import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from waltz.kernel.models import (
    DEFAULT_BRIEF_INSTRUCTIONS,
    DEFAULT_TRIAGE_INSTRUCTIONS,
    MAX_INSTRUCTIONS_LEN,
    MAX_TRIAGE_MODEL_LEN,
    MAX_TRIAGE_PROVIDER_LEN,
    MAX_TRIAGE_TIMEOUT_SEC,
    MAX_WORKSPACE_DIR_LEN,
    MIN_TRIAGE_TIMEOUT_SEC,
    VALID_TRIAGE_CONTEXT_DETAILS,
    VALID_TRIAGE_MODES,
)

CUSTOM_ONLY_SOURCE_TYPES: frozenset[str] = frozenset({"connector", "mcp", "plugin"})

_HHMM_RE = re.compile(r"^(\d{2}):(\d{2})$")


def validate_sources(raw_sources: Any, available_types: tuple[str, ...]) -> tuple[str, ...]:
    """Validate and deduplicate a list of built-in/registered source names."""
    if not isinstance(raw_sources, list):
        raise ValueError("'sources' must be a list of source type names.")
    allowed_types = tuple(t for t in available_types if t not in CUSTOM_ONLY_SOURCE_TYPES)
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


def validate_int_bounds(raw: Any, field_name: str, *, minimum: int, maximum: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"'{field_name}' must be an integer between {minimum} and {maximum}.")
    if raw < minimum or raw > maximum:
        raise ValueError(f"'{field_name}' must be between {minimum} and {maximum}.")
    return raw


def validate_extra_params(raw: Any, field_name: str) -> dict[str, Any]:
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


def validate_triage_context_detail(raw: Any) -> str:
    """Validate triage_context_detail ('low', 'medium', or 'high')."""
    allowed = ", ".join(VALID_TRIAGE_CONTEXT_DETAILS)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"'triage_context_detail' must be one of: {allowed}.")
    normalized = raw.strip().lower()
    if normalized not in VALID_TRIAGE_CONTEXT_DETAILS:
        raise ValueError(f"Invalid 'triage_context_detail': {raw!r}. Must be one of: {allowed}.")
    return normalized


def validate_triage_timeout_sec(raw_timeout: Any) -> int:
    """Validate triage_timeout_sec (integer between MIN_TRIAGE_TIMEOUT_SEC and MAX_TRIAGE_TIMEOUT_SEC)."""
    return validate_int_bounds(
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
    """Validate optional workspace_dir path string (trimmed, bounded, CLI-safe)."""
    return _validate_triage_cli_value(
        raw_workspace_dir,
        "workspace_dir",
        max_len=MAX_WORKSPACE_DIR_LEN,
    )
