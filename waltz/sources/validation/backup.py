"""Portable JSON configuration export, diff preview, and safe import for Waltz routes."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from waltz.kernel.models import RouteConfig, default_route_settings, normalize_route_settings
from waltz.sources.validation.apply import apply_route_update
from waltz.sources.validation.source_configs import (
    HOSTED_CONNECTOR_SOURCES,
    extract_connector_alias,
)

CONFIG_BACKUP_SCHEMA_VERSION = 1
MAX_CONFIG_BACKUP_BYTES = 512 * 1024

_ALLOWED_TOP_LEVEL_KEYS: frozenset[str] = frozenset(
    {"schema_version", "exported_at", "source_route_id", "config"}
)
_ALLOWED_CONFIG_KEYS: frozenset[str] = frozenset(
    {"sources", "poll_interval_sec", "daily_brief_time", "timezone", "settings"}
)
_ALLOWED_SETTINGS_KEYS: frozenset[str] = frozenset(default_route_settings().keys())
_LONG_TEXT_SETTINGS_KEYS: frozenset[str] = frozenset({"brief_instructions", "triage_instructions"})
_STRUCTURED_SETTINGS_KEYS: frozenset[str] = frozenset(
    {"triage_rules", "auto_actions", "custom_sources"}
)


@dataclass(frozen=True)
class ImportPreviewResult:
    """Validated dry-run or apply candidate for a route configuration import."""

    updated: RouteConfig
    has_changes: bool
    diff: dict[str, Any]
    warnings: tuple[dict[str, str], ...]


def export_route_config(route: RouteConfig, *, exported_at: str) -> dict[str, Any]:
    """Serialize portable route configuration into a versioned JSON-ready bundle."""
    return {
        "schema_version": CONFIG_BACKUP_SCHEMA_VERSION,
        "exported_at": exported_at,
        "source_route_id": route.route_id,
        "config": {
            "sources": list(route.sources),
            "poll_interval_sec": route.poll_interval_sec,
            "daily_brief_time": route.daily_brief_time,
            "timezone": route.timezone,
            "settings": copy.deepcopy(normalize_route_settings(route.settings)),
        },
    }


def _validate_bundle_envelope(bundle: Any) -> tuple[dict[str, Any], str | None]:
    if not isinstance(bundle, dict):
        raise ValueError("Config backup bundle must be a JSON object.")

    try:
        encoded_size = len(
            json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Config backup bundle is not valid JSON: {exc}") from exc

    if encoded_size > MAX_CONFIG_BACKUP_BYTES:
        raise ValueError(
            f"Config backup exceeds maximum allowed size of {MAX_CONFIG_BACKUP_BYTES} bytes."
        )

    unknown_top = sorted(str(key) for key in bundle if key not in _ALLOWED_TOP_LEVEL_KEYS)
    if unknown_top:
        raise ValueError(
            f"Unsupported top-level key(s) in config backup: {', '.join(unknown_top)}."
        )

    schema_version = bundle.get("schema_version")
    if (
        isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or schema_version != CONFIG_BACKUP_SCHEMA_VERSION
    ):
        raise ValueError(
            f"Unsupported 'schema_version': {schema_version!r}. "
            f"Expected integer {CONFIG_BACKUP_SCHEMA_VERSION}."
        )

    exported_at = bundle.get("exported_at")
    if exported_at is not None and not isinstance(exported_at, str):
        raise ValueError("'exported_at' must be a string when provided.")

    source_route_id = bundle.get("source_route_id")
    if source_route_id is not None and not isinstance(source_route_id, str):
        raise ValueError("'source_route_id' must be a string when provided.")

    raw_config = bundle.get("config")
    if not isinstance(raw_config, dict):
        raise ValueError("Config backup requires a 'config' JSON object.")

    unknown_cfg = sorted(str(key) for key in raw_config if key not in _ALLOWED_CONFIG_KEYS)
    if unknown_cfg:
        raise ValueError(f"Unsupported key(s) in config backup 'config': {', '.join(unknown_cfg)}.")

    if "settings" in raw_config:
        raw_settings = raw_config["settings"]
        if not isinstance(raw_settings, dict):
            raise ValueError("'config.settings' must be a JSON object.")
        unknown_settings = sorted(
            str(key) for key in raw_settings if key not in _ALLOWED_SETTINGS_KEYS
        )
        if unknown_settings:
            raise ValueError(
                "Unsupported key(s) in config backup 'config.settings': "
                f"{', '.join(unknown_settings)}."
            )

    return raw_config, source_route_id


def _resolve_workspace_dir(
    existing_ws: str,
    resolved_settings: dict[str, Any],
    *,
    apply_workspace_dir: bool,
    warnings: list[dict[str, str]],
) -> None:
    if "workspace_dir" not in resolved_settings:
        return
    raw_ws = resolved_settings["workspace_dir"]
    if not isinstance(raw_ws, str):
        return
    backup_ws = raw_ws.strip()
    if existing_ws and backup_ws != existing_ws and not apply_workspace_dir:
        resolved_settings["workspace_dir"] = existing_ws
        warnings.append(
            {
                "code": "WORKSPACE_DIR_MISMATCH",
                "field": "settings.workspace_dir",
                "message": (
                    f"Preserved local workspace_dir '{existing_ws}' instead of backup value "
                    f"'{backup_ws or '(empty)'}'."
                ),
            }
        )


def _resolve_hosted_connector_aliases(
    existing_source_configs: dict[str, Any],
    resolved_settings: dict[str, Any],
    warnings: list[dict[str, str]],
) -> None:
    if "source_configs" not in resolved_settings:
        return
    raw_sc = resolved_settings["source_configs"]
    if not isinstance(raw_sc, dict):
        raise ValueError("'source_configs' must be a JSON object.")

    resolved_sc = copy.deepcopy(raw_sc)
    key_by_norm: dict[str, str] = {}
    for key in resolved_sc:
        if isinstance(key, str) and key.strip():
            key_by_norm[key.strip().lower()] = key

    for source_name in sorted(HOSTED_CONNECTOR_SOURCES):
        existing_cfg = existing_source_configs.get(source_name)
        pinned_alias = (
            extract_connector_alias(existing_cfg) if isinstance(existing_cfg, dict) else None
        )
        matched_key = key_by_norm.get(source_name)
        backup_entry = resolved_sc.get(matched_key) if matched_key is not None else None

        if pinned_alias is not None:
            if matched_key is None:
                resolved_sc[source_name] = {"connector_alias": pinned_alias}
                warnings.append(
                    {
                        "code": "CONNECTOR_ALIAS_PRESERVED",
                        "field": f"settings.source_configs.{source_name}.connector_alias",
                        "message": (
                            f"Preserved pinned connector_alias '{pinned_alias}' for "
                            f"'{source_name}' (omitted from backup)."
                        ),
                    }
                )
            elif isinstance(backup_entry, dict):
                backup_alias = extract_connector_alias(backup_entry)
                extra_params = backup_entry.get("extra_params")
                legacy_alias: str | None = None
                if isinstance(extra_params, dict) and "connector_alias" in extra_params:
                    raw_legacy = extra_params.pop("connector_alias")
                    if isinstance(raw_legacy, str) and raw_legacy.strip():
                        legacy_alias = raw_legacy.strip()
                backup_entry["connector_alias"] = pinned_alias
                if backup_alias != pinned_alias or (
                    legacy_alias is not None and legacy_alias != pinned_alias
                ):
                    conflicting_alias = (
                        backup_alias
                        if backup_alias and backup_alias != pinned_alias
                        else (legacy_alias or "(none)")
                    )
                    warnings.append(
                        {
                            "code": "CONNECTOR_ALIAS_PRESERVED",
                            "field": f"settings.source_configs.{source_name}.connector_alias",
                            "message": (
                                f"Preserved pinned connector_alias '{pinned_alias}' for "
                                f"'{source_name}' instead of backup value "
                                f"'{conflicting_alias}'."
                            ),
                        }
                    )
        elif isinstance(backup_entry, dict):
            backup_alias = extract_connector_alias(backup_entry)
            if backup_alias is not None:
                warnings.append(
                    {
                        "code": "CONNECTOR_ALIAS_ADOPTED",
                        "field": f"settings.source_configs.{source_name}.connector_alias",
                        "message": (
                            f"Adopted connector_alias '{backup_alias}' for unpinned source "
                            f"'{source_name}'; verify this alias exists in the local profile."
                        ),
                    }
                )

    resolved_settings["source_configs"] = resolved_sc


def _diff_rule_list(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
) -> dict[str, Any]:
    before_map = {
        str(item["id"]): item for item in before if isinstance(item, dict) and "id" in item
    }
    after_map = {str(item["id"]): item for item in after if isinstance(item, dict) and "id" in item}

    added: list[dict[str, str]] = []
    removed: list[dict[str, str]] = []
    modified: list[dict[str, str]] = []
    unchanged_count = 0

    for rule_id, item in after_map.items():
        if rule_id not in before_map:
            added.append({"id": rule_id, "title": str(item.get("title", ""))})
        elif before_map[rule_id] != item:
            modified.append({"id": rule_id, "title": str(item.get("title", ""))})
        else:
            unchanged_count += 1

    for rule_id, item in before_map.items():
        if rule_id not in after_map:
            removed.append({"id": rule_id, "title": str(item.get("title", ""))})

    return {
        "added": added,
        "removed": removed,
        "modified": modified,
        "unchanged_count": unchanged_count,
    }


def _diff_custom_sources(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
) -> dict[str, list[str]]:
    before_map = {
        str(item["name"]): item for item in before if isinstance(item, dict) and "name" in item
    }
    after_map = {
        str(item["name"]): item for item in after if isinstance(item, dict) and "name" in item
    }
    added = [name for name in after_map if name not in before_map]
    removed = [name for name in before_map if name not in after_map]
    modified = [
        name for name in after_map if name in before_map and before_map[name] != after_map[name]
    ]
    return {"added": added, "removed": removed, "modified": modified}


def _compute_route_diff(existing: RouteConfig, updated: RouteConfig) -> dict[str, Any]:
    changed_fields: list[str] = []
    scalar_changes: dict[str, Any] = {}

    existing_sources = list(existing.sources)
    updated_sources = list(updated.sources)
    added_sources = [src for src in updated_sources if src not in existing_sources]
    removed_sources = [src for src in existing_sources if src not in updated_sources]
    if existing_sources != updated_sources:
        changed_fields.append("sources")

    for field_name in ("poll_interval_sec", "daily_brief_time", "timezone"):
        before_val = getattr(existing, field_name)
        after_val = getattr(updated, field_name)
        if before_val != after_val:
            changed_fields.append(field_name)
            scalar_changes[field_name] = {"before": before_val, "after": after_val}

    before_settings = normalize_route_settings(existing.settings)
    after_settings = normalize_route_settings(updated.settings)

    triage_rules_diff = _diff_rule_list(
        before_settings["triage_rules"], after_settings["triage_rules"]
    )
    auto_actions_diff = _diff_rule_list(
        before_settings["auto_actions"], after_settings["auto_actions"]
    )
    custom_sources_diff = _diff_custom_sources(
        before_settings["custom_sources"], after_settings["custom_sources"]
    )

    for key in sorted(_ALLOWED_SETTINGS_KEYS):
        before_val = before_settings[key]
        after_val = after_settings[key]
        if before_val == after_val:
            continue
        qualified = f"settings.{key}"
        changed_fields.append(qualified)
        if key in _STRUCTURED_SETTINGS_KEYS:
            continue
        if key in _LONG_TEXT_SETTINGS_KEYS:
            scalar_changes[qualified] = {
                "changed": True,
                "before_chars": len(before_val) if isinstance(before_val, str) else 0,
                "after_chars": len(after_val) if isinstance(after_val, str) else 0,
            }
        else:
            scalar_changes[qualified] = {"before": before_val, "after": after_val}

    return {
        "changed_fields": changed_fields,
        "sources": {"added": added_sources, "removed": removed_sources},
        "triage_rules": triage_rules_diff,
        "auto_actions": auto_actions_diff,
        "custom_sources": custom_sources_diff,
        "scalar_changes": scalar_changes,
    }


def prepare_route_import(
    existing: RouteConfig,
    bundle: dict[str, Any],
    available_types: tuple[str, ...],
    *,
    apply_workspace_dir: bool = False,
    path_exists: Callable[[str], bool] | None = None,
) -> ImportPreviewResult:
    """Validate, resolve environment-bound fields, and diff a route config backup bundle."""
    raw_config, source_route_id = _validate_bundle_envelope(bundle)
    warnings: list[dict[str, str]] = []

    if (
        isinstance(source_route_id, str)
        and source_route_id.strip()
        and source_route_id.strip() != existing.route_id
    ):
        warnings.append(
            {
                "code": "SOURCE_ROUTE_ID_DIFFERENT",
                "field": "source_route_id",
                "message": (
                    f"Backup was exported from route '{source_route_id.strip()}'; "
                    f"importing into route '{existing.route_id}'."
                ),
            }
        )

    existing_settings = normalize_route_settings(existing.settings)
    resolved_payload = copy.deepcopy(raw_config)
    if "settings" in resolved_payload:
        resolved_settings = resolved_payload["settings"]
        _resolve_workspace_dir(
            existing_settings["workspace_dir"],
            resolved_settings,
            apply_workspace_dir=apply_workspace_dir,
            warnings=warnings,
        )
        _resolve_hosted_connector_aliases(
            existing_settings["source_configs"],
            resolved_settings,
            warnings,
        )

    updated = apply_route_update(
        existing,
        resolved_payload,
        available_types,
        merge_source_configs=False,
    )

    effective_ws = updated.settings["workspace_dir"]
    checker = path_exists if path_exists is not None else (lambda p: Path(p).is_dir())
    if effective_ws and not checker(effective_ws):
        warnings.append(
            {
                "code": "WORKSPACE_DIR_MISSING",
                "field": "settings.workspace_dir",
                "message": f"Effective workspace_dir '{effective_ws}' does not exist on this host.",
            }
        )

    diff = _compute_route_diff(existing, updated)
    has_changes = bool(diff["changed_fields"])
    return ImportPreviewResult(
        updated=updated,
        has_changes=has_changes,
        diff=diff,
        warnings=tuple(warnings),
    )
