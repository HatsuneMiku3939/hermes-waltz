"""Read-only Google Tasks Inbox source adapter."""

from __future__ import annotations

from datetime import UTC, timedelta
from typing import Any

from waltz.kernel.models import (
    DEFAULT_MAX_REFETCH_PER_POLL,
    InboxItem,
    RefetchResult,
    compute_snapshot_hash,
)
from waltz.kernel.ports import Clock, SystemClock
from waltz.kernel.schedule import parse_all_day_date
from waltz.sources.connector_helpers import (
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

GOOGLETASKS_LIST_ALL_TASKS_TOOL = normalize_connector_tool_name("googletasks", "LIST_ALL_TASKS")
GOOGLETASKS_GET_TASK_TOOL = normalize_connector_tool_name("googletasks", "GET_TASK")


def _extract_tasks_payload(response: Any) -> tuple[list[dict[str, Any]] | None, bool | None]:
    """Extract raw task list and optional upstream truncation flag from LIST_ALL_TASKS."""
    if not isinstance(response, dict):
        return None, None
    inner = response.get("response")
    data: Any = inner.get("data") if isinstance(inner, dict) else response.get("data")
    if isinstance(data, list):
        return [entry for entry in data if isinstance(entry, dict)], None
    if not isinstance(data, dict):
        return None, None

    upstream_truncated: bool | None = None
    if "truncated" in data:
        upstream_truncated = bool(data["truncated"])
    elif "is_truncated" in data:
        upstream_truncated = bool(data["is_truncated"])

    raw_tasks = data.get("tasks")
    if raw_tasks is None:
        raw_tasks = data.get("items")
    if not isinstance(raw_tasks, list):
        return None, upstream_truncated
    return [entry for entry in raw_tasks if isinstance(entry, dict)], upstream_truncated


def _extract_single_task(response: Any) -> dict[str, Any] | None:
    """Extract a single task dict from hosted connector GET_TASK response envelopes."""
    return unwrap_single_item_envelope(response, envelope_key="task", id_keys=("id", "task_id"))


def _extract_tasklist_id(raw: dict[str, Any]) -> str:
    for key in ("tasklist_id", "taskListId", "tasklistId", "list_id"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_tasklist_title(raw: dict[str, Any]) -> str:
    for key in ("tasklist_title", "taskListTitle", "tasklistTitle", "list_title"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


class GoogleTasksSource:
    """Read-only Google Tasks source backed by a ConnectorPort."""

    def __init__(
        self,
        connector: ConnectorPort,
        clock: Clock | None = None,
        show_completed: bool = False,
        show_assigned: bool = False,
        due_lookahead_days: int | None = None,
        tasklist_filter: list[str] | tuple[str, ...] | None = None,
        max_results: int = 50,
        extra_params: dict[str, Any] | None = None,
        *,
        connector_alias: str | None = None,
        track_vanished: bool = True,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
        max_total_items: int = 100,
        max_snippet_length: int = MAX_SNIPPET_LENGTH,
        name: str = "googletasks",
    ) -> None:
        self.name = name
        self._connector = connector
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._show_completed = bool(show_completed)
        self._show_assigned = bool(show_assigned)
        self._due_lookahead_days = due_lookahead_days
        self._tasklist_filter: frozenset[str] = frozenset(
            entry.strip().lower()
            for entry in (tasklist_filter or ())
            if isinstance(entry, str) and entry.strip()
        )
        self._max_results = max(1, int(max_results))
        self._max_total_items = max(1, int(max_total_items))
        self._max_snippet_length = max(0, int(max_snippet_length))
        self._connector_alias, self._extra_params = resolve_connector_alias(
            connector_alias, extra_params
        )
        self.track_vanished: bool = bool(track_vanished)
        self.max_refetch_per_poll: int = max(1, int(max_refetch_per_poll))
        self.last_poll_truncated: bool = False

    def _matches_tasklist_filter(self, tasklist_id: str, tasklist_title: str) -> bool:
        if not self._tasklist_filter:
            return True
        if tasklist_id.lower() in self._tasklist_filter:
            return True
        return bool(tasklist_title and tasklist_title.lower() in self._tasklist_filter)

    def _normalize_raw_task(
        self,
        raw: dict[str, Any],
        *,
        fallback_tasklist_id: str = "",
    ) -> InboxItem | None:
        """Normalize a raw Google Tasks dict into an InboxItem."""
        task_id = str(raw.get("id") or raw.get("task_id") or "").strip()
        tasklist_id = _extract_tasklist_id(raw) or fallback_tasklist_id.strip()
        if not task_id or not tasklist_id:
            return None

        tasklist_title = _extract_tasklist_title(raw)
        title = str(raw.get("title") or "")
        status = str(raw.get("status") or "")
        updated = str(raw.get("updated") or "")
        due = str(raw.get("due") or "")
        parsed_due_date = parse_all_day_date(due)
        normalized_due_at = parsed_due_date.isoformat() if parsed_due_date is not None else due
        parent = str(raw.get("parent") or "")
        notes = str(raw.get("notes") or "")
        snippet = notes[: self._max_snippet_length]

        stable_fields = {
            "id": task_id,
            "tasklist_id": tasklist_id,
            "updated": updated,
            "status": status,
            "title": title,
            "due": due,
            "parent": parent,
        }
        snapshot_hash = compute_snapshot_hash(stable_fields)
        lifecycle = "completed" if status.strip().lower() == "completed" else "active"
        metadata: dict[str, Any] = {
            "title": title,
            "status": status,
            "lifecycle": lifecycle,
            "due_at": normalized_due_at,
            "timestamp": updated,
            "tasklist_id": tasklist_id,
            "tasklist_title": tasklist_title,
            "parent": parent,
            "snippet": snippet,
        }
        if parsed_due_date is not None:
            metadata["all_day"] = True
        return InboxItem(
            source=self.name,
            item_id=f"{tasklist_id}/{task_id}",
            kind="google_task",
            snapshot_hash=snapshot_hash,
            metadata=metadata,
        )

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll Google Tasks across task lists into stable-hash InboxItems."""
        self.last_poll_truncated = False
        denied = enforce_readonly_allowlist(GOOGLETASKS_LIST_ALL_TASKS_TOOL)
        if denied is not None:
            return [], extract_connector_error(denied)

        now_utc = self._clock.now_utc().astimezone(UTC)
        now_ts = int(now_utc.timestamp())
        arguments: dict[str, Any] = {
            "showCompleted": self._show_completed,
            "showAssigned": self._show_assigned,
            "showDeleted": False,
            "showHidden": False,
            "max_tasks_total": self._max_results,
        }
        if self._due_lookahead_days is not None:
            due_max = now_utc + timedelta(days=self._due_lookahead_days)
            arguments["dueMax"] = due_max.strftime("%Y-%m-%dT%H:%M:%SZ")
        if self._extra_params:
            arguments.update(self._extra_params)
        if self._connector_alias is not None:
            arguments["connector_alias"] = self._connector_alias

        try:
            response = self._connector.call_readonly(
                GOOGLETASKS_LIST_ALL_TASKS_TOOL,
                arguments,
                f"{self.name}-list-all-tasks-{now_ts}",
            )
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"

        error = extract_connector_error(response)
        if error is not None:
            return [], error

        raw_tasks, upstream_truncated = _extract_tasks_payload(response)
        if raw_tasks is None:
            return [], "INVALID_RESPONSE: tasks list is missing"

        effective_cap = max(self._max_results, self._max_total_items)
        inbox_items: list[InboxItem] = []
        seen_ids: set[str] = set()
        truncated = bool(upstream_truncated)

        for raw in raw_tasks:
            if raw.get("deleted") is True:
                continue
            tasklist_id = _extract_tasklist_id(raw)
            tasklist_title = _extract_tasklist_title(raw)
            if not self._matches_tasklist_filter(tasklist_id, tasklist_title):
                continue
            item = self._normalize_raw_task(raw)
            if item is None or item.item_id in seen_ids:
                continue
            if len(inbox_items) >= effective_cap:
                truncated = True
                break
            seen_ids.add(item.item_id)
            inbox_items.append(item)

        raw_requested_cap = arguments.get("max_tasks_total")
        requested_cap = (
            raw_requested_cap
            if isinstance(raw_requested_cap, int)
            and not isinstance(raw_requested_cap, bool)
            and raw_requested_cap > 0
            else self._max_results
        )
        if upstream_truncated is None and len(raw_tasks) >= requested_cap:
            truncated = True

        self.last_poll_truncated = truncated
        return inbox_items, None

    def refetch_items(self, item_ids: list[str]) -> RefetchResult:
        """Refetch vanished Google Tasks composite IDs under the read-only allowlist."""
        valid_ids: list[str] = []
        malformed_ids: list[str] = []
        seen: set[str] = set()
        for raw_id in item_ids:
            if not isinstance(raw_id, str):
                continue
            cleaned = raw_id.strip()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            tasklist_id, sep, task_id = cleaned.partition("/")
            if not sep or not tasklist_id.strip() or not task_id.strip():
                malformed_ids.append(cleaned)
            else:
                valid_ids.append(cleaned)

        if not valid_ids:
            return RefetchResult(
                failed_ids=malformed_ids,
                error="INVALID_ITEM_ID: expected tasklist_id/task_id" if malformed_ids else None,
            )

        now_ts = int(self._clock.now_utc().astimezone(UTC).timestamp())
        active_tasklist: list[str] = [""]

        def _build_args(composite_id: str) -> dict[str, Any]:
            tl_id, _, t_id = composite_id.partition("/")
            active_tasklist[0] = tl_id.strip()
            return {"tasklist_id": tl_id.strip(), "task_id": t_id.strip()}

        result = refetch_connector_items(
            connector=self._connector,
            tool=GOOGLETASKS_GET_TASK_TOOL,
            connector_alias=self._connector_alias,
            item_ids=valid_ids,
            call_id_prefix=f"{self.name}-get-task",
            build_arguments=_build_args,
            extract_single=_extract_single_task,
            normalize_raw=lambda raw: self._normalize_raw_task(
                raw, fallback_tasklist_id=active_tasklist[0]
            ),
            missing_payload_error="INVALID_RESPONSE: missing task payload",
            now_ts=now_ts,
            is_deleted_item=lambda raw: raw.get("deleted") is True,
        )
        if malformed_ids:
            return RefetchResult(
                items=result.items,
                deleted_ids=result.deleted_ids,
                failed_ids=[*malformed_ids, *result.failed_ids],
                error=result.error or "INVALID_ITEM_ID: expected tasklist_id/task_id",
            )
        return result
