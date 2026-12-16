"""Read-only Google Calendar Inbox source adapter."""

from __future__ import annotations

from datetime import UTC, timedelta
from typing import Any

from waltz.kernel.models import InboxItem, compute_snapshot_hash
from waltz.kernel.ports import Clock, SystemClock
from waltz.sources.connector_port import (
    ConnectorPort,
    enforce_readonly_allowlist,
    extract_connector_error,
    normalize_connector_tool_name,
)

GOOGLECALENDAR_EVENTS_LIST_TOOL = normalize_connector_tool_name("googlecalendar", "EVENTS_LIST")


def _extract_event_time(value: Any) -> str:
    """Extract ISO dateTime or all-day date string from a Google Calendar time object."""
    if isinstance(value, dict):
        return str(value.get("dateTime") or value.get("date") or "")
    if isinstance(value, str):
        return value
    return ""


class GoogleCalendarSource:
    """Read-only Google Calendar source backed by a ConnectorPort."""

    def __init__(
        self,
        connector: ConnectorPort,
        clock: Clock | None = None,
        calendar_id: str = "primary",
        lookahead_hours: int = 24,
        max_results: int = 10,
        single_events: bool = True,
        order_by: str | None = "startTime",
        extra_params: dict[str, Any] | None = None,
        *,
        max_pages: int = 5,
        max_total_items: int = 50,
        name: str = "googlecalendar",
    ) -> None:
        self.name = name
        self._connector = connector
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._calendar_id = calendar_id
        self._lookahead_hours = lookahead_hours
        self._max_results = max_results
        self._max_pages = max(1, int(max_pages))
        self._max_total_items = max(1, int(max_total_items))
        self._single_events = single_events
        self._order_by = order_by
        self._extra_params: dict[str, Any] = dict(extra_params) if extra_params else {}
        self.last_poll_truncated: bool = False

    @property
    def lookahead_hours(self) -> int:
        """Return the configured lookahead window in hours."""
        return self._lookahead_hours

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll upcoming calendar events across bounded pages into stable-hash InboxItems."""
        self.last_poll_truncated = False
        denied = enforce_readonly_allowlist(GOOGLECALENDAR_EVENTS_LIST_TOOL)
        if denied is not None:
            return [], extract_connector_error(denied)

        now_utc = self._clock.now_utc().astimezone(UTC)
        end_utc = now_utc + timedelta(hours=self._lookahead_hours)
        effective_cap = max(self._max_results, self._max_total_items)
        base_arguments: dict[str, Any] = {
            "calendarId": self._calendar_id,
            "timeMin": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "timeMax": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "maxResults": self._max_results,
        }
        if self._single_events:
            base_arguments["singleEvents"] = True
            if self._order_by:
                base_arguments["orderBy"] = self._order_by
        if self._extra_params:
            base_arguments.update(self._extra_params)

        inbox_items: list[InboxItem] = []
        seen_ids: set[str] = set()
        seen_tokens: set[str] = set()
        page_token = ""

        for page_index in range(self._max_pages):
            arguments = dict(base_arguments)
            if page_token:
                arguments["pageToken"] = page_token
            call_id = (
                f"{self.name}-events-list-{int(now_utc.timestamp())}"
                if page_index == 0
                else f"{self.name}-events-list-{int(now_utc.timestamp())}-p{page_index + 1}"
            )

            try:
                response = self._connector.call_readonly(
                    GOOGLECALENDAR_EVENTS_LIST_TOOL,
                    arguments,
                    call_id,
                )
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {exc}"
                if page_index > 0:
                    self.last_poll_truncated = True
                    return inbox_items, err_msg
                return [], err_msg

            error = extract_connector_error(response)
            if error is not None:
                if page_index > 0:
                    self.last_poll_truncated = True
                    return inbox_items, error
                return [], error

            data = response.get("response", {}).get("data", {})
            raw_items = data.get("items", []) if isinstance(data, dict) else []
            if not isinstance(raw_items, list):
                err_msg = "INVALID_RESPONSE: items is not a list"
                if page_index > 0:
                    self.last_poll_truncated = True
                    return inbox_items, err_msg
                return [], err_msg

            for raw in raw_items:
                if not isinstance(raw, dict):
                    continue
                event_id = str(raw.get("id") or "").strip()
                if not event_id or event_id in seen_ids:
                    continue
                if len(inbox_items) >= effective_cap:
                    self.last_poll_truncated = True
                    break

                seen_ids.add(event_id)
                updated = str(raw.get("updated") or "")
                status = str(raw.get("status") or "")
                summary = str(raw.get("summary") or "")
                location = str(raw.get("location") or "")
                has_location = bool(location.strip())
                start = _extract_event_time(raw.get("start"))
                end = _extract_event_time(raw.get("end"))

                stable_fields = {
                    "id": event_id,
                    "updated": updated,
                    "status": status,
                    "start": start,
                    "end": end,
                    "summary": summary,
                    "has_location": has_location,
                }
                snapshot_hash = compute_snapshot_hash(stable_fields)
                inbox_items.append(
                    InboxItem(
                        source=self.name,
                        item_id=event_id,
                        kind="calendar_event",
                        snapshot_hash=snapshot_hash,
                        metadata={
                            "summary": summary,
                            "start": start,
                            "end": end,
                            "location": location,
                            "has_location": has_location,
                        },
                    )
                )

            if self.last_poll_truncated:
                break

            raw_next_token = (
                (data.get("nextPageToken") or data.get("next_page_token"))
                if isinstance(data, dict)
                else None
            )
            next_token = raw_next_token.strip() if isinstance(raw_next_token, str) else ""
            if not next_token or next_token in seen_tokens:
                break
            if len(inbox_items) >= effective_cap or page_index + 1 >= self._max_pages:
                self.last_poll_truncated = True
                break

            seen_tokens.add(next_token)
            page_token = next_token

        return inbox_items, None
