"""Read-only device port protocol and allowlist enforcement for phone sources."""

from __future__ import annotations

from typing import Any, Protocol

PHONE_REMINDERS_TOOL = "mobile_reminders_list"
PHONE_CALENDAR_TOOL = "mobile_calendar_events"
READONLY_DEVICE_ALLOWLIST: frozenset[str] = frozenset(
    {
        PHONE_REMINDERS_TOOL,
        PHONE_CALENDAR_TOOL,
    }
)
PHONE_LOOKAHEAD_HOURS_MAX = 744


class DevicePort(Protocol):
    """Read-only port for invoking mobile device connector tools."""

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]: ...


def enforce_device_allowlist(tool_name: str) -> dict[str, Any] | None:
    """Return a POLICY_DENIED error payload if tool_name is not in the device allowlist."""
    if tool_name in READONLY_DEVICE_ALLOWLIST:
        return None
    return {
        "error": {
            "code": "POLICY_DENIED",
            "message": f"Device tool '{tool_name}' is not permitted in read-only mode.",
        }
    }
