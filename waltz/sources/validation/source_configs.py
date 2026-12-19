"""Built-in source configuration validation and deep-merge helpers."""

from __future__ import annotations

from typing import Any

from waltz.kernel.models import MAX_REFETCH_PER_POLL_CAP
from waltz.sources.phone import PHONE_LOOKAHEAD_HOURS_MAX
from waltz.sources.validation.route_settings import (
    _CUSTOM_ONLY_SOURCE_TYPES,
    _validate_extra_params,
    _validate_int_bounds,
)

_MAX_RESULTS_MIN = 1
_MAX_RESULTS_MAX = 100
_LOOKAHEAD_HOURS_MIN = 1
_LOOKAHEAD_HOURS_MAX = 720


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
