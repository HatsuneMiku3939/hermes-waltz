"""Plugin configuration parsers, route normalization, and source spec builders."""

from __future__ import annotations

import json
from typing import Any

from waltz.kernel.models import (
    DEFAULT_TRIAGE_CONTEXT_DETAIL,
    DEFAULT_TRIAGE_MODE,
    DEFAULT_TRIAGE_TIMEOUT_SEC,
    MAX_TRIAGE_TIMEOUT_SEC,
    MIN_TRIAGE_TIMEOUT_SEC,
)
from waltz.sources.validation import validate_triage_context_detail, validate_triage_mode


def _parse_hermes_bin(raw: Any) -> str:
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return "hermes"


def parse_default_triage_mode(raw: Any) -> str:
    try:
        return validate_triage_mode(raw)
    except ValueError:
        return DEFAULT_TRIAGE_MODE


def parse_default_triage_context_detail(raw: Any) -> str:
    try:
        return validate_triage_context_detail(raw)
    except ValueError:
        return DEFAULT_TRIAGE_CONTEXT_DETAIL


def parse_default_triage_timeout_sec(raw: Any) -> int:
    if isinstance(raw, bool) or raw is None:
        return DEFAULT_TRIAGE_TIMEOUT_SEC
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TRIAGE_TIMEOUT_SEC
    return max(MIN_TRIAGE_TIMEOUT_SEC, min(MAX_TRIAGE_TIMEOUT_SEC, value))


_DEFAULT_MAX_CONCURRENT_ROUTES = 4
_MIN_MAX_CONCURRENT_ROUTES = 1
_MAX_MAX_CONCURRENT_ROUTES = 16
_DEFAULT_RETENTION_DAYS = 30
PRUNE_INTERVAL_SEC = 3600.0


def _parse_max_concurrent_routes(raw: Any) -> int:
    if isinstance(raw, bool) or raw is None:
        return _DEFAULT_MAX_CONCURRENT_ROUTES
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return _DEFAULT_MAX_CONCURRENT_ROUTES
    return max(_MIN_MAX_CONCURRENT_ROUTES, min(_MAX_MAX_CONCURRENT_ROUTES, value))


def _parse_retention_days(raw: Any) -> int:
    if isinstance(raw, bool) or raw is None:
        return _DEFAULT_RETENTION_DAYS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return _DEFAULT_RETENTION_DAYS
    return max(0, value)


def _normalize_routes_config(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, dict[str, Any]] = {}
    for route_id, entry in raw.items():
        if isinstance(route_id, str) and route_id.strip() and isinstance(entry, dict):
            normalized[route_id.strip()] = dict(entry)
    return normalized


def build_source_specs(
    sources: list[Any] | tuple[str, ...],
    source_configs: dict[str, Any] | None = None,
) -> list[Any]:
    configs = source_configs if isinstance(source_configs, dict) else {}
    specs: list[Any] = []
    for entry in sources:
        if isinstance(entry, str):
            src_name = entry.strip().lower()
            cfg = configs.get(src_name)
            if isinstance(cfg, dict) and cfg:
                specs.append({**cfg, "type": src_name})
            else:
                specs.append(entry)
        elif isinstance(entry, dict):
            specs.append(dict(entry))
        else:
            specs.append(entry)
    return specs


def _source_config_signature(
    sources: tuple[str, ...],
    source_configs: dict[str, Any] | None,
    custom_sources: list[dict[str, Any]] | None = None,
    *,
    max_snippet_length: int | None = None,
) -> tuple[tuple[str, ...], str, str, int | None]:
    normalized_configs = source_configs if isinstance(source_configs, dict) else {}
    normalized_custom = custom_sources if isinstance(custom_sources, list) else []
    return (
        tuple(sources),
        json.dumps(normalized_configs, sort_keys=True, default=str),
        json.dumps(normalized_custom, sort_keys=True, default=str),
        max_snippet_length,
    )
