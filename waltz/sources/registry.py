"""Config-driven registry for built-in and custom read-only Inbox sources."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from waltz.kernel.models import DEFAULT_MAX_REFETCH_PER_POLL
from waltz.kernel.ports import Clock, SourceAdapter
from waltz.sources.connector_port import ConnectorPort
from waltz.sources.device_port import DevicePort
from waltz.sources.generic_connector import GenericConnectorSource
from waltz.sources.generic_mcp import GenericMcpSource
from waltz.sources.generic_plugin import GenericPluginSource
from waltz.sources.gmail import DEFAULT_GMAIL_QUERY, GmailSource
from waltz.sources.googlecalendar import GoogleCalendarSource
from waltz.sources.mcp_port import McpToolPort
from waltz.sources.phone import PhoneCalendarSource, PhoneRemindersSource
from waltz.sources.plugin_port import PluginToolPort

SourceFactory = Callable[..., SourceAdapter]


def _build_googlecalendar(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    if connector is None:
        raise ValueError("Source 'googlecalendar' requires a ConnectorPort instance.")
    single_events = bool(config.get("single_events", True))
    if "order_by" in config:
        raw_order = config["order_by"]
        order_by = None if raw_order in (None, "") else str(raw_order)
    else:
        order_by = "startTime"
    raw_extra = config.get("extra_params")
    extra_params = dict(raw_extra) if isinstance(raw_extra, dict) else None
    track_vanished = bool(config.get("track_vanished", True))
    max_refetch_per_poll = int(config.get("max_refetch_per_poll", DEFAULT_MAX_REFETCH_PER_POLL))
    return GoogleCalendarSource(
        connector=connector,
        clock=clock,
        calendar_id=str(config.get("calendar_id", "primary")),
        lookahead_hours=int(config.get("lookahead_hours", 24)),
        max_results=int(config.get("max_results", 10)),
        single_events=single_events,
        order_by=order_by,
        extra_params=extra_params,
        track_vanished=track_vanished,
        max_refetch_per_poll=max_refetch_per_poll,
        name=str(config.get("name", "googlecalendar")),
    )


def _build_gmail(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    if connector is None:
        raise ValueError("Source 'gmail' requires a ConnectorPort instance.")
    if "query" in config:
        raw_query = config["query"]
        query = None if raw_query in (None, "") else str(raw_query)
    else:
        query = DEFAULT_GMAIL_QUERY
    raw_extra = config.get("extra_params")
    extra_params = dict(raw_extra) if isinstance(raw_extra, dict) else None
    track_vanished = bool(config.get("track_vanished", False))
    max_refetch_per_poll = int(config.get("max_refetch_per_poll", DEFAULT_MAX_REFETCH_PER_POLL))
    return GmailSource(
        connector=connector,
        clock=clock,
        user_id=str(config.get("user_id", "me")),
        max_results=int(config.get("max_results", 10)),
        query=query,
        extra_params=extra_params,
        track_vanished=track_vanished,
        max_refetch_per_poll=max_refetch_per_poll,
        name=str(config.get("name", "gmail")),
    )


def _build_connector(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    if connector is None:
        raise ValueError("Source 'connector' requires a ConnectorPort instance.")
    raw_tool = config.get("tool")
    if not isinstance(raw_tool, str) or not raw_tool.strip():
        raise ValueError("Source 'connector' requires a non-empty 'tool' string.")
    raw_name = config.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError("Source 'connector' requires a non-empty 'name' string.")
    raw_params = config.get("params")
    params = dict(raw_params) if isinstance(raw_params, dict) else None
    return GenericConnectorSource(
        connector=connector,
        tool=raw_tool.strip(),
        name=raw_name.strip(),
        params=params,
        items_path=str(config.get("items_path", "") or ""),
        id_field=str(config.get("id_field", "id") or "id"),
        title_field=str(config.get("title_field", "title") or "title"),
        timestamp_field=str(config.get("timestamp_field", "") or ""),
        snippet_field=str(config.get("snippet_field", "") or ""),
        thread_field=str(config.get("thread_field", "") or ""),
        participants_field=str(config.get("participants_field", "") or ""),
        due_field=str(config.get("due_field", "") or ""),
        clock=clock,
    )


def _build_mcp(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
    mcp_port: McpToolPort | None,
) -> SourceAdapter:
    del connector
    if mcp_port is None:
        raise ValueError("Source 'mcp' requires an McpToolPort instance.")
    raw_server = config.get("server")
    if not isinstance(raw_server, str) or not raw_server.strip():
        raise ValueError("Source 'mcp' requires a non-empty 'server' string.")
    raw_tool = config.get("tool")
    if not isinstance(raw_tool, str) or not raw_tool.strip():
        raise ValueError("Source 'mcp' requires a non-empty 'tool' string.")
    raw_name = config.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError("Source 'mcp' requires a non-empty 'name' string.")
    raw_params = config.get("params")
    params = dict(raw_params) if isinstance(raw_params, dict) else None
    return GenericMcpSource(
        mcp_port=mcp_port,
        server=raw_server.strip(),
        tool=raw_tool.strip(),
        name=raw_name.strip(),
        params=params,
        items_path=str(config.get("items_path", "") or ""),
        id_field=str(config.get("id_field", "id") or "id"),
        title_field=str(config.get("title_field", "title") or "title"),
        timestamp_field=str(config.get("timestamp_field", "") or ""),
        snippet_field=str(config.get("snippet_field", "") or ""),
        thread_field=str(config.get("thread_field", "") or ""),
        participants_field=str(config.get("participants_field", "") or ""),
        due_field=str(config.get("due_field", "") or ""),
        clock=clock,
    )


def _build_plugin(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
    plugin_port: PluginToolPort | None,
) -> SourceAdapter:
    del connector
    if plugin_port is None:
        raise ValueError("Source 'plugin' requires a PluginToolPort instance.")
    raw_tool = config.get("tool")
    if not isinstance(raw_tool, str) or not raw_tool.strip():
        raise ValueError("Source 'plugin' requires a non-empty 'tool' string.")
    raw_name = config.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError("Source 'plugin' requires a non-empty 'name' string.")
    raw_params = config.get("params")
    params = dict(raw_params) if isinstance(raw_params, dict) else None
    return GenericPluginSource(
        plugin_port=plugin_port,
        tool=raw_tool.strip(),
        name=raw_name.strip(),
        params=params,
        items_path=str(config.get("items_path", "") or ""),
        id_field=str(config.get("id_field", "id") or "id"),
        title_field=str(config.get("title_field", "title") or "title"),
        timestamp_field=str(config.get("timestamp_field", "") or ""),
        snippet_field=str(config.get("snippet_field", "") or ""),
        thread_field=str(config.get("thread_field", "") or ""),
        participants_field=str(config.get("participants_field", "") or ""),
        due_field=str(config.get("due_field", "") or ""),
        clock=clock,
    )


def _build_phone_reminders(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
    device: DevicePort | None,
) -> SourceAdapter:
    del connector
    if device is None:
        raise ValueError("Source 'phone_reminders' requires a DevicePort instance.")
    return PhoneRemindersSource(
        device=device,
        clock=clock,
        include_undated=bool(config.get("include_undated", True)),
        max_results=int(config.get("max_results", 20)),
        wait_seconds=int(config.get("wait_seconds", 10)),
        status=str(config.get("status", "incomplete")),
        name=str(config.get("name", "phone_reminders")),
    )


def _build_phone_calendar(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
    device: DevicePort | None,
) -> SourceAdapter:
    del connector
    if device is None:
        raise ValueError("Source 'phone_calendar' requires a DevicePort instance.")
    return PhoneCalendarSource(
        device=device,
        clock=clock,
        lookahead_hours=int(config.get("lookahead_hours", 24)),
        max_results=int(config.get("max_results", 20)),
        wait_seconds=int(config.get("wait_seconds", 10)),
        name=str(config.get("name", "phone_calendar")),
    )


class SourceRegistry:
    """Maps source type names to factories without mandating any specific source."""

    def __init__(self, *, register_builtins: bool = True) -> None:
        self._factories: dict[str, SourceFactory] = {}
        self._needs_device: set[str] = set()
        self._needs_mcp_port: set[str] = set()
        self._needs_plugin_port: set[str] = set()
        if register_builtins:
            self.register("googlecalendar", _build_googlecalendar)
            self.register("gmail", _build_gmail)
            self.register("connector", _build_connector)
            self.register("mcp", _build_mcp, needs_mcp_port=True)
            self.register("plugin", _build_plugin, needs_plugin_port=True)
            self.register("phone_reminders", _build_phone_reminders, needs_device=True)
            self.register("phone_calendar", _build_phone_calendar, needs_device=True)

    def register(
        self,
        source_type: str,
        factory: SourceFactory,
        *,
        needs_device: bool = False,
        needs_mcp_port: bool = False,
        needs_plugin_port: bool = False,
    ) -> None:
        """Register or override a source factory under a normalized type name."""
        key = source_type.strip().lower()
        if not key:
            raise ValueError("source_type must be a non-empty string")
        self._factories[key] = factory
        if needs_device:
            self._needs_device.add(key)
        else:
            self._needs_device.discard(key)
        if needs_mcp_port:
            self._needs_mcp_port.add(key)
        else:
            self._needs_mcp_port.discard(key)
        if needs_plugin_port:
            self._needs_plugin_port.add(key)
        else:
            self._needs_plugin_port.discard(key)

    def available_types(self) -> tuple[str, ...]:
        """Return all registered source type names in sorted order."""
        return tuple(sorted(self._factories))

    def build(
        self,
        spec: str | dict[str, Any],
        *,
        connector: ConnectorPort | None = None,
        clock: Clock | None = None,
        device: DevicePort | None = None,
        mcp_port: McpToolPort | None = None,
        plugin_port: PluginToolPort | None = None,
    ) -> SourceAdapter:
        """Instantiate one SourceAdapter from a string name or config dict."""
        if isinstance(spec, str):
            source_type = spec.strip().lower()
            config: dict[str, Any] = {}
        elif isinstance(spec, dict):
            raw_type = spec.get("type")
            if not isinstance(raw_type, str) or not raw_type.strip():
                raise ValueError("Source spec dict must include a non-empty string 'type'.")
            source_type = raw_type.strip().lower()
            config = {k: v for k, v in spec.items() if k != "type"}
        else:
            raise TypeError(f"Source spec must be str or dict, got {type(spec).__name__}")

        factory = self._factories.get(source_type)
        if factory is None:
            available = ", ".join(self.available_types())
            raise ValueError(f"Unknown source type: {source_type!r}. Available: {available}")

        if source_type in self._needs_device:
            if device is None:
                raise ValueError(f"Source '{source_type}' requires a DevicePort instance.")
            return factory(config, connector, clock, device)
        if source_type in self._needs_mcp_port:
            if mcp_port is None:
                raise ValueError(f"Source '{source_type}' requires an McpToolPort instance.")
            return factory(config, connector, clock, mcp_port)
        if source_type in self._needs_plugin_port:
            if plugin_port is None:
                raise ValueError(f"Source '{source_type}' requires a PluginToolPort instance.")
            return factory(config, connector, clock, plugin_port)
        return factory(config, connector, clock)

    def build_many(
        self,
        specs: Iterable[str | dict[str, Any]],
        *,
        connector: ConnectorPort | None = None,
        clock: Clock | None = None,
        device: DevicePort | None = None,
        mcp_port: McpToolPort | None = None,
        plugin_port: PluginToolPort | None = None,
    ) -> list[SourceAdapter]:
        """Instantiate an ordered list of SourceAdapters (empty list is valid)."""
        return [
            self.build(
                spec,
                connector=connector,
                clock=clock,
                device=device,
                mcp_port=mcp_port,
                plugin_port=plugin_port,
            )
            for spec in specs
        ]
