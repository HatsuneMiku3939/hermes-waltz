"""Follow-up inbox item metadata bounding and snapshot link resolution helpers."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from waltz.kernel.models import InboxItem

if TYPE_CHECKING:
    from waltz.kernel.store import WaltzStore

_MAX_FOLLOWUP_META_STR_CHARS = 500
_MAX_FOLLOWUP_META_KEY_CHARS = 120
_MAX_FOLLOWUP_META_LIST_ITEMS = 20
_MAX_FOLLOWUP_META_DICT_KEYS = 40
_MAX_FOLLOWUP_META_DEPTH = 4
_MAX_FOLLOWUP_META_BYTES = 8192


def _truncate_str(value: str, max_chars: int) -> tuple[str, bool]:
    if len(value) <= max_chars:
        return value, False
    if max_chars <= 1:
        return value[:max_chars], True
    return f"{value[: max_chars - 1]}…", True


def _bound_followup_value(
    value: Any,
    *,
    depth: int,
    max_str_chars: int,
) -> tuple[Any, bool]:
    if value is None or isinstance(value, bool | int | float):
        return value, False
    if isinstance(value, str):
        return _truncate_str(value, max_str_chars)
    if depth >= _MAX_FOLLOWUP_META_DEPTH:
        text, _ = _truncate_str(str(value), max_str_chars)
        return text, True
    if isinstance(value, list | tuple):
        truncated = len(value) > _MAX_FOLLOWUP_META_LIST_ITEMS
        bounded_list: list[Any] = []
        for entry in list(value)[:_MAX_FOLLOWUP_META_LIST_ITEMS]:
            item_val, item_trunc = _bound_followup_value(
                entry,
                depth=depth + 1,
                max_str_chars=max_str_chars,
            )
            bounded_list.append(item_val)
            truncated = truncated or item_trunc
        return bounded_list, truncated
    if isinstance(value, dict):
        items = list(value.items())
        truncated = len(items) > _MAX_FOLLOWUP_META_DICT_KEYS
        bounded_dict: dict[str, Any] = {}
        for raw_key, raw_val in items[:_MAX_FOLLOWUP_META_DICT_KEYS]:
            key_str, key_trunc = _truncate_str(str(raw_key), _MAX_FOLLOWUP_META_KEY_CHARS)
            val_bounded, val_trunc = _bound_followup_value(
                raw_val,
                depth=depth + 1,
                max_str_chars=max_str_chars,
            )
            bounded_dict[key_str] = val_bounded
            truncated = truncated or key_trunc or val_trunc
        return bounded_dict, truncated
    return _truncate_str(str(value), max_str_chars)


def _json_byte_len(data: Any) -> int:
    return len(json.dumps(data, sort_keys=True, default=str).encode("utf-8"))


def bound_followup_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Return a bounded copy of inbox_events metadata safe for follow-up persistence."""
    if not isinstance(metadata, dict) or not metadata:
        return {}

    bounded, truncated = _bound_followup_value(
        metadata,
        depth=0,
        max_str_chars=_MAX_FOLLOWUP_META_STR_CHARS,
    )
    assert isinstance(bounded, dict)
    if truncated:
        bounded["_truncated"] = True

    if _json_byte_len(bounded) <= _MAX_FOLLOWUP_META_BYTES:
        return bounded

    bounded, _ = _bound_followup_value(metadata, depth=0, max_str_chars=160)
    assert isinstance(bounded, dict)
    bounded["_truncated"] = True
    if _json_byte_len(bounded) <= _MAX_FOLLOWUP_META_BYTES:
        return bounded

    # Final byte-budget guard: pack keys in deterministic order until the byte budget is reached.
    packed: dict[str, Any] = {"_truncated": True}
    for key in sorted(k for k in bounded if k != "_truncated"):
        candidate = dict(packed)
        candidate[key] = bounded[key]
        if _json_byte_len(candidate) <= _MAX_FOLLOWUP_META_BYTES:
            packed = candidate
    return packed


def build_followup_inbox_item_snapshot(
    item: InboxItem | None,
    *,
    source: str,
    item_id: str,
    captured_at: str,
) -> dict[str, Any]:
    """Build a durable follow-up inbox item snapshot (or reference-only record if missing)."""
    if item is None:
        return {
            "source": source,
            "item_id": item_id,
            "captured_at": captured_at,
            "found": False,
        }
    return {
        "source": item.source,
        "item_id": item.item_id,
        "kind": item.kind,
        "snapshot_hash": item.snapshot_hash,
        "captured_at": captured_at,
        "found": True,
        "metadata": bound_followup_metadata(item.metadata),
    }


def resolve_followup_item_link(
    store: WaltzStore,
    route_id: str,
    *,
    source: str | None,
    item_id: str | None,
    captured_at: str,
) -> tuple[str | None, str | None, dict[str, Any] | None, str | None]:
    """Validate and hydrate an optional (source, item_id) follow-up inbox item link."""
    if (source is not None and not isinstance(source, str)) or (
        item_id is not None and not isinstance(item_id, str)
    ):
        raise ValueError("Follow-up 'source' and 'item_id' must be strings when provided.")

    norm_source = source.strip().lower() if isinstance(source, str) else ""
    norm_item_id = item_id.strip() if isinstance(item_id, str) else ""
    if bool(norm_source) != bool(norm_item_id):
        raise ValueError("Provide both 'source' and 'item_id' together when linking an inbox item.")
    if not norm_source:
        return None, None, None, None

    item = store.get_inbox_event(route_id, norm_source, norm_item_id)
    stored_source = item.source if item is not None else norm_source
    snapshot = build_followup_inbox_item_snapshot(
        item,
        source=stored_source,
        item_id=norm_item_id,
        captured_at=captured_at,
    )
    warning: str | None = None
    if item is None:
        warning = (
            f"Inbox item (source={norm_source!r}, item_id={norm_item_id!r}) was not found "
            "in durable state; saved reference only."
        )
    return stored_source, norm_item_id, snapshot, warning
