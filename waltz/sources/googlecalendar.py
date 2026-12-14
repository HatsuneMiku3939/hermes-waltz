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
        name: str = "googlecalendar",
    ) -> None:
        self.name = name
        self._connector = connector
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._calendar_id = calendar_id
        self._lookahead_hours = lookahead_hours
        self._max_results = max_results
        self._single_events = single_events
        self._order_by = order_by
        self._extra_params: dict[str, Any] = dict(extra_params) if extra_params else {}

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll upcoming calendar events and normalize into stable-hash InboxItems."""
        denied = enforce_readonly_allowlist(GOOGLECALENDAR_EVENTS_LIST_TOOL)
        if denied is not None:
            return [], extract_connector_error(denied)

        now_utc = self._clock.now_utc().astimezone(UTC)
        end_utc = now_utc + timedelta(hours=self._lookahead_hours)
        arguments: dict[str, Any] = {
            "calendarId": self._calendar_id,
            "timeMin": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "timeMax": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "maxResults": self._max_results,
        }
        if self._single_events:
            arguments["singleEvents"] = True
            if self._order_by:
                arguments["orderBy"] = self._order_by
        if self._extra_params:
            arguments.update(self._extra_params)
        call_id = f"{self.name}-events-list-{int(now_utc.timestamp())}"

        try:
            response = self._connector.call_readonly(
                GOOGLECALENDAR_EVENTS_LIST_TOOL,
                arguments,
                call_id,
            )
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"

        error = extract_connector_error(response)
        if error is not None:
            return [], error

        data = response.get("response", {}).get("data", {})
        raw_items = data.get("items", []) if isinstance(data, dict) else []
        if not isinstance(raw_items, list):
            return [], "INVALID_RESPONSE: items is not a list"

        inbox_items: list[InboxItem] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            event_id = str(raw.get("id") or "").strip()
            if not event_id:
                continue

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

        return inbox_items, None
