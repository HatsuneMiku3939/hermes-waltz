"""Read-only Notion database Inbox source adapter."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC
from typing import Any

from waltz.kernel.lifecycle import normalize_lifecycle_map
from waltz.kernel.models import (
    DEFAULT_MAX_REFETCH_PER_POLL,
    InboxItem,
    RefetchResult,
    compute_snapshot_hash,
)
from waltz.kernel.ports import Clock, SystemClock
from waltz.kernel.schedule import parse_date_only_iso
from waltz.sources.connector_helpers import (
    extract_data_envelope,
    refetch_connector_items,
    resolve_connector_alias,
    unwrap_single_item_envelope,
)
from waltz.sources.connector_port import (
    ConnectorPort,
    enforce_readonly_allowlist,
    extract_connector_error,
    normalize_connector_tool_name,
)
from waltz.sources.item_mapping import MAX_SNIPPET_LENGTH as MAX_SNIPPET_LENGTH

NOTION_QUERY_DATABASE_TOOL = normalize_connector_tool_name("notion", "QUERY_DATABASE_WITH_FILTER")
NOTION_FETCH_ROW_TOOL = normalize_connector_tool_name("notion", "FETCH_ROW")
VALID_NOTION_SORT_TIMESTAMPS: frozenset[str] = frozenset({"last_edited_time", "created_time"})

_UUID_HYPHEN_RE = re.compile(
    r"(?<![0-9a-fA-F])"
    r"([0-9a-fA-F]{8})-([0-9a-fA-F]{4})-([0-9a-fA-F]{4})-([0-9a-fA-F]{4})-([0-9a-fA-F]{12})"
    r"(?![0-9a-fA-F])"
)
_UUID_COMPACT_RE = re.compile(r"(?<![0-9a-fA-F])([0-9a-fA-F]{32})(?![0-9a-fA-F])")


def normalize_notion_database_id(raw: str) -> str:
    """Extract and return a canonical lowercase hyphenated Notion UUID from an ID or URL."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Notion database_id must be a non-empty string.")
    cleaned = raw.strip().split("?", 1)[0].split("#", 1)[0]

    hyphen_match = _UUID_HYPHEN_RE.search(cleaned)
    if hyphen_match is not None:
        return hyphen_match.group(0).lower()

    compact_matches = _UUID_COMPACT_RE.findall(cleaned)
    if compact_matches:
        hex_str = compact_matches[-1].lower()
        return f"{hex_str[0:8]}-{hex_str[8:12]}-{hex_str[12:16]}-{hex_str[16:20]}-{hex_str[20:32]}"

    raise ValueError(f"Invalid Notion database ID or URL: {raw!r}")


def _extract_query_page(response: Any) -> tuple[list[dict[str, Any]] | None, bool, str]:
    """Extract (results, has_more, next_cursor) from a QUERY_DATABASE_WITH_FILTER response."""
    data = extract_data_envelope(response)
    if isinstance(data, list):
        return [entry for entry in data if isinstance(entry, dict)], False, ""
    if not isinstance(data, dict):
        return None, False, ""

    raw_results = data.get("results")
    if raw_results is None:
        raw_results = data.get("items")
    if not isinstance(raw_results, list):
        return None, False, ""

    has_more = bool(data.get("has_more"))
    raw_cursor = data.get("next_cursor")
    next_cursor = raw_cursor.strip() if isinstance(raw_cursor, str) else ""
    return [entry for entry in raw_results if isinstance(entry, dict)], has_more, next_cursor


def _extract_single_row(response: Any) -> dict[str, Any] | None:
    return unwrap_single_item_envelope(response, envelope_key="page", id_keys=("id",))


def _join_rich_text(segments: Any) -> str:
    if not isinstance(segments, list):
        return ""
    parts: list[str] = []
    for seg in segments:
        if isinstance(seg, dict):
            text = seg.get("plain_text")
            if isinstance(text, str) and text:
                parts.append(text)
    return "".join(parts).strip()


def _extract_title_property(properties: dict[str, Any], title_property: str) -> str:
    if title_property and isinstance(properties.get(title_property), dict):
        prop = properties[title_property]
        text = _join_rich_text(prop.get("title") or prop.get("rich_text"))
        if text:
            return text
    for prop in properties.values():
        if isinstance(prop, dict) and prop.get("type") == "title":
            return _join_rich_text(prop.get("title"))
    return ""


def _extract_status_property(properties: dict[str, Any], status_property: str) -> str:
    if not status_property:
        return ""
    prop = properties.get(status_property)
    if not isinstance(prop, dict):
        return ""
    status_obj = prop.get("status")
    if isinstance(status_obj, dict) and status_obj.get("name"):
        return str(status_obj["name"]).strip()
    select_obj = prop.get("select")
    if isinstance(select_obj, dict) and select_obj.get("name"):
        return str(select_obj["name"]).strip()
    if isinstance(prop.get("rich_text"), list):
        return _join_rich_text(prop["rich_text"])
    if isinstance(prop.get("checkbox"), bool):
        return "true" if prop["checkbox"] else "false"
    return ""


def _extract_due_property(properties: dict[str, Any], due_property: str) -> str:
    if not due_property:
        return ""
    prop = properties.get(due_property)
    if not isinstance(prop, dict) or prop.get("type") != "date":
        return ""
    date_obj = prop.get("date")
    if isinstance(date_obj, dict) and date_obj.get("start"):
        return str(date_obj["start"]).strip()
    return ""


def _extract_snippet(
    properties: dict[str, Any],
    *,
    max_length: int = MAX_SNIPPET_LENGTH,
) -> str:
    parts: list[str] = []
    for key in sorted(properties):
        prop = properties[key]
        if not isinstance(prop, dict):
            continue
        ptype = prop.get("type")
        if ptype == "rich_text":
            text = _join_rich_text(prop.get("rich_text"))
            if text:
                parts.append(f"{key}: {text}")
        elif ptype == "select":
            sel = prop.get("select")
            if isinstance(sel, dict) and sel.get("name"):
                parts.append(f"{key}: {sel['name']}")
        elif ptype == "multi_select":
            items = prop.get("multi_select")
            if isinstance(items, list):
                names = [
                    str(entry["name"]).strip()
                    for entry in items
                    if isinstance(entry, dict) and entry.get("name")
                ]
                if names:
                    parts.append(f"{key}: {', '.join(names)}")
    return " | ".join(parts)[: max(0, int(max_length))]


def _extract_parent_database_id(raw: dict[str, Any]) -> str:
    parent = raw.get("parent")
    if isinstance(parent, dict):
        db_id = parent.get("database_id")
        if isinstance(db_id, str) and db_id.strip():
            return db_id.strip()
    return ""


class NotionSource:
    """Read-only Notion multi-database source backed by a ConnectorPort."""

    def __init__(
        self,
        connector: ConnectorPort,
        clock: Clock | None = None,
        database_ids: list[str] | tuple[str, ...] = (),
        filter_spec: dict[str, Any] | None = None,
        sort_timestamp: str = "last_edited_time",
        title_property: str = "",
        status_property: str = "",
        due_property: str = "",
        lifecycle_map: Mapping[str, str] | None = None,
        max_results: int = 25,
        extra_params: dict[str, Any] | None = None,
        *,
        connector_alias: str | None = None,
        track_vanished: bool = False,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
        max_pages_per_db: int = 3,
        max_total_items: int = 100,
        max_snippet_length: int = MAX_SNIPPET_LENGTH,
        name: str = "notion",
    ) -> None:
        self.name = name
        self._connector = connector
        self._clock: Clock = clock if clock is not None else SystemClock()

        normalized_dbs: list[str] = []
        seen_dbs: set[str] = set()
        for raw_db in database_ids:
            norm = normalize_notion_database_id(raw_db)
            if norm not in seen_dbs:
                seen_dbs.add(norm)
                normalized_dbs.append(norm)
        self._database_ids: tuple[str, ...] = tuple(normalized_dbs)

        self._filter_spec: dict[str, Any] | None = dict(filter_spec) if filter_spec else None
        self._sort_timestamp = (
            sort_timestamp if sort_timestamp in VALID_NOTION_SORT_TIMESTAMPS else "last_edited_time"
        )
        self._title_property = title_property.strip()
        self._status_property = status_property.strip()
        self._due_property = due_property.strip()
        self._lifecycle_map: dict[str, str] = dict(normalize_lifecycle_map(lifecycle_map))
        self._max_results = max(1, int(max_results))
        self._max_pages_per_db = max(1, int(max_pages_per_db))
        self._max_total_items = max(1, int(max_total_items))
        self._max_snippet_length = max(0, int(max_snippet_length))
        self._connector_alias, self._extra_params = resolve_connector_alias(
            connector_alias, extra_params
        )
        self.track_vanished: bool = bool(track_vanished)
        self.max_refetch_per_poll: int = max(1, int(max_refetch_per_poll))
        self.last_poll_truncated: bool = False

    def _normalize_raw_row(
        self,
        raw: dict[str, Any],
        *,
        fallback_database_id: str = "",
    ) -> InboxItem | None:
        page_id = str(raw.get("id") or "").strip()
        if not page_id:
            return None

        raw_props = raw.get("properties")
        properties: dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
        title = _extract_title_property(properties, self._title_property)
        status = _extract_status_property(properties, self._status_property)
        due_at = _extract_due_property(properties, self._due_property)
        snippet = _extract_snippet(properties, max_length=self._max_snippet_length)

        last_edited_time = str(raw.get("last_edited_time") or "")
        created_time = str(raw.get("created_time") or "")
        url = str(raw.get("url") or "")
        archived = bool(raw.get("archived") or raw.get("in_trash"))
        db_id = _extract_parent_database_id(raw) or fallback_database_id

        stable_fields = {
            "id": page_id,
            "last_edited_time": last_edited_time,
            "archived": archived,
            "title": title,
            "status": status,
            "due": due_at,
        }
        snapshot_hash = compute_snapshot_hash(stable_fields)
        metadata: dict[str, Any] = {
            "database_id": db_id,
            "title": title,
            "status": "archived" if archived else status,
            "due_at": due_at,
            "timestamp": last_edited_time,
            "created_time": created_time,
            "url": url,
            "snippet": snippet,
        }
        if archived:
            metadata["lifecycle"] = "archived"
        elif status and self._lifecycle_map:
            mapped_lifecycle = self._lifecycle_map.get(status.strip().lower())
            if mapped_lifecycle is not None:
                metadata["lifecycle"] = mapped_lifecycle
        if parse_date_only_iso(due_at) is not None:
            metadata["all_day"] = True
        return InboxItem(
            source=self.name,
            item_id=page_id,
            kind="notion_db_item",
            snapshot_hash=snapshot_hash,
            metadata=metadata,
        )

    def _fetch_query_page(
        self, arguments: dict[str, Any], call_id: str
    ) -> tuple[list[dict[str, Any]] | None, bool, str, str | None]:
        try:
            response = self._connector.call_readonly(NOTION_QUERY_DATABASE_TOOL, arguments, call_id)
        except Exception as exc:
            return None, False, "", f"{type(exc).__name__}: {exc}"

        error = extract_connector_error(response)
        if error is not None:
            return None, False, "", error

        raw_rows, has_more, next_cursor = _extract_query_page(response)
        if raw_rows is None:
            return None, False, "", "INVALID_RESPONSE: results list is missing"
        return raw_rows, has_more, next_cursor, None

    def _poll_database(
        self,
        *,
        db_index: int,
        db_id: str,
        now_ts: int,
        effective_cap: int,
        inbox_items: list[InboxItem],
        seen_ids: set[str],
    ) -> tuple[bool, str | None]:
        seen_cursors: set[str] = set()
        cursor = ""
        db_collected = 0
        truncated = False

        for page_index in range(self._max_pages_per_db):
            remaining_global = effective_cap - len(inbox_items)
            remaining_db = self._max_results - db_collected
            if remaining_global <= 0 or remaining_db <= 0:
                truncated = True
                break

            arguments: dict[str, Any] = {
                "database_id": db_id,
                "page_size": min(remaining_db, remaining_global),
                "sorts": [{"timestamp": self._sort_timestamp, "direction": "descending"}],
            }
            if self._filter_spec is not None:
                arguments["filter"] = self._filter_spec
            if cursor:
                arguments["start_cursor"] = cursor
            if self._extra_params:
                arguments.update(self._extra_params)
            if self._connector_alias is not None:
                arguments["connector_alias"] = self._connector_alias

            call_id = f"{self.name}-query-db-{db_index}-{now_ts}-p{page_index + 1}"
            raw_rows, has_more, next_cursor, page_err = self._fetch_query_page(arguments, call_id)
            if page_err is not None or raw_rows is None:
                return True, f"{db_id}: {page_err}"

            for raw in raw_rows:
                page_id = str(raw.get("id") or "").strip()
                if not page_id or page_id in seen_ids:
                    continue
                if len(inbox_items) >= effective_cap or db_collected >= self._max_results:
                    truncated = True
                    break
                item = self._normalize_raw_row(raw, fallback_database_id=db_id)
                if item is not None:
                    seen_ids.add(page_id)
                    inbox_items.append(item)
                    db_collected += 1

            if not has_more or not next_cursor or next_cursor in seen_cursors:
                break
            if (
                len(inbox_items) >= effective_cap
                or db_collected >= self._max_results
                or page_index + 1 >= self._max_pages_per_db
            ):
                truncated = True
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        return truncated, None

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll configured Notion databases with bounded pagination and partial-failure guards."""
        self.last_poll_truncated = False
        if not self._database_ids:
            return [], "CONFIGURATION_ERROR: notion source requires at least one database_id"

        denied = enforce_readonly_allowlist(NOTION_QUERY_DATABASE_TOOL)
        if denied is not None:
            return [], extract_connector_error(denied)

        now_ts = int(self._clock.now_utc().astimezone(UTC).timestamp())
        effective_cap = max(self._max_results, self._max_total_items)
        inbox_items: list[InboxItem] = []
        seen_ids: set[str] = set()
        errors: list[str] = []
        truncated = False

        for db_index, db_id in enumerate(self._database_ids):
            if len(inbox_items) >= effective_cap:
                truncated = True
                break

            db_truncated, db_error = self._poll_database(
                db_index=db_index,
                db_id=db_id,
                now_ts=now_ts,
                effective_cap=effective_cap,
                inbox_items=inbox_items,
                seen_ids=seen_ids,
            )
            truncated = truncated or db_truncated
            if db_error is not None:
                errors.append(db_error)

        self.last_poll_truncated = truncated
        return inbox_items, ("; ".join(errors) if errors else None)

    def refetch_items(self, item_ids: list[str]) -> RefetchResult:
        """Refetch vanished Notion page UUIDs under the read-only allowlist."""
        now_ts = int(self._clock.now_utc().astimezone(UTC).timestamp())
        return refetch_connector_items(
            connector=self._connector,
            tool=NOTION_FETCH_ROW_TOOL,
            connector_alias=self._connector_alias,
            item_ids=item_ids,
            call_id_prefix=f"{self.name}-fetch-row",
            build_arguments=lambda item_id: {"page_id": item_id},
            extract_single=_extract_single_row,
            normalize_raw=self._normalize_raw_row,
            missing_payload_error="INVALID_RESPONSE: missing page payload",
            now_ts=now_ts,
        )
