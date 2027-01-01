"""Shared item discovery, bounded field extraction, and InboxItem mapping helpers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from waltz.kernel.lifecycle import normalize_lifecycle_map
from waltz.kernel.models import (
    DEFAULT_TRIAGE_CONTEXT_DETAIL,
    TRIAGE_CONTEXT_PRESETS,
    InboxItem,
    compute_snapshot_hash,
)

MAX_ITEMS_PER_POLL = 200
MAX_ID_LENGTH = 256
MAX_TITLE_LENGTH = 300
MAX_SNIPPET_LENGTH = TRIAGE_CONTEXT_PRESETS[DEFAULT_TRIAGE_CONTEXT_DETAIL].max_snippet_length
MAX_PARTICIPANTS = 15
MAX_METADATA_FIELD_LENGTH = 256

_COMMON_ITEMS_KEYS: tuple[str, ...] = (
    "items",
    "results",
    "messages",
    "issues",
    "events",
    "records",
    "entries",
)
_FALLBACK_TITLE_KEYS: tuple[str, ...] = ("name", "subject", "summary")
_FALLBACK_TIMESTAMP_KEYS: tuple[str, ...] = ("updatedAt", "updated", "createdAt", "timestamp")


@dataclass(frozen=True)
class FieldMapping:
    """Field-path mapping configuration for generic read-only Inbox sources."""

    items_path: str = ""
    id_field: str = "id"
    title_field: str = "title"
    timestamp_field: str = ""
    snippet_field: str = ""
    thread_field: str = ""
    participants_field: str = ""
    due_field: str = ""
    status_field: str = ""
    lifecycle_map: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_raw(
        cls,
        *,
        items_path: str = "",
        id_field: str = "id",
        title_field: str = "title",
        timestamp_field: str = "",
        snippet_field: str = "",
        thread_field: str = "",
        participants_field: str = "",
        due_field: str = "",
        status_field: str = "",
        lifecycle_map: Mapping[str, str] | None = None,
    ) -> FieldMapping:
        normalized_lmap = normalize_lifecycle_map(lifecycle_map)
        return cls(
            items_path=items_path.strip() if isinstance(items_path, str) else "",
            id_field=id_field.strip() if isinstance(id_field, str) and id_field.strip() else "id",
            title_field=(
                title_field.strip()
                if isinstance(title_field, str) and title_field.strip()
                else "title"
            ),
            timestamp_field=timestamp_field.strip() if isinstance(timestamp_field, str) else "",
            snippet_field=snippet_field.strip() if isinstance(snippet_field, str) else "",
            thread_field=thread_field.strip() if isinstance(thread_field, str) else "",
            participants_field=(
                participants_field.strip() if isinstance(participants_field, str) else ""
            ),
            due_field=due_field.strip() if isinstance(due_field, str) else "",
            status_field=status_field.strip() if isinstance(status_field, str) else "",
            lifecycle_map=tuple(normalized_lmap.items()),
        )


def lookup_dotted(obj: Any, path: str) -> tuple[bool, Any]:
    """Traverse a dotted key path through nested dicts, returning (found, value)."""
    current = obj
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return False, None
    return True, current


def extract_field_value(raw: dict[str, Any], field_path: str) -> tuple[bool, Any]:
    """Extract a raw field value supporting dotted paths."""
    if not field_path:
        return False, None
    if "." in field_path:
        return lookup_dotted(raw, field_path)
    return (field_path in raw, raw.get(field_path))


def extract_field_str(raw: dict[str, Any], field_path: str) -> str:
    """Extract a scalar field (supporting dotted paths) as a string, or ''."""
    found, value = extract_field_value(raw, field_path)
    if not found or value is None:
        return ""
    if isinstance(value, (dict, list)):
        return ""
    return str(value)


def _extract_participant_label(entry: Any) -> str:
    """Normalize a single participant string or object into a compact bounded label."""
    if isinstance(entry, str):
        return entry.strip()[:MAX_METADATA_FIELD_LENGTH]
    if isinstance(entry, dict):
        for key in ("email", "name", "login", "displayName"):
            val = entry.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()[:MAX_METADATA_FIELD_LENGTH]
    return ""


def extract_participants(raw: dict[str, Any], field_path: str) -> list[str]:
    """Extract up to MAX_PARTICIPANTS deduplicated participant labels from a field path."""
    found, value = extract_field_value(raw, field_path)
    if not found or value is None:
        return []
    candidates: list[Any]
    if isinstance(value, list):
        candidates = value
    elif isinstance(value, (str, dict)):
        candidates = [value]
    else:
        return []

    participants: list[str] = []
    seen: set[str] = set()
    for entry in candidates:
        if len(participants) >= MAX_PARTICIPANTS:
            break
        label = _extract_participant_label(entry)
        if not label:
            continue
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        participants.append(label)
    return participants


def discover_items(
    payload: Any,
    items_path: str,
    *,
    source_label: str = "response",
) -> tuple[list[Any] | None, str | None]:
    """Extract the items list using items_path or auto-discovery under common keys."""
    if items_path:
        found, value = lookup_dotted(payload, items_path)
        if not found:
            return None, f"INVALID_RESPONSE: items_path '{items_path}' not found"
        if not isinstance(value, list):
            return None, f"INVALID_RESPONSE: items_path '{items_path}' is not a list"
        return value, None

    if isinstance(payload, list):
        return payload, None

    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            return data, None
        if isinstance(data, dict):
            for key in _COMMON_ITEMS_KEYS:
                candidate = data.get(key)
                if isinstance(candidate, list):
                    return candidate, None
        for key in _COMMON_ITEMS_KEYS:
            candidate = payload.get(key)
            if isinstance(candidate, list):
                return candidate, None

    return None, f"INVALID_RESPONSE: could not locate items list in {source_label}"


def normalize_mapped_items(
    raw_items: list[Any],
    *,
    source_name: str,
    item_kind: str,
    mapping: FieldMapping,
    max_items: int = MAX_ITEMS_PER_POLL,
    max_snippet_length: int = MAX_SNIPPET_LENGTH,
) -> list[InboxItem]:
    """Convert raw untrusted dicts into bounded, stable-hash InboxItem records."""
    inbox_items: list[InboxItem] = []
    snippet_cap = max(0, int(max_snippet_length))
    lifecycle_lookup = dict(mapping.lifecycle_map) if mapping.lifecycle_map else {}
    for raw in raw_items:
        if len(inbox_items) >= max_items:
            break
        if not isinstance(raw, dict):
            continue

        item_id = extract_field_str(raw, mapping.id_field).strip()[:MAX_ID_LENGTH]
        if not item_id:
            continue

        title = extract_field_str(raw, mapping.title_field).strip()
        if not title:
            for fallback_key in _FALLBACK_TITLE_KEYS:
                title = extract_field_str(raw, fallback_key).strip()
                if title:
                    break
        if not title:
            title = item_id
        title = title[:MAX_TITLE_LENGTH]

        if mapping.timestamp_field:
            timestamp = extract_field_str(raw, mapping.timestamp_field).strip()[
                :MAX_METADATA_FIELD_LENGTH
            ]
        else:
            timestamp = ""
            for fallback_ts in _FALLBACK_TIMESTAMP_KEYS:
                timestamp = extract_field_str(raw, fallback_ts).strip()[:MAX_METADATA_FIELD_LENGTH]
                if timestamp:
                    break

        snippet = ""
        if mapping.snippet_field and snippet_cap > 0:
            snippet = extract_field_str(raw, mapping.snippet_field)[:snippet_cap]

        if mapping.status_field:
            status = extract_field_str(raw, mapping.status_field).strip()[
                :MAX_METADATA_FIELD_LENGTH
            ]
        else:
            status = (
                extract_field_str(raw, "status").strip() or extract_field_str(raw, "state").strip()
            )[:MAX_METADATA_FIELD_LENGTH]

        stable_fields = {
            "id": item_id,
            "title": title,
            "timestamp": timestamp,
            "status": status,
        }
        snapshot_hash = compute_snapshot_hash(stable_fields)
        metadata: dict[str, Any] = {
            "title": title,
            "timestamp": timestamp,
        }
        if status:
            metadata["status"] = status
            if lifecycle_lookup:
                mapped_lifecycle = lifecycle_lookup.get(status.strip().lower())
                if mapped_lifecycle is not None:
                    metadata["lifecycle"] = mapped_lifecycle
        if snippet:
            metadata["snippet"] = snippet
        if mapping.thread_field:
            thread_id = extract_field_str(raw, mapping.thread_field).strip()[
                :MAX_METADATA_FIELD_LENGTH
            ]
            if thread_id:
                metadata["thread_id"] = thread_id
        if mapping.due_field:
            due_at = extract_field_str(raw, mapping.due_field).strip()[:MAX_METADATA_FIELD_LENGTH]
            if due_at:
                metadata["due_at"] = due_at
        if mapping.participants_field:
            participants = extract_participants(raw, mapping.participants_field)
            if participants:
                metadata["participants"] = participants

        inbox_items.append(
            InboxItem(
                source=source_name,
                item_id=item_id,
                kind=item_kind,
                snapshot_hash=snapshot_hash,
                metadata=metadata,
            )
        )

    return inbox_items
