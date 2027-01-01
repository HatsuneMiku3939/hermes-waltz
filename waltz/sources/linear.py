"""Read-only Linear Inbox source adapter."""

from __future__ import annotations

from datetime import UTC
from typing import Any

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

LINEAR_LIST_ISSUES_TOOL = normalize_connector_tool_name("linear", "LIST_LINEAR_ISSUES")
LINEAR_GET_ISSUE_TOOL = normalize_connector_tool_name("linear", "GET_LINEAR_ISSUE")
LINEAR_GET_CURRENT_USER_TOOL = normalize_connector_tool_name("linear", "GET_CURRENT_USER")
_COMPLETED_STATE_TYPES: frozenset[str] = frozenset({"completed", "canceled"})


def _extract_user_id(response: Any) -> str:
    data = extract_data_envelope(response)
    if not isinstance(data, dict):
        return ""
    for nested_key in ("user", "viewer"):
        nested = data.get(nested_key)
        if isinstance(nested, dict):
            uid = str(nested.get("id") or "").strip()
            if uid:
                return uid
    return str(data.get("id") or "").strip()


def _extract_issues_page(
    response: Any,
) -> tuple[list[dict[str, Any]] | None, bool, str]:
    """Extract (issues, has_next_page, end_cursor) from a LIST_LINEAR_ISSUES response."""
    data = extract_data_envelope(response)
    if isinstance(data, list):
        return [entry for entry in data if isinstance(entry, dict)], False, ""
    if not isinstance(data, dict):
        return None, False, ""

    issues_container = data.get("issues")
    page_info: Any = data.get("pageInfo") or data.get("page_info")
    raw_issues: Any = None
    if isinstance(issues_container, list):
        raw_issues = issues_container
    elif isinstance(issues_container, dict):
        raw_issues = issues_container.get("nodes")
        if raw_issues is None:
            raw_issues = issues_container.get("items")
        if page_info is None:
            page_info = issues_container.get("pageInfo") or issues_container.get("page_info")
    elif isinstance(data.get("items"), list):
        raw_issues = data.get("items")

    if not isinstance(raw_issues, list):
        return None, False, ""

    has_next = False
    end_cursor = ""
    if isinstance(page_info, dict):
        has_next = bool(page_info.get("hasNextPage") or page_info.get("has_next_page"))
        raw_cursor = page_info.get("endCursor") or page_info.get("end_cursor")
        if isinstance(raw_cursor, str):
            end_cursor = raw_cursor.strip()

    return [entry for entry in raw_issues if isinstance(entry, dict)], has_next, end_cursor


def _extract_single_issue(response: Any) -> dict[str, Any] | None:
    return unwrap_single_item_envelope(response, envelope_key="issue", id_keys=("id",))


def _is_null_issue_response(response: Any) -> bool:
    data = extract_data_envelope(response)
    return isinstance(data, dict) and "issue" in data and data["issue"] is None


def _extract_state(raw_state: Any) -> tuple[str, str]:
    if isinstance(raw_state, dict):
        name = str(raw_state.get("name") or "").strip()
        state_type = str(raw_state.get("type") or "").strip()
        return name, state_type
    if isinstance(raw_state, str):
        cleaned = raw_state.strip()
        return cleaned, ""
    return "", ""


def _extract_assignee(raw_assignee: Any) -> tuple[str, str]:
    if isinstance(raw_assignee, dict):
        uid = str(raw_assignee.get("id") or "").strip()
        label = str(raw_assignee.get("name") or raw_assignee.get("email") or uid).strip()
        return uid, label
    if isinstance(raw_assignee, str):
        cleaned = raw_assignee.strip()
        return cleaned, cleaned
    return "", ""


def _extract_project_name(raw_project: Any) -> str:
    if isinstance(raw_project, dict):
        return str(raw_project.get("name") or raw_project.get("id") or "").strip()
    if isinstance(raw_project, str):
        return raw_project.strip()
    return ""


class LinearSource:
    """Read-only Linear issue source backed by a ConnectorPort."""

    def __init__(
        self,
        connector: ConnectorPort,
        clock: Clock | None = None,
        assignee_id: str = "me",
        project_id: str = "",
        exclude_completed: bool = True,
        max_results: int = 50,
        extra_params: dict[str, Any] | None = None,
        *,
        connector_alias: str | None = None,
        track_vanished: bool = True,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
        max_pages: int = 5,
        max_total_items: int = 100,
        max_snippet_length: int = MAX_SNIPPET_LENGTH,
        name: str = "linear",
    ) -> None:
        self.name = name
        self._connector = connector
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._assignee_id = assignee_id.strip()
        self._project_id = project_id.strip()
        self._exclude_completed = bool(exclude_completed)
        self._max_results = max(1, int(max_results))
        self._max_pages = max(1, int(max_pages))
        self._max_total_items = max(1, int(max_total_items))
        self._max_snippet_length = max(0, int(max_snippet_length))
        self._connector_alias, self._extra_params = resolve_connector_alias(
            connector_alias, extra_params
        )
        self._resolved_me_id: str | None = None
        self.track_vanished: bool = bool(track_vanished)
        self.max_refetch_per_poll: int = max(1, int(max_refetch_per_poll))
        self.last_poll_truncated: bool = False

    def _resolve_assignee_id(self, now_ts: int) -> tuple[str | None, str | None]:
        if not self._assignee_id:
            return None, None
        if self._assignee_id.lower() != "me":
            return self._assignee_id, None
        if self._resolved_me_id:
            return self._resolved_me_id, None

        denied = enforce_readonly_allowlist(LINEAR_GET_CURRENT_USER_TOOL)
        if denied is not None:
            return None, extract_connector_error(denied)

        arguments: dict[str, Any] = (
            {"connector_alias": self._connector_alias} if self._connector_alias is not None else {}
        )
        try:
            response = self._connector.call_readonly(
                LINEAR_GET_CURRENT_USER_TOOL,
                arguments,
                f"{self.name}-get-current-user-{now_ts}",
            )
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}"

        error = extract_connector_error(response)
        if error is not None:
            return None, error

        uid = _extract_user_id(response)
        if not uid:
            return None, "INVALID_RESPONSE: current user id is missing"
        self._resolved_me_id = uid
        return uid, None

    def _normalize_raw_issue(self, raw: dict[str, Any]) -> InboxItem | None:
        issue_id = str(raw.get("id") or "").strip()
        if not issue_id:
            return None

        identifier = str(raw.get("identifier") or "")
        title = str(raw.get("title") or "")
        state_name, state_type = _extract_state(raw.get("state"))
        assignee_uid, assignee_label = _extract_assignee(raw.get("assignee"))
        project_name = _extract_project_name(raw.get("project"))
        priority = raw.get("priority")
        updated_at = str(raw.get("updatedAt") or raw.get("updated_at") or "")
        due_date = str(raw.get("dueDate") or raw.get("due_date") or "")
        url = str(raw.get("url") or "")
        description = str(raw.get("description") or "")
        snippet = description[: self._max_snippet_length]
        archived = bool(raw.get("archivedAt") or raw.get("archived_at"))

        stable_fields = {
            "id": issue_id,
            "updatedAt": updated_at,
            "state_name": state_name,
            "priority": priority,
            "assignee_id": assignee_uid,
            "dueDate": due_date,
            "title": title,
            "archived": archived,
        }
        snapshot_hash = compute_snapshot_hash(stable_fields)
        state_type_lower = state_type.lower()
        if archived:
            lifecycle = "archived"
        elif state_type_lower == "completed":
            lifecycle = "completed"
        elif state_type_lower in {"canceled", "cancelled"}:
            lifecycle = "cancelled"
        else:
            lifecycle = "active"
        metadata: dict[str, Any] = {
            "identifier": identifier,
            "title": title,
            "state": state_name,
            "state_type": state_type,
            "status": "archived" if archived else state_type,
            "lifecycle": lifecycle,
            "priority": priority,
            "assignee": assignee_label,
            "project": project_name,
            "due_at": due_date,
            "timestamp": updated_at,
            "url": url,
            "snippet": snippet,
        }
        if parse_date_only_iso(due_date) is not None:
            metadata["all_day"] = True
        return InboxItem(
            source=self.name,
            item_id=issue_id,
            kind="linear_issue",
            snapshot_hash=snapshot_hash,
            metadata=metadata,
        )

    def _fetch_issues_page(
        self, arguments: dict[str, Any], call_id: str
    ) -> tuple[list[dict[str, Any]] | None, bool, str, str | None]:
        try:
            response = self._connector.call_readonly(LINEAR_LIST_ISSUES_TOOL, arguments, call_id)
        except Exception as exc:
            return None, False, "", f"{type(exc).__name__}: {exc}"

        error = extract_connector_error(response)
        if error is not None:
            return None, False, "", error

        raw_issues, has_next, end_cursor = _extract_issues_page(response)
        if raw_issues is None:
            return None, False, "", "INVALID_RESPONSE: issues list is missing"
        return raw_issues, has_next, end_cursor, None

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll Linear issues with bounded cursor pagination into stable-hash InboxItems."""
        self.last_poll_truncated = False
        denied = enforce_readonly_allowlist(LINEAR_LIST_ISSUES_TOOL)
        if denied is not None:
            return [], extract_connector_error(denied)

        now_ts = int(self._clock.now_utc().astimezone(UTC).timestamp())
        resolved_assignee, resolve_err = self._resolve_assignee_id(now_ts)
        if resolve_err is not None:
            return [], resolve_err

        effective_cap = max(self._max_results, self._max_total_items)
        base_arguments: dict[str, Any] = {
            "first": min(self._max_results, effective_cap),
            "include_transitions": False,
        }
        if resolved_assignee:
            base_arguments["assignee_id"] = resolved_assignee
        if self._project_id:
            base_arguments["project_id"] = self._project_id
        if self._extra_params:
            base_arguments.update(self._extra_params)
        if self._connector_alias is not None:
            base_arguments["connector_alias"] = self._connector_alias

        inbox_items: list[InboxItem] = []
        seen_ids: set[str] = set()
        seen_cursors: set[str] = set()
        cursor = ""
        truncated = False

        for page_index in range(self._max_pages):
            arguments = dict(base_arguments)
            if cursor:
                arguments["after"] = cursor
            call_id = (
                f"{self.name}-list-issues-{now_ts}"
                if page_index == 0
                else f"{self.name}-list-issues-{now_ts}-p{page_index + 1}"
            )
            raw_issues, has_next, end_cursor, page_err = self._fetch_issues_page(arguments, call_id)
            if page_err is not None or raw_issues is None:
                if page_index > 0:
                    self.last_poll_truncated = True
                    return inbox_items, page_err
                return [], page_err

            for raw in raw_issues:
                _, state_type = _extract_state(raw.get("state"))
                if self._exclude_completed and state_type.lower() in _COMPLETED_STATE_TYPES:
                    continue
                issue_id = str(raw.get("id") or "").strip()
                if not issue_id or issue_id in seen_ids:
                    continue
                if len(inbox_items) >= effective_cap:
                    truncated = True
                    break
                item = self._normalize_raw_issue(raw)
                if item is not None:
                    seen_ids.add(issue_id)
                    inbox_items.append(item)

            if truncated:
                break

            if not has_next or not end_cursor or end_cursor in seen_cursors:
                break
            if len(inbox_items) >= effective_cap or page_index + 1 >= self._max_pages:
                truncated = True
                break
            seen_cursors.add(end_cursor)
            cursor = end_cursor

        self.last_poll_truncated = truncated
        return inbox_items, None

    def refetch_items(self, item_ids: list[str]) -> RefetchResult:
        """Refetch vanished Linear issue IDs under the read-only allowlist."""
        now_ts = int(self._clock.now_utc().astimezone(UTC).timestamp())
        return refetch_connector_items(
            connector=self._connector,
            tool=LINEAR_GET_ISSUE_TOOL,
            connector_alias=self._connector_alias,
            item_ids=item_ids,
            call_id_prefix=f"{self.name}-get-issue",
            build_arguments=lambda item_id: {"issue_id": item_id},
            extract_single=_extract_single_issue,
            normalize_raw=self._normalize_raw_issue,
            missing_payload_error="INVALID_RESPONSE: missing issue payload",
            now_ts=now_ts,
            is_deleted_response=_is_null_issue_response,
        )
