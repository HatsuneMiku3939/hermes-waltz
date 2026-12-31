"""Read-only Google Calendar Inbox source adapter."""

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
from waltz.kernel.schedule import parse_date_only_iso
from waltz.sources.connector_helpers import (
    poll_paginated_connector,
    refetch_connector_items,
    resolve_connector_alias,
    unwrap_single_item_envelope,
)
from waltz.sources.connector_port import (
    ConnectorPort,
    normalize_connector_tool_name,
)

GOOGLECALENDAR_EVENTS_LIST_TOOL = normalize_connector_tool_name("googlecalendar", "EVENTS_LIST")
GOOGLECALENDAR_EVENTS_GET_TOOL = normalize_connector_tool_name("googlecalendar", "EVENTS_GET")
MAX_ATTENDEES = 15


def _extract_event_time(value: Any) -> str:
    """Extract ISO dateTime or all-day date string from a Google Calendar time object."""
    if isinstance(value, dict):
        return str(value.get("dateTime") or value.get("date") or "")
    if isinstance(value, str):
        return value
    return ""


def _extract_person_label(value: Any) -> str:
    """Extract an email or displayName string from a Google Calendar person object."""
    if isinstance(value, dict):
        raw = value.get("email") or value.get("displayName") or ""
        return str(raw).strip() if raw is not None else ""
    if isinstance(value, str):
        return value.strip()
    return ""


def _extract_attendees(raw_attendees: Any) -> list[str]:
    """Extract up to MAX_ATTENDEES normalized attendee labels."""
    if not isinstance(raw_attendees, list):
        return []
    attendees: list[str] = []
    for entry in raw_attendees:
        if len(attendees) >= MAX_ATTENDEES:
            break
        label = _extract_person_label(entry)
        if label:
            attendees.append(label)
    return attendees


def _dedupe_participants(organizer: str, attendees: list[str]) -> list[str]:
    """Combine organizer and attendees preserving order with case-insensitive dedup."""
    participants: list[str] = []
    seen: set[str] = set()
    for candidate in [organizer, *attendees]:
        cleaned = candidate.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        participants.append(cleaned)
    return participants


def _extract_single_event(response: Any) -> dict[str, Any] | None:
    """Extract a single event dict from hosted connector single-item response envelopes."""
    return unwrap_single_item_envelope(response, envelope_key="event", id_keys=("id",))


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
        connector_alias: str | None = None,
        max_pages: int = 5,
        max_total_items: int = 50,
        track_vanished: bool = True,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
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
        self._connector_alias, self._extra_params = resolve_connector_alias(
            connector_alias, extra_params
        )
        self.track_vanished: bool = bool(track_vanished)
        self.max_refetch_per_poll: int = max(1, int(max_refetch_per_poll))
        self.last_poll_truncated: bool = False

    def _normalize_raw_event(self, raw: dict[str, Any]) -> InboxItem | None:
        """Normalize a raw Google Calendar event dict into an InboxItem."""
        event_id = str(raw.get("id") or "").strip()
        if not event_id:
            return None
        updated = str(raw.get("updated") or "")
        status = str(raw.get("status") or "")
        summary = str(raw.get("summary") or "")
        location = str(raw.get("location") or "")
        has_location = bool(location.strip())
        start = _extract_event_time(raw.get("start"))
        end = _extract_event_time(raw.get("end"))
        organizer = _extract_person_label(raw.get("organizer"))
        attendees = _extract_attendees(raw.get("attendees"))
        participants = _dedupe_participants(organizer, attendees)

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
        lifecycle = "cancelled" if status.strip().lower() in {"cancelled", "canceled"} else "active"
        metadata: dict[str, Any] = {
            "summary": summary,
            "status": status,
            "lifecycle": lifecycle,
            "start": start,
            "end": end,
            "location": location,
            "has_location": has_location,
            "organizer": organizer,
            "attendees": attendees,
            "participants": participants,
        }
        if parse_date_only_iso(start) is not None:
            metadata["all_day"] = True
        return InboxItem(
            source=self.name,
            item_id=event_id,
            kind="calendar_event",
            snapshot_hash=snapshot_hash,
            metadata=metadata,
        )

    @property
    def lookahead_hours(self) -> int:
        """Return the configured lookahead window in hours."""
        return self._lookahead_hours

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll upcoming calendar events across bounded pages into stable-hash InboxItems."""
        self.last_poll_truncated = False
        now_utc = self._clock.now_utc().astimezone(UTC)
        end_utc = now_utc + timedelta(hours=self._lookahead_hours)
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
        if self._connector_alias is not None:
            base_arguments["connector_alias"] = self._connector_alias

        items, err, truncated = poll_paginated_connector(
            connector=self._connector,
            tool=GOOGLECALENDAR_EVENTS_LIST_TOOL,
            base_arguments=base_arguments,
            call_id_prefix=f"{self.name}-events-list",
            page_token_param="pageToken",
            items_key="items",
            extract_raw_id=lambda raw: str(raw.get("id") or "").strip(),
            normalize_raw=self._normalize_raw_event,
            max_pages=self._max_pages,
            effective_cap=max(self._max_results, self._max_total_items),
            now_ts=int(now_utc.timestamp()),
        )
        self.last_poll_truncated = truncated
        return items, err

    def refetch_items(self, item_ids: list[str]) -> RefetchResult:
        """Refetch vanished Google Calendar event IDs under the read-only allowlist."""
        now_ts = int(self._clock.now_utc().astimezone(UTC).timestamp())
        return refetch_connector_items(
            connector=self._connector,
            tool=GOOGLECALENDAR_EVENTS_GET_TOOL,
            connector_alias=self._connector_alias,
            item_ids=item_ids,
            call_id_prefix=f"{self.name}-events-get",
            build_arguments=lambda item_id: {
                "calendar_id": self._calendar_id,
                "event_id": item_id,
            },
            extract_single=_extract_single_event,
            normalize_raw=self._normalize_raw_event,
            missing_payload_error="INVALID_RESPONSE: missing event payload",
            now_ts=now_ts,
        )
