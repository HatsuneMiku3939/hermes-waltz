"""Shared text sanitization, untrusted excerpt markers, and compact item formatting."""

from __future__ import annotations

from typing import Any

from waltz.kernel.models import InboxItem, TimerRecord

_UNTRUSTED_OPEN = "<untrusted_external_excerpt>"
_UNTRUSTED_CLOSE = "</untrusted_external_excerpt>"
_MAX_BRIEF_SOURCE_CHARS = 64
_MAX_BRIEF_ID_CHARS = 128
_MAX_BRIEF_ERROR_CHARS = 200


def _sanitize_single_line(value: Any, *, max_chars: int = 200) -> str:
    """Collapse whitespace to a single line and bound length."""
    if not isinstance(value, str):
        return ""
    cleaned = " ".join(value.split()).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= 3:
        return cleaned[:max_chars]
    return cleaned[: max_chars - 3].rstrip() + "..."


def _extract_item_title(item: InboxItem) -> str:
    """Return a compact display title for an InboxItem without raw body dumps."""
    meta = item.metadata or {}
    for key in ("title", "subject", "summary", "label"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:160]
    return item.item_id[:160]


def _extract_linked_item_summary(timer: TimerRecord) -> dict[str, Any] | None:
    """Return a compact, sanitized summary of a timer's linked inbox item, if present."""
    source = _sanitize_single_line(timer.item_source, max_chars=_MAX_BRIEF_SOURCE_CHARS)
    item_id = _sanitize_single_line(timer.item_id, max_chars=_MAX_BRIEF_ID_CHARS)
    if not source or not item_id:
        return None
    snapshot = timer.item_snapshot if isinstance(timer.item_snapshot, dict) else {}
    entry: dict[str, Any] = {
        "source": source,
        "item_id": item_id,
        "found": bool(snapshot.get("found")),
    }
    meta = snapshot.get("metadata")
    if isinstance(meta, dict):
        for key in ("title", "subject", "summary", "label"):
            val = _sanitize_single_line(meta.get(key), max_chars=160)
            if val:
                entry["title"] = val
                break
    return entry
