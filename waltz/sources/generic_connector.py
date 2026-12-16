"""Generic read-only connector Inbox source adapter."""

from __future__ import annotations

from datetime import UTC
from typing import Any

from waltz.kernel.models import InboxItem, compute_snapshot_hash
from waltz.kernel.ports import Clock, SystemClock
from waltz.sources.connector_port import (
    ConnectorPort,
    enforce_generic_readonly,
    extract_connector_error,
)

MAX_SNIPPET_LENGTH = 200
MAX_PARTICIPANTS = 15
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


def _lookup_dotted(obj: Any, path: str) -> tuple[bool, Any]:
    """Traverse a dotted key path through nested dicts, returning (found, value)."""
    current = obj
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return False, None
    return True, current


def _extract_field_value(raw: dict[str, Any], field_path: str) -> tuple[bool, Any]:
    """Extract a raw field value supporting dotted paths."""
    if not field_path:
        return False, None
    if "." in field_path:
        return _lookup_dotted(raw, field_path)
    return (field_path in raw, raw.get(field_path))


def _extract_field_str(raw: dict[str, Any], field_path: str) -> str:
    """Extract a scalar field (supporting dotted paths) as a string, or ''."""
    found, value = _extract_field_value(raw, field_path)
    if not found or value is None:
        return ""
    if isinstance(value, (dict, list)):
        return ""
    return str(value)


def _extract_participant_label(entry: Any) -> str:
    """Normalize a single participant string or object into a compact label."""
    if isinstance(entry, str):
        return entry.strip()
    if isinstance(entry, dict):
        for key in ("email", "name", "login", "displayName"):
            val = entry.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _extract_participants(raw: dict[str, Any], field_path: str) -> list[str]:
    """Extract up to MAX_PARTICIPANTS deduplicated participant labels from a field path."""
    found, value = _extract_field_value(raw, field_path)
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


def _discover_items(payload: Any, items_path: str) -> tuple[list[Any] | None, str | None]:
    """Extract the items list using items_path or auto-discovery under common keys."""
    if items_path:
        found, value = _lookup_dotted(payload, items_path)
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

    return None, "INVALID_RESPONSE: could not locate items list in connector response"


class GenericConnectorSource:
    """Read-only generic connector source backed by any read-only ConnectorPort tool."""

    def __init__(
        self,
        connector: ConnectorPort,
        tool: str,
        name: str,
        params: dict[str, Any] | None = None,
        items_path: str = "",
        id_field: str = "id",
        title_field: str = "title",
        timestamp_field: str = "",
        snippet_field: str = "",
        thread_field: str = "",
        participants_field: str = "",
        due_field: str = "",
        clock: Clock | None = None,
    ) -> None:
        self.name = name.strip()
        self._connector = connector
        self._tool = tool.strip()
        self._params: dict[str, Any] = dict(params) if isinstance(params, dict) else {}
        self._items_path = items_path.strip() if isinstance(items_path, str) else ""
        self._id_field = (
            id_field.strip() if isinstance(id_field, str) and id_field.strip() else "id"
        )
        self._title_field = (
            title_field.strip() if isinstance(title_field, str) and title_field.strip() else "title"
        )
        self._timestamp_field = timestamp_field.strip() if isinstance(timestamp_field, str) else ""
        self._snippet_field = snippet_field.strip() if isinstance(snippet_field, str) else ""
        self._thread_field = thread_field.strip() if isinstance(thread_field, str) else ""
        self._participants_field = (
            participants_field.strip() if isinstance(participants_field, str) else ""
        )
        self._due_field = due_field.strip() if isinstance(due_field, str) else ""
        self._clock: Clock = clock if clock is not None else SystemClock()

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll the read-only connector tool and normalize into stable-hash InboxItems."""
        denied = enforce_generic_readonly(self._tool)
        if denied is not None:
            return [], extract_connector_error(denied)

        now_utc = self._clock.now_utc().astimezone(UTC)
        call_id = f"{self.name}-poll-{int(now_utc.timestamp())}"

        try:
            response = self._connector.call_readonly(
                self._tool,
                dict(self._params),
                call_id,
            )
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"

        error = extract_connector_error(response)
        if error is not None:
            return [], error

        try:
            payload = (
                response["response"]
                if isinstance(response.get("response"), (dict, list))
                else response
            )
            raw_items, discover_err = _discover_items(payload, self._items_path)
            if discover_err is not None or raw_items is None:
                return [], discover_err or "INVALID_RESPONSE: items is not a list"

            inbox_items: list[InboxItem] = []
            for raw in raw_items:
                if not isinstance(raw, dict):
                    continue
                item_id = _extract_field_str(raw, self._id_field).strip()
                if not item_id:
                    continue

                title = _extract_field_str(raw, self._title_field).strip()
                if not title:
                    for fallback_key in _FALLBACK_TITLE_KEYS:
                        title = _extract_field_str(raw, fallback_key).strip()
                        if title:
                            break
                if not title:
                    title = item_id

                if self._timestamp_field:
                    timestamp = _extract_field_str(raw, self._timestamp_field).strip()
                else:
                    timestamp = ""
                    for fallback_ts in _FALLBACK_TIMESTAMP_KEYS:
                        timestamp = _extract_field_str(raw, fallback_ts).strip()
                        if timestamp:
                            break

                snippet = ""
                if self._snippet_field:
                    snippet = _extract_field_str(raw, self._snippet_field)[:MAX_SNIPPET_LENGTH]

                status = (
                    _extract_field_str(raw, "status").strip()
                    or _extract_field_str(raw, "state").strip()
                )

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
                if snippet:
                    metadata["snippet"] = snippet
                if self._thread_field:
                    thread_id = _extract_field_str(raw, self._thread_field).strip()
                    if thread_id:
                        metadata["thread_id"] = thread_id
                if self._due_field:
                    due_at = _extract_field_str(raw, self._due_field).strip()
                    if due_at:
                        metadata["due_at"] = due_at
                if self._participants_field:
                    participants = _extract_participants(raw, self._participants_field)
                    if participants:
                        metadata["participants"] = participants

                inbox_items.append(
                    InboxItem(
                        source=self.name,
                        item_id=item_id,
                        kind="connector_item",
                        snapshot_hash=snapshot_hash,
                        metadata=metadata,
                    )
                )

            return inbox_items, None
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"
