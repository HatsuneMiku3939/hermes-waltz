"""Shared pagination, vanished-item refetch, and envelope-unwrapping helpers for connectors."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from waltz.kernel.models import InboxItem, RefetchResult
from waltz.sources.connector_port import (
    ConnectorPort,
    enforce_readonly_allowlist,
    extract_connector_error,
    is_not_found_connector_error,
)


def extract_data_envelope(response: Any) -> Any:
    """Unwrap hosted connector response.data or top-level data envelopes."""
    if not isinstance(response, dict):
        return None
    inner = response.get("response")
    if isinstance(inner, dict) and "data" in inner:
        return inner.get("data")
    if "data" in response:
        return response.get("data")
    return response


def unwrap_single_item_envelope(
    response: Any,
    *,
    envelope_key: str,
    id_keys: tuple[str, ...] = ("id",),
) -> dict[str, Any] | None:
    """Extract a single item dict from hosted connector single-item response envelopes."""
    if not isinstance(response, dict):
        return None
    candidates: list[Any] = []
    inner = response.get("response")
    if isinstance(inner, dict):
        inner_data = inner.get("data")
        if isinstance(inner_data, dict):
            if isinstance(inner_data.get(envelope_key), dict):
                candidates.append(inner_data[envelope_key])
            candidates.append(inner_data)
    top_data = response.get("data")
    if isinstance(top_data, dict):
        if isinstance(top_data.get(envelope_key), dict):
            candidates.append(top_data[envelope_key])
        candidates.append(top_data)
    if isinstance(response.get(envelope_key), dict):
        candidates.append(response[envelope_key])
    candidates.append(response)

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        if any(str(candidate.get(key) or "").strip() for key in id_keys):
            return candidate
    return None


def poll_paginated_connector(
    *,
    connector: ConnectorPort,
    tool: str,
    base_arguments: dict[str, Any],
    call_id_prefix: str,
    page_token_param: str,
    items_key: str,
    extract_raw_id: Callable[[dict[str, Any]], str],
    normalize_raw: Callable[[dict[str, Any]], InboxItem | None],
    max_pages: int,
    effective_cap: int,
    now_ts: int,
) -> tuple[list[InboxItem], str | None, bool]:
    """Poll a paginated read-only connector tool with cycle detection and cap tracking."""
    denied = enforce_readonly_allowlist(tool)
    if denied is not None:
        return [], extract_connector_error(denied), False

    inbox_items: list[InboxItem] = []
    seen_ids: set[str] = set()
    seen_tokens: set[str] = set()
    page_token = ""
    truncated = False

    for page_index in range(max_pages):
        arguments = dict(base_arguments)
        if page_token:
            arguments[page_token_param] = page_token
        call_id = (
            f"{call_id_prefix}-{now_ts}"
            if page_index == 0
            else f"{call_id_prefix}-{now_ts}-p{page_index + 1}"
        )

        try:
            response = connector.call_readonly(tool, arguments, call_id)
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            if page_index > 0:
                return inbox_items, err_msg, True
            return [], err_msg, False

        error = extract_connector_error(response)
        if error is not None:
            if page_index > 0:
                return inbox_items, error, True
            return [], error, False

        data = response.get("response", {}).get("data", {})
        raw_items = data.get(items_key, []) if isinstance(data, dict) else []
        if not isinstance(raw_items, list):
            err_msg = f"INVALID_RESPONSE: {items_key} is not a list"
            if page_index > 0:
                return inbox_items, err_msg, True
            return [], err_msg, False

        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            item_id = extract_raw_id(raw)
            if not item_id or item_id in seen_ids:
                continue
            if len(inbox_items) >= effective_cap:
                truncated = True
                break
            seen_ids.add(item_id)
            item = normalize_raw(raw)
            if item is not None:
                inbox_items.append(item)

        if truncated:
            break

        raw_next_token = (
            (data.get("nextPageToken") or data.get("next_page_token"))
            if isinstance(data, dict)
            else None
        )
        next_token = raw_next_token.strip() if isinstance(raw_next_token, str) else ""
        if not next_token or next_token in seen_tokens:
            break
        if len(inbox_items) >= effective_cap or page_index + 1 >= max_pages:
            truncated = True
            break

        seen_tokens.add(next_token)
        page_token = next_token

    return inbox_items, None, truncated


def resolve_connector_alias(
    connector_alias: str | None,
    extra_params: dict[str, Any] | None,
) -> tuple[str | None, dict[str, Any]]:
    """Resolve a trimmed connector alias and return a shallow list-only extra_params copy."""
    cleaned_extra: dict[str, Any] = dict(extra_params) if extra_params else {}
    legacy_alias = cleaned_extra.pop("connector_alias", None)
    if isinstance(connector_alias, str) and connector_alias.strip():
        return connector_alias.strip(), cleaned_extra
    if isinstance(legacy_alias, str) and legacy_alias.strip():
        return legacy_alias.strip(), cleaned_extra
    return None, cleaned_extra


def refetch_connector_items(
    *,
    connector: ConnectorPort,
    tool: str,
    item_ids: list[str],
    call_id_prefix: str,
    build_arguments: Callable[[str], dict[str, Any]],
    extract_single: Callable[[Any], dict[str, Any] | None],
    normalize_raw: Callable[[dict[str, Any]], InboxItem | None],
    missing_payload_error: str,
    now_ts: int,
    connector_alias: str | None = None,
    is_deleted_response: Callable[[Any], bool] | None = None,
    is_deleted_item: Callable[[dict[str, Any]], bool] | None = None,
) -> RefetchResult:
    """Refetch vanished item IDs under the read-only allowlist with error classification."""
    cleaned_ids: list[str] = []
    seen: set[str] = set()
    for raw_id in item_ids:
        if not isinstance(raw_id, str):
            continue
        item_id = raw_id.strip()
        if item_id and item_id not in seen:
            seen.add(item_id)
            cleaned_ids.append(item_id)
    if not cleaned_ids:
        return RefetchResult()

    denied = enforce_readonly_allowlist(tool)
    if denied is not None:
        return RefetchResult(
            failed_ids=list(cleaned_ids),
            error=extract_connector_error(denied),
        )

    items: list[InboxItem] = []
    deleted_ids: list[str] = []
    failed_ids: list[str] = []
    last_error: str | None = None

    for idx, item_id in enumerate(cleaned_ids):
        call_id = f"{call_id_prefix}-{now_ts}-{idx}"
        try:
            arguments = build_arguments(item_id)
            if connector_alias is not None:
                arguments["connector_alias"] = connector_alias
            response = connector.call_readonly(tool, arguments, call_id)
        except Exception as exc:
            if is_not_found_connector_error(exc):
                deleted_ids.append(item_id)
            else:
                failed_ids.append(item_id)
                last_error = f"{type(exc).__name__}: {exc}"
            continue

        error = extract_connector_error(response)
        if error is not None:
            if is_not_found_connector_error(response):
                deleted_ids.append(item_id)
            else:
                failed_ids.append(item_id)
                last_error = error
            continue

        if is_deleted_response is not None and is_deleted_response(response):
            deleted_ids.append(item_id)
            continue

        raw_item = extract_single(response)
        if raw_item is not None and is_deleted_item is not None and is_deleted_item(raw_item):
            deleted_ids.append(item_id)
            continue
        item = normalize_raw(raw_item) if raw_item is not None else None
        if item is None:
            failed_ids.append(item_id)
            last_error = missing_payload_error
            continue
        items.append(item)

    return RefetchResult(
        items=items,
        deleted_ids=deleted_ids,
        failed_ids=failed_ids,
        error=last_error,
    )
