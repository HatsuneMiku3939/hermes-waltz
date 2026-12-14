"""Customizable read-only Inbox sources for Hermes Waltz."""

from __future__ import annotations

from waltz.sources.connector_port import (
    READONLY_CONNECTOR_ALLOWLIST,
    ConnectorPort,
    enforce_readonly_allowlist,
    extract_connector_error,
    normalize_connector_tool_name,
)
from waltz.sources.gmail import DEFAULT_GMAIL_QUERY, GMAIL_FETCH_EMAILS_TOOL, GmailSource
from waltz.sources.googlecalendar import (
    GOOGLECALENDAR_EVENTS_LIST_TOOL,
    GoogleCalendarSource,
)
from waltz.sources.registry import SourceFactory, SourceRegistry
from waltz.sources.weather import OpenMeteoWeatherSource

__all__ = [
    "ConnectorPort",
    "DEFAULT_GMAIL_QUERY",
    "GMAIL_FETCH_EMAILS_TOOL",
    "GOOGLECALENDAR_EVENTS_LIST_TOOL",
    "GmailSource",
    "GoogleCalendarSource",
    "OpenMeteoWeatherSource",
    "READONLY_CONNECTOR_ALLOWLIST",
    "SourceFactory",
    "SourceRegistry",
    "enforce_readonly_allowlist",
    "extract_connector_error",
    "normalize_connector_tool_name",
]
