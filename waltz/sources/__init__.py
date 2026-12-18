"""Customizable read-only Inbox sources for Hermes Waltz."""

from __future__ import annotations

from waltz.sources.connector_port import (
    READONLY_ACTION_VERBS,
    READONLY_CONNECTOR_ALLOWLIST,
    WRITE_ACTION_VERBS,
    ConnectorPort,
    enforce_generic_readonly,
    enforce_readonly_allowlist,
    extract_connector_error,
    is_readonly_connector_tool,
    normalize_connector_tool_name,
)
from waltz.sources.device_port import (
    PHONE_CALENDAR_TOOL,
    PHONE_LOOKAHEAD_HOURS_MAX,
    PHONE_REMINDERS_TOOL,
    READONLY_DEVICE_ALLOWLIST,
    DevicePort,
    enforce_device_allowlist,
)
from waltz.sources.generic_connector import GenericConnectorSource
from waltz.sources.gmail import DEFAULT_GMAIL_QUERY, GMAIL_FETCH_EMAILS_TOOL, GmailSource
from waltz.sources.googlecalendar import (
    GOOGLECALENDAR_EVENTS_LIST_TOOL,
    GoogleCalendarSource,
)
from waltz.sources.phone import PhoneCalendarSource, PhoneRemindersSource
from waltz.sources.registry import SourceFactory, SourceRegistry
from waltz.sources.weather import OpenMeteoWeatherSource

__all__ = [
    "ConnectorPort",
    "DevicePort",
    "DEFAULT_GMAIL_QUERY",
    "GMAIL_FETCH_EMAILS_TOOL",
    "GOOGLECALENDAR_EVENTS_LIST_TOOL",
    "PHONE_CALENDAR_TOOL",
    "PHONE_LOOKAHEAD_HOURS_MAX",
    "PHONE_REMINDERS_TOOL",
    "READONLY_DEVICE_ALLOWLIST",
    "GenericConnectorSource",
    "GmailSource",
    "GoogleCalendarSource",
    "OpenMeteoWeatherSource",
    "PhoneCalendarSource",
    "PhoneRemindersSource",
    "READONLY_ACTION_VERBS",
    "READONLY_CONNECTOR_ALLOWLIST",
    "SourceFactory",
    "SourceRegistry",
    "WRITE_ACTION_VERBS",
    "enforce_device_allowlist",
    "enforce_generic_readonly",
    "enforce_readonly_allowlist",
    "extract_connector_error",
    "is_readonly_connector_tool",
    "normalize_connector_tool_name",
]
