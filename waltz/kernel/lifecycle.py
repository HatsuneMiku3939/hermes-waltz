"""Canonical item lifecycle resolution for Waltz kernel filtering."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

ItemLifecycle = Literal[
    "active",
    "completed",
    "cancelled",
    "archived",
    "deleted",
]

VALID_ITEM_LIFECYCLES: frozenset[str] = frozenset(
    {"active", "completed", "cancelled", "archived", "deleted"}
)

INACTIVE_ITEM_LIFECYCLES: frozenset[str] = frozenset(
    {"completed", "cancelled", "archived", "deleted"}
)

_LIFECYCLE_ALIASES: dict[str, ItemLifecycle] = {
    "active": "active",
    "completed": "completed",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "archived": "archived",
    "deleted": "deleted",
}

_STATUS_FALLBACK_LIFECYCLES: dict[str, ItemLifecycle] = {
    "completed": "completed",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "archived": "archived",
    "deleted": "deleted",
    "removed": "deleted",
    "vanished": "deleted",
}


def normalize_item_lifecycle(value: Any) -> ItemLifecycle | None:
    """Normalize a raw lifecycle string into a canonical ItemLifecycle, or return None."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    return _LIFECYCLE_ALIASES.get(cleaned)


def normalize_lifecycle_map(raw: Any) -> dict[str, ItemLifecycle]:
    """Normalize a raw status-to-lifecycle mapping silently, dropping invalid entries."""
    if not isinstance(raw, Mapping):
        return {}
    normalized: dict[str, ItemLifecycle] = {}
    for raw_key, raw_val in raw.items():
        if isinstance(raw_key, str) and raw_key.strip():
            lifecycle = normalize_item_lifecycle(raw_val)
            if lifecycle is not None:
                normalized[raw_key.strip().lower()] = lifecycle
    return normalized


def extract_item_lifecycle(metadata: Mapping[str, Any] | None) -> ItemLifecycle:
    """Resolve an InboxItem's canonical kernel lifecycle from metadata."""
    if not isinstance(metadata, Mapping):
        return "active"

    explicit = normalize_item_lifecycle(metadata.get("lifecycle"))
    if explicit is not None:
        return explicit

    raw_status = metadata.get("status")
    if isinstance(raw_status, str):
        cleaned_status = raw_status.strip().lower()
        if cleaned_status:
            return _STATUS_FALLBACK_LIFECYCLES.get(cleaned_status, "active")

    return "active"


def is_item_inactive(metadata: Mapping[str, Any] | None) -> bool:
    """Return True when an item's resolved lifecycle is inactive."""
    return extract_item_lifecycle(metadata) in INACTIVE_ITEM_LIFECYCLES
