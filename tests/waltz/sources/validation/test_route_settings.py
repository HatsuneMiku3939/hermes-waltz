"""Unit tests for waltz.sources.validation.route_settings."""

from __future__ import annotations

import pytest

from waltz.kernel.models import (
    DEFAULT_BRIEF_INSTRUCTIONS,
    DEFAULT_TRIAGE_INSTRUCTIONS,
    MAX_INSTRUCTIONS_LEN,
    MAX_TRIAGE_MODEL_LEN,
    MAX_TRIAGE_TIMEOUT_SEC,
    MAX_WORKSPACE_DIR_LEN,
    MIN_TRIAGE_TIMEOUT_SEC,
)
from waltz.sources.validation.route_settings import (
    validate_brief_instructions,
    validate_daily_brief_enabled,
    validate_daily_brief_time,
    validate_hhmm,
    validate_poll_interval,
    validate_quiet_hours,
    validate_sources,
    validate_timezone,
    validate_triage_context_detail,
    validate_triage_enabled,
    validate_triage_instructions,
    validate_triage_mode,
    validate_triage_model,
    validate_triage_provider,
    validate_triage_timeout_sec,
    validate_workspace_dir,
)


def test_validate_sources_normalizes_deduplicates_and_excludes_custom_types() -> None:
    available = ("gmail", "googlecalendar", "connector", "mcp", "plugin")
    assert validate_sources([" Gmail ", "gmail", "GOOGLECALENDAR"], available) == (
        "gmail",
        "googlecalendar",
    )
    with pytest.raises(ValueError, match="Unknown source type"):
        validate_sources(["mcp"], available)
    with pytest.raises(ValueError, match="must be a list"):
        validate_sources("gmail", available)
    with pytest.raises(ValueError, match="non-empty string"):
        validate_sources(["  "], available)


def test_validate_poll_interval_and_hhmm_and_daily_brief_time() -> None:
    assert validate_poll_interval(0) == 0
    assert validate_poll_interval(300) == 300
    with pytest.raises(ValueError, match="non-negative integer"):
        validate_poll_interval(True)
    with pytest.raises(ValueError, match=">= 0"):
        validate_poll_interval(-1)

    assert validate_hhmm(" 08:30 ", "daily_brief_time") == "08:30"
    with pytest.raises(ValueError, match="Invalid HH:MM"):
        validate_hhmm("8:30", "daily_brief_time")
    with pytest.raises(ValueError, match="Out-of-range HH:MM"):
        validate_hhmm("24:00", "daily_brief_time")

    assert validate_daily_brief_time(None) is None
    assert validate_daily_brief_time("   ") is None
    assert validate_daily_brief_time("07:15") == "07:15"
    with pytest.raises(ValueError, match="HH:MM format or null"):
        validate_daily_brief_time(715)


def test_validate_timezone_and_quiet_hours() -> None:
    assert validate_timezone(" Asia/Seoul ") == "Asia/Seoul"
    with pytest.raises(ValueError, match="Invalid IANA timezone"):
        validate_timezone("Mars/Olympus")
    with pytest.raises(ValueError, match="non-empty IANA timezone"):
        validate_timezone("")

    existing = {"enabled": True, "start": "22:00", "end": "06:30"}
    assert validate_quiet_hours({"start": "23:30"}, existing) == {
        "enabled": True,
        "start": "23:30",
        "end": "06:30",
    }
    with pytest.raises(ValueError, match="JSON object"):
        validate_quiet_hours([], existing)
    with pytest.raises(ValueError, match="boolean"):
        validate_quiet_hours({"enabled": "yes"}, existing)


def test_validate_triage_and_brief_settings_and_cli_safety() -> None:
    assert validate_daily_brief_enabled(True) is True
    with pytest.raises(ValueError, match="boolean"):
        validate_daily_brief_enabled(1)

    assert validate_triage_enabled(False) is False
    with pytest.raises(ValueError, match="boolean"):
        validate_triage_enabled("false")

    assert validate_triage_mode(" LIGHT ") == "light"
    with pytest.raises(ValueError, match="Invalid 'triage_mode'"):
        validate_triage_mode("turbo")

    assert validate_triage_context_detail("low") == "low"
    assert validate_triage_context_detail(" MEDIUM ") == "medium"
    assert validate_triage_context_detail("HIGH") == "high"
    for bad_detail in ("", "  ", "ultra", None, 42, True):
        with pytest.raises(ValueError, match="triage_context_detail"):
            validate_triage_context_detail(bad_detail)

    assert validate_triage_timeout_sec(MIN_TRIAGE_TIMEOUT_SEC) == MIN_TRIAGE_TIMEOUT_SEC
    assert validate_triage_timeout_sec(MAX_TRIAGE_TIMEOUT_SEC) == MAX_TRIAGE_TIMEOUT_SEC
    with pytest.raises(ValueError, match="between"):
        validate_triage_timeout_sec(MIN_TRIAGE_TIMEOUT_SEC - 1)
    with pytest.raises(ValueError, match="integer"):
        validate_triage_timeout_sec(True)

    assert validate_triage_model(None) == ""
    assert validate_triage_model(" gemini-2.5-flash ") == "gemini-2.5-flash"
    assert validate_triage_provider(" openrouter ") == "openrouter"
    with pytest.raises(ValueError, match="start with '-'"):
        validate_triage_model("--exec=bad")
    with pytest.raises(ValueError, match="control characters"):
        validate_triage_provider("openai\n--flag")
    with pytest.raises(ValueError, match="at most"):
        validate_triage_model("m" * (MAX_TRIAGE_MODEL_LEN + 1))

    assert validate_brief_instructions(None) == DEFAULT_BRIEF_INSTRUCTIONS
    assert validate_brief_instructions("") == ""
    with pytest.raises(ValueError, match="at most"):
        validate_brief_instructions("x" * (MAX_INSTRUCTIONS_LEN + 1))

    assert validate_triage_instructions(None) == DEFAULT_TRIAGE_INSTRUCTIONS
    assert validate_triage_instructions("") == ""
    with pytest.raises(ValueError, match="must be a string"):
        validate_triage_instructions(123)


def test_validate_workspace_dir() -> None:
    assert validate_workspace_dir(None) == ""
    assert validate_workspace_dir("  /srv/work  ") == "/srv/work"
    assert validate_workspace_dir("   ") == ""
    with pytest.raises(ValueError, match="must be a string"):
        validate_workspace_dir(123)
    with pytest.raises(ValueError, match="at most"):
        validate_workspace_dir("a" * (MAX_WORKSPACE_DIR_LEN + 1))
    with pytest.raises(ValueError, match="start with '-'"):
        validate_workspace_dir("--yolo")
    with pytest.raises(ValueError, match="start with '-'"):
        validate_workspace_dir("  -p work")
    for bad in (
        "/srv/work\n--yolo",
        "/srv/work\r",
        "/srv/work\x00",
        "/srv/work\x1f",
        "/srv/work\x7f",
    ):
        with pytest.raises(ValueError, match="control characters"):
            validate_workspace_dir(bad)
