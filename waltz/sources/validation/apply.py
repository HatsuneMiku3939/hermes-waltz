"""Apply validated partial route updates onto an existing RouteConfig."""

from __future__ import annotations

from typing import Any

from waltz.kernel.models import RouteConfig, normalize_route_settings
from waltz.sources.validation.custom_sources import validate_custom_sources
from waltz.sources.validation.route_settings import (
    CUSTOM_ONLY_SOURCE_TYPES,
    validate_brief_instructions,
    validate_daily_brief_enabled,
    validate_daily_brief_time,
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
from waltz.sources.validation.rules import validate_auto_actions, validate_triage_rules
from waltz.sources.validation.source_configs import (
    check_hosted_connector_bindings,
    deep_merge_source_configs,
    validate_source_configs,
)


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
        "triage_context_detail",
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
            allowed_types = {t for t in available_types if t not in CUSTOM_ONLY_SOURCE_TYPES}
            existing_sc = {
                k: v for k, v in existing_settings["source_configs"].items() if k in allowed_types
            }
            raw_sc = deep_merge_source_configs(existing_sc, raw_sc)
        source_configs = validate_source_configs(raw_sc, available_types)
        check_hosted_connector_bindings(existing_settings["source_configs"], source_configs)
    else:
        source_configs = existing_settings["source_configs"]

    if "notion" in sources:
        notion_cfg = source_configs.get("notion")
        notion_dbs = notion_cfg.get("database_ids") if isinstance(notion_cfg, dict) else None
        if not isinstance(notion_dbs, list) or not notion_dbs:
            raise ValueError(
                "Enabling 'notion' requires a non-empty 'source_configs.notion.database_ids' list."
            )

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
    triage_context_detail = (
        validate_triage_context_detail(merged_input["triage_context_detail"])
        if "triage_context_detail" in merged_input
        else existing_settings["triage_context_detail"]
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
            "triage_context_detail": triage_context_detail,
            "triage_timeout_sec": triage_timeout_sec,
            "triage_model": triage_model,
            "triage_provider": triage_provider,
            "triage_instructions": triage_instructions,
            "triage_rules": triage_rules,
            "auto_actions": auto_actions,
            "workspace_dir": workspace_dir,
        },
    )
