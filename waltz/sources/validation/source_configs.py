"""Built-in source configuration validation and deep-merge helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from waltz.kernel.models import MAX_REFETCH_PER_POLL_CAP
from waltz.sources.notion import VALID_NOTION_SORT_TIMESTAMPS, normalize_notion_database_id
from waltz.sources.phone import PHONE_LOOKAHEAD_HOURS_MAX
from waltz.sources.validation.route_settings import (
    CUSTOM_ONLY_SOURCE_TYPES,
    validate_extra_params,
    validate_int_bounds,
)
from waltz.sources.validation.rules import validate_lifecycle_map

_MAX_RESULTS_MIN = 1
_MAX_RESULTS_MAX = 100
_LOOKAHEAD_HOURS_MIN = 1
_LOOKAHEAD_HOURS_MAX = 720
_DUE_LOOKAHEAD_DAYS_MIN = 1
_DUE_LOOKAHEAD_DAYS_MAX = 365
_TASKLIST_FILTER_MAX_ITEMS = 50
_LINEAR_ID_MAX_LEN = 128
_NOTION_MAX_DATABASE_IDS = 10
_NOTION_PROPERTY_MAX_LEN = 128
_PHONE_WAIT_SECONDS_MIN = 0
_PHONE_WAIT_SECONDS_MAX = 20
_PHONE_REMINDER_STATUSES = frozenset({"incomplete", "completed", "all"})


def _validate_optional_int(
    cleaned: dict[str, Any],
    source_name: str,
    key: str,
    *,
    minimum: int,
    maximum: int,
) -> None:
    if key in cleaned:
        cleaned[key] = validate_int_bounds(
            cleaned[key],
            f"source_configs.{source_name}.{key}",
            minimum=minimum,
            maximum=maximum,
        )


def _validate_optional_bool(cleaned: dict[str, Any], source_name: str, key: str) -> None:
    if key in cleaned and not isinstance(cleaned[key], bool):
        raise ValueError(f"'source_configs.{source_name}.{key}' must be a boolean.")


def _validate_optional_extra_params(cleaned: dict[str, Any], source_name: str) -> None:
    if "extra_params" in cleaned:
        cleaned["extra_params"] = validate_extra_params(
            cleaned["extra_params"],
            f"source_configs.{source_name}.extra_params",
        )


HOSTED_CONNECTOR_SOURCES: frozenset[str] = frozenset(
    {"gmail", "googlecalendar", "googletasks", "linear", "notion"}
)


def extract_connector_alias(cfg: Mapping[str, Any]) -> str | None:
    """Return trimmed connector_alias from top-level config or legacy extra_params."""
    raw = cfg.get("connector_alias")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    extra = cfg.get("extra_params")
    if isinstance(extra, Mapping):
        legacy = extra.get("connector_alias")
        if isinstance(legacy, str) and legacy.strip():
            return legacy.strip()
    return None


def check_hosted_connector_bindings(previous: dict[str, Any], updated: dict[str, Any]) -> None:
    """Stored item IDs belong to a route and source, not to an account."""
    for name in HOSTED_CONNECTOR_SOURCES:
        prev_cfg = previous.get(name)
        prev_alias = extract_connector_alias(prev_cfg) if isinstance(prev_cfg, Mapping) else None
        if prev_alias is not None:
            new_cfg = updated.get(name)
            new_alias = extract_connector_alias(new_cfg) if isinstance(new_cfg, Mapping) else None
            if new_alias != prev_alias:
                raise ValueError(f"{name}: use a new route to change or remove connector_alias.")


def _validate_common_source_fields(cleaned: dict[str, Any], source_name: str) -> None:
    _validate_optional_int(
        cleaned, source_name, "max_results", minimum=_MAX_RESULTS_MIN, maximum=_MAX_RESULTS_MAX
    )
    _validate_optional_extra_params(cleaned, source_name)
    if source_name in HOSTED_CONNECTOR_SOURCES:
        has_top = "connector_alias" in cleaned
        params = cleaned.get("extra_params")
        has_legacy = isinstance(params, dict) and "connector_alias" in params
        top_alias: str | None = None
        if has_top:
            raw_top = cleaned["connector_alias"]
            if not isinstance(raw_top, str) or not raw_top.strip():
                raise ValueError(f"{source_name}: connector_alias must be a non-empty string.")
            top_alias = raw_top.strip()
        legacy_alias: str | None = None
        if has_legacy and isinstance(params, dict):
            raw_legacy = params["connector_alias"]
            if not isinstance(raw_legacy, str) or not raw_legacy.strip():
                raise ValueError(f"{source_name}: connector_alias must be a non-empty string.")
            legacy_alias = raw_legacy.strip()
        if top_alias is not None and legacy_alias is not None and top_alias != legacy_alias:
            raise ValueError(
                f"{source_name}: conflicting connector_alias values between "
                "top-level config and extra_params."
            )
        resolved_alias = top_alias if top_alias is not None else legacy_alias
        if resolved_alias is not None:
            if cleaned.get("name", source_name) != source_name:
                raise ValueError(
                    f"{source_name}: account selection requires the built-in source name."
                )
            cleaned["connector_alias"] = resolved_alias
            if has_legacy and isinstance(params, dict):
                params.pop("connector_alias", None)
    _validate_optional_bool(cleaned, source_name, "track_vanished")
    _validate_optional_int(
        cleaned,
        source_name,
        "max_refetch_per_poll",
        minimum=1,
        maximum=MAX_REFETCH_PER_POLL_CAP,
    )


def _validate_gmail_config(cleaned: dict[str, Any]) -> None:
    if "query" in cleaned:
        raw_query = cleaned["query"]
        if raw_query is not None and not isinstance(raw_query, str):
            raise ValueError("'source_configs.gmail.query' must be a string or null.")
    _validate_common_source_fields(cleaned, "gmail")


def _validate_googlecalendar_config(cleaned: dict[str, Any]) -> None:
    if "calendar_id" in cleaned:
        raw_cal = cleaned["calendar_id"]
        if not isinstance(raw_cal, str) or not raw_cal.strip():
            raise ValueError(
                "'source_configs.googlecalendar.calendar_id' must be a non-empty string."
            )
        cleaned["calendar_id"] = raw_cal.strip()
    _validate_optional_int(
        cleaned,
        "googlecalendar",
        "lookahead_hours",
        minimum=_LOOKAHEAD_HOURS_MIN,
        maximum=_LOOKAHEAD_HOURS_MAX,
    )
    _validate_optional_bool(cleaned, "googlecalendar", "single_events")
    if "order_by" in cleaned:
        raw_order = cleaned["order_by"]
        if raw_order is not None and not isinstance(raw_order, str):
            raise ValueError("'source_configs.googlecalendar.order_by' must be a string or null.")
        cleaned["order_by"] = (
            raw_order.strip() if isinstance(raw_order, str) and raw_order.strip() else None
        )
    _validate_common_source_fields(cleaned, "googlecalendar")


def _validate_googletasks_config(cleaned: dict[str, Any]) -> None:
    _validate_optional_bool(cleaned, "googletasks", "show_completed")
    _validate_optional_bool(cleaned, "googletasks", "show_assigned")
    if "due_lookahead_days" in cleaned:
        raw_days = cleaned["due_lookahead_days"]
        if raw_days is not None:
            cleaned["due_lookahead_days"] = validate_int_bounds(
                raw_days,
                "source_configs.googletasks.due_lookahead_days",
                minimum=_DUE_LOOKAHEAD_DAYS_MIN,
                maximum=_DUE_LOOKAHEAD_DAYS_MAX,
            )
    if "tasklist_filter" in cleaned:
        raw_filter = cleaned["tasklist_filter"]
        if not isinstance(raw_filter, list):
            raise ValueError("'source_configs.googletasks.tasklist_filter' must be a list.")
        normalized: list[str] = []
        seen: set[str] = set()
        for entry in raw_filter:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError(
                    "Each entry in 'source_configs.googletasks.tasklist_filter' "
                    "must be a non-empty string."
                )
            trimmed = entry.strip()
            key = trimmed.lower()
            if key not in seen:
                seen.add(key)
                normalized.append(trimmed)
        if len(normalized) > _TASKLIST_FILTER_MAX_ITEMS:
            raise ValueError(
                "'source_configs.googletasks.tasklist_filter' cannot exceed "
                f"{_TASKLIST_FILTER_MAX_ITEMS} entries."
            )
        cleaned["tasklist_filter"] = normalized
    _validate_common_source_fields(cleaned, "googletasks")


def _validate_linear_config(cleaned: dict[str, Any]) -> None:
    for field in ("assignee_id", "project_id"):
        if field in cleaned:
            raw_val = cleaned[field]
            if not isinstance(raw_val, str):
                raise ValueError(f"'source_configs.linear.{field}' must be a string.")
            trimmed = raw_val.strip()
            if len(trimmed) > _LINEAR_ID_MAX_LEN:
                raise ValueError(
                    f"'source_configs.linear.{field}' cannot exceed {_LINEAR_ID_MAX_LEN} characters."
                )
            cleaned[field] = trimmed
    _validate_optional_bool(cleaned, "linear", "exclude_completed")
    _validate_common_source_fields(cleaned, "linear")


def _validate_notion_config(cleaned: dict[str, Any]) -> None:
    if "database_ids" in cleaned:
        raw_dbs = cleaned["database_ids"]
        if not isinstance(raw_dbs, list):
            raise ValueError("'source_configs.notion.database_ids' must be a list.")
        normalized: list[str] = []
        seen: set[str] = set()
        for entry in raw_dbs:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError(
                    "Each entry in 'source_configs.notion.database_ids' "
                    "must be a non-empty UUID or Notion URL."
                )
            norm = normalize_notion_database_id(entry)
            if norm not in seen:
                seen.add(norm)
                normalized.append(norm)
        if not normalized:
            raise ValueError(
                "'source_configs.notion.database_ids' must contain at least one database ID."
            )
        if len(normalized) > _NOTION_MAX_DATABASE_IDS:
            raise ValueError(
                "'source_configs.notion.database_ids' cannot exceed "
                f"{_NOTION_MAX_DATABASE_IDS} entries."
            )
        cleaned["database_ids"] = normalized
    if "filter" in cleaned:
        raw_filter = cleaned["filter"]
        if raw_filter is not None and not isinstance(raw_filter, dict):
            raise ValueError("'source_configs.notion.filter' must be a JSON object or null.")
    if "sort_timestamp" in cleaned:
        raw_sort = cleaned["sort_timestamp"]
        if not isinstance(raw_sort, str) or raw_sort not in VALID_NOTION_SORT_TIMESTAMPS:
            raise ValueError(
                "'source_configs.notion.sort_timestamp' must be 'last_edited_time' or "
                "'created_time'."
            )
    for field in ("title_property", "status_property", "due_property"):
        if field in cleaned:
            raw_prop = cleaned[field]
            if not isinstance(raw_prop, str):
                raise ValueError(f"'source_configs.notion.{field}' must be a string.")
            trimmed = raw_prop.strip()
            if len(trimmed) > _NOTION_PROPERTY_MAX_LEN:
                raise ValueError(
                    f"'source_configs.notion.{field}' cannot exceed "
                    f"{_NOTION_PROPERTY_MAX_LEN} characters."
                )
            cleaned[field] = trimmed
    if "lifecycle_map" in cleaned:
        cleaned["lifecycle_map"] = validate_lifecycle_map(
            cleaned["lifecycle_map"],
            "source_configs.notion.lifecycle_map",
        )
    _validate_common_source_fields(cleaned, "notion")


def _validate_phone_reminders_config(cleaned: dict[str, Any]) -> None:
    _validate_optional_int(
        cleaned,
        "phone_reminders",
        "max_results",
        minimum=_MAX_RESULTS_MIN,
        maximum=_MAX_RESULTS_MAX,
    )
    _validate_optional_int(
        cleaned,
        "phone_reminders",
        "wait_seconds",
        minimum=_PHONE_WAIT_SECONDS_MIN,
        maximum=_PHONE_WAIT_SECONDS_MAX,
    )
    _validate_optional_bool(cleaned, "phone_reminders", "include_undated")
    if "status" in cleaned:
        raw_status = cleaned["status"]
        if not isinstance(raw_status, str) or raw_status not in _PHONE_REMINDER_STATUSES:
            raise ValueError(
                "'source_configs.phone_reminders.status' must be one of: "
                "incomplete, completed, all."
            )


def _validate_phone_calendar_config(cleaned: dict[str, Any]) -> None:
    _validate_optional_int(
        cleaned,
        "phone_calendar",
        "lookahead_hours",
        minimum=_LOOKAHEAD_HOURS_MIN,
        maximum=PHONE_LOOKAHEAD_HOURS_MAX,
    )
    _validate_optional_int(
        cleaned,
        "phone_calendar",
        "max_results",
        minimum=_MAX_RESULTS_MIN,
        maximum=_MAX_RESULTS_MAX,
    )
    _validate_optional_int(
        cleaned,
        "phone_calendar",
        "wait_seconds",
        minimum=_PHONE_WAIT_SECONDS_MIN,
        maximum=_PHONE_WAIT_SECONDS_MAX,
    )


_SOURCE_CONFIG_VALIDATORS: dict[str, Callable[[dict[str, Any]], None]] = {
    "gmail": _validate_gmail_config,
    "googlecalendar": _validate_googlecalendar_config,
    "googletasks": _validate_googletasks_config,
    "linear": _validate_linear_config,
    "notion": _validate_notion_config,
    "phone_reminders": _validate_phone_reminders_config,
    "phone_calendar": _validate_phone_calendar_config,
}


def validate_source_configs(
    raw_configs: Any,
    available_types: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    """Validate per-source configuration dicts including extra_params and calendar defaults."""
    if not isinstance(raw_configs, dict):
        raise ValueError("'source_configs' must be a JSON object.")
    allowed_types = tuple(t for t in available_types if t not in CUSTOM_ONLY_SOURCE_TYPES)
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
        if "max_snippet_length" in raw_cfg:
            raise ValueError(
                f"'source_configs.{source_name}.max_snippet_length' is not supported; "
                "configure route-level 'triage_context_detail' instead."
            )

        cleaned: dict[str, Any] = dict(raw_cfg)
        validator = _SOURCE_CONFIG_VALIDATORS.get(source_name)
        if validator is not None:
            validator(cleaned)
        validated[source_name] = cleaned

    return validated


def _normalize_hosted_connector_alias_for_merge(
    base: dict[str, Any],
    raw_cfg: dict[str, Any],
) -> None:
    """Promote or clear legacy extra_params.connector_alias before merging a hosted source."""
    clearing_legacy_only = (
        "connector_alias" not in base
        and "connector_alias" not in raw_cfg
        and "extra_params" in raw_cfg
        and raw_cfg["extra_params"] is None
    )
    if (
        not clearing_legacy_only
        and isinstance(base.get("extra_params"), dict)
        and "connector_alias" in base["extra_params"]
    ):
        base_extra = dict(base["extra_params"])
        legacy_alias = base_extra.pop("connector_alias")
        base["extra_params"] = base_extra
        if "connector_alias" not in base:
            base["connector_alias"] = legacy_alias
    incoming_extra = raw_cfg.get("extra_params")
    if (
        "connector_alias" not in raw_cfg
        and isinstance(incoming_extra, dict)
        and "connector_alias" in incoming_extra
    ):
        base.pop("connector_alias", None)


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
        if source_name in HOSTED_CONNECTOR_SOURCES:
            _normalize_hosted_connector_alias_for_merge(base, raw_cfg)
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
