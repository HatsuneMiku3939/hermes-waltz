"""Read-only Apple Reminders and Calendar Inbox sources backed by a PluginToolPort."""

from __future__ import annotations

from datetime import UTC, timedelta
from typing import Any

from waltz.kernel.models import InboxItem, compute_snapshot_hash
from waltz.kernel.ports import Clock, SystemClock
from waltz.kernel.schedule import parse_date_only_iso
from waltz.sources.item_mapping import MAX_SNIPPET_LENGTH as MAX_SNIPPET_LENGTH
from waltz.sources.plugin_port import PluginToolPort, validate_plugin_tool_policy

PHONE_REMINDERS_TOOL = "mobile_reminders_list"
PHONE_CALENDAR_TOOL = "mobile_calendar_events"
READONLY_PHONE_TOOLS: frozenset[str] = frozenset(
    {
        PHONE_REMINDERS_TOOL,
        PHONE_CALENDAR_TOOL,
    }
)
PHONE_LOOKAHEAD_HOURS_MAX = 744


def _extract_error(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return f"INVALID_RESPONSE: expected dict, got {type(payload).__name__}"

    status = str(payload.get("status") or "").strip().lower()
    inner = payload.get("result")
    if status == "succeeded" and isinstance(inner, dict):
        inner_status = str(inner.get("status") or "").strip().lower()
        if inner_status:
            status = inner_status

    err = payload.get("error")
    if err is None and isinstance(inner, dict):
        err = inner.get("error")
        if err is None and status != "succeeded":
            err = inner.get("message")
    if err is not None:
        if isinstance(err, dict):
            code = str(err.get("code") or "").strip()
            message = str(err.get("message") or "").strip()
            detail = f"{code}: {message}" if code and message else code or message or "DEVICE_ERROR"
        else:
            detail = str(err)
        if status and status != "succeeded":
            return f"DEVICE_{status.upper()}: {detail}"
        return detail

    if status == "succeeded":
        return None
    if status in {"pending", "running", "expired"}:
        return "DEVICE_PENDING: phone request did not complete (device asleep or unreachable)"
    label = status.upper() if status else "FAILED"
    message = str(payload.get("message") or "").strip()
    return f"DEVICE_{label}: {message}" if message else f"DEVICE_{label}: phone request failed"


def _call_phone_tool(
    plugin_port: PluginToolPort,
    tool_name: str,
    arguments: dict[str, Any],
    call_id: str,
) -> tuple[dict[str, Any] | None, str | None]:
    denied = validate_plugin_tool_policy(tool_name, builtin_allowlist=READONLY_PHONE_TOOLS)
    if denied is not None:
        return None, _extract_error(denied)
    try:
        payload = plugin_port.call_readonly(tool_name, arguments, call_id)
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"
    error = _extract_error(payload)
    if error is not None:
        return None, error
    return payload, None


def _extract_list(payload: dict[str, Any], *keys: str) -> tuple[list[Any], str | None]:
    containers: list[dict[str, Any]] = [payload]
    inner = payload.get("result")
    if isinstance(inner, dict):
        containers.append(inner)
        inner_data = inner.get("data")
        if isinstance(inner_data, dict):
            containers.append(inner_data)
    data = payload.get("data")
    if isinstance(data, dict):
        containers.append(data)
    raw = None
    for key in keys:
        for container in containers:
            raw = container.get(key)
            if raw is not None:
                break
        if raw is not None:
            break
    if raw is None:
        return [], None
    if not isinstance(raw, list):
        return [], f"INVALID_RESPONSE: {keys[0]} is not a list"
    return raw, None


def _extract_event_time(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("dateTime") or value.get("date") or "")
    if isinstance(value, str):
        return value
    return ""


class PhoneRemindersSource:
    """Read-only Apple Reminders source backed by a PluginToolPort."""

    def __init__(
        self,
        plugin_port: PluginToolPort,
        clock: Clock | None = None,
        *,
        include_undated: bool = True,
        max_results: int = 20,
        wait_seconds: int = 10,
        status: str = "incomplete",
        max_snippet_length: int = MAX_SNIPPET_LENGTH,
        name: str = "phone_reminders",
    ) -> None:
        self.name = name
        self._plugin_port = plugin_port
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._include_undated = bool(include_undated)
        self._max_results = max(1, min(100, int(max_results)))
        self._wait_seconds = max(0, min(20, int(wait_seconds)))
        self._status = status
        self._max_snippet_length = max(0, int(max_snippet_length))

    def poll(self) -> tuple[list[InboxItem], str | None]:
        now_utc = self._clock.now_utc().astimezone(UTC)
        arguments = {
            "status": self._status,
            "include_undated": self._include_undated,
            "limit": self._max_results,
            "offset": 0,
            "wait_seconds": self._wait_seconds,
            "notify_when_ready": False,
        }
        payload, error = _call_phone_tool(
            self._plugin_port,
            PHONE_REMINDERS_TOOL,
            arguments,
            f"{self.name}-reminders-{int(now_utc.timestamp())}",
        )
        if error is not None or payload is None:
            return [], error
        raw_items, error = _extract_list(payload, "reminders")
        if error is not None:
            return [], error

        inbox_items: list[InboxItem] = []
        seen_ids: set[str] = set()
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            item_id = str(raw.get("id") or "").strip()
            if not item_id or item_id in seen_ids:
                continue
            if len(inbox_items) >= self._max_results:
                break
            seen_ids.add(item_id)

            title = str(raw.get("title") or "")
            due = str(raw.get("due") or "")
            due_date = str(raw.get("due_date") or "")
            all_day = bool(raw.get("all_day", False))
            due_at = (due_date or due) if all_day else (due or due_date)
            timestamp = due or due_date
            notes = str(raw.get("notes") or "")
            list_name = str(raw.get("list") or "")
            list_id = str(raw.get("list_id") or "")
            raw_priority = raw.get("priority")
            priority = "" if raw_priority is None else str(raw_priority)
            snippet = (notes or list_name)[: self._max_snippet_length]
            is_completed = (
                bool(raw.get("completed"))
                or str(raw.get("status") or "").strip().lower() == "completed"
            )
            lifecycle = "completed" if is_completed else "active"
            rem_stable: dict[str, Any] = {
                "id": item_id,
                "title": title,
                "timestamp": timestamp,
                "list": list_name,
                "list_id": list_id,
                "priority": priority,
                "all_day": all_day,
            }
            if lifecycle != "active":
                rem_stable["lifecycle"] = lifecycle
            snapshot_hash = compute_snapshot_hash(rem_stable)
            inbox_items.append(
                InboxItem(
                    source=self.name,
                    item_id=item_id,
                    kind="reminder",
                    snapshot_hash=snapshot_hash,
                    metadata={
                        "title": title,
                        "due_at": due_at,
                        "timestamp": timestamp,
                        "snippet": snippet,
                        "list": list_name,
                        "list_id": list_id,
                        "notes": notes,
                        "priority": priority,
                        "due": due,
                        "due_date": due_date,
                        "all_day": all_day,
                        "lifecycle": lifecycle,
                    },
                )
            )
        return inbox_items, None


class PhoneCalendarSource:
    """Read-only Apple Calendar source backed by a PluginToolPort."""

    def __init__(
        self,
        plugin_port: PluginToolPort,
        clock: Clock | None = None,
        *,
        lookahead_hours: int = 24,
        max_results: int = 20,
        wait_seconds: int = 10,
        max_snippet_length: int = MAX_SNIPPET_LENGTH,
        name: str = "phone_calendar",
    ) -> None:
        self.name = name
        self._plugin_port = plugin_port
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._lookahead_hours = max(1, min(PHONE_LOOKAHEAD_HOURS_MAX, int(lookahead_hours)))
        self._max_results = max(1, min(100, int(max_results)))
        self._wait_seconds = max(0, min(20, int(wait_seconds)))
        self._max_snippet_length = max(0, int(max_snippet_length))
        self.last_poll_truncated: bool = False

    @property
    def lookahead_hours(self) -> int:
        """Return the configured lookahead window in hours."""
        return self._lookahead_hours

    def poll(self) -> tuple[list[InboxItem], str | None]:
        self.last_poll_truncated = False
        now_utc = self._clock.now_utc().astimezone(UTC)
        end_utc = now_utc + timedelta(hours=self._lookahead_hours)
        arguments = {
            "start": now_utc.isoformat(),
            "end": end_utc.isoformat(),
            "wait_seconds": self._wait_seconds,
            "notify_when_ready": False,
        }
        payload, error = _call_phone_tool(
            self._plugin_port,
            PHONE_CALENDAR_TOOL,
            arguments,
            f"{self.name}-calendar-{int(now_utc.timestamp())}",
        )
        if error is not None or payload is None:
            return [], error
        raw_items, error = _extract_list(payload, "events", "items")
        if error is not None:
            return [], error

        inbox_items: list[InboxItem] = []
        seen_ids: set[str] = set()
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            event_id = str(raw.get("id") or "").strip()
            if not event_id or event_id in seen_ids:
                continue
            if len(inbox_items) >= self._max_results:
                self.last_poll_truncated = True
                break
            seen_ids.add(event_id)

            summary = str(raw.get("summary") or raw.get("title") or "")
            start = _extract_event_time(raw.get("start"))
            end = _extract_event_time(raw.get("end"))
            all_day = bool(raw.get("all_day")) or parse_date_only_iso(start) is not None
            location = str(raw.get("location") or "")
            notes = str(raw.get("notes") or raw.get("description") or "")
            calendar = str(raw.get("calendar") or raw.get("calendar_title") or "")
            timestamp = start
            snippet = (location or notes or calendar)[: self._max_snippet_length]
            raw_cal_status = str(raw.get("status") or "").strip().lower()
            cal_lifecycle = "cancelled" if raw_cal_status in {"cancelled", "canceled"} else "active"
            cal_stable: dict[str, Any] = {
                "id": event_id,
                "summary": summary,
                "start": start,
                "end": end,
                "location": location,
            }
            if cal_lifecycle != "active":
                cal_stable["lifecycle"] = cal_lifecycle
            snapshot_hash = compute_snapshot_hash(cal_stable)
            cal_metadata: dict[str, Any] = {
                "summary": summary,
                "title": summary,
                "start": start,
                "end": end,
                "timestamp": timestamp,
                "snippet": snippet,
                "location": location,
                "notes": notes,
                "calendar": calendar,
                "lifecycle": cal_lifecycle,
            }
            if all_day:
                cal_metadata["all_day"] = True
            inbox_items.append(
                InboxItem(
                    source=self.name,
                    item_id=event_id,
                    kind="calendar_event",
                    snapshot_hash=snapshot_hash,
                    metadata=cal_metadata,
                )
            )
        return inbox_items, None
