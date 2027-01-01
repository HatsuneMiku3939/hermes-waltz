"""Config-driven registry for built-in and custom read-only Inbox sources."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from waltz.kernel.models import DEFAULT_MAX_REFETCH_PER_POLL
from waltz.kernel.ports import Clock, SourceAdapter
from waltz.sources.connector_port import ConnectorPort
from waltz.sources.generic_connector import GenericConnectorSource
from waltz.sources.generic_mcp import GenericMcpSource
from waltz.sources.generic_plugin import GenericPluginSource
from waltz.sources.gmail import DEFAULT_GMAIL_QUERY, GmailSource
from waltz.sources.googlecalendar import GoogleCalendarSource
from waltz.sources.googletasks import GoogleTasksSource
from waltz.sources.item_mapping import MAX_SNIPPET_LENGTH, FieldMapping
from waltz.sources.linear import LinearSource
from waltz.sources.mcp_port import McpToolPort
from waltz.sources.notion import NotionSource
from waltz.sources.phone import PhoneCalendarSource, PhoneRemindersSource
from waltz.sources.plugin_port import PluginToolPort

SourceFactory = Callable[..., SourceAdapter]


def _extract_max_snippet_length(config: dict[str, Any]) -> int:
    """Return a validated non-negative max_snippet_length override or MAX_SNIPPET_LENGTH."""
    raw = config.get("max_snippet_length")
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    return MAX_SNIPPET_LENGTH


def _extract_hosted_connector_options(
    source_name: str,
    config: dict[str, Any],
    connector: ConnectorPort | None,
) -> tuple[ConnectorPort, dict[str, Any] | None, str | None]:
    """Validate connector presence and extract common hosted connector options."""
    if connector is None:
        raise ValueError(f"Source '{source_name}' requires a ConnectorPort instance.")
    raw_extra = config.get("extra_params")
    extra_params = dict(raw_extra) if isinstance(raw_extra, dict) else None
    raw_alias = config.get("connector_alias")
    connector_alias = raw_alias if isinstance(raw_alias, str) else None
    return connector, extra_params, connector_alias


def _build_googlecalendar(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    bound_connector, extra_params, connector_alias = _extract_hosted_connector_options(
        "googlecalendar", config, connector
    )
    single_events = bool(config.get("single_events", True))
    if "order_by" in config:
        raw_order = config["order_by"]
        order_by = None if raw_order in (None, "") else str(raw_order)
    else:
        order_by = "startTime"
    track_vanished = bool(config.get("track_vanished", True))
    max_refetch_per_poll = int(config.get("max_refetch_per_poll", DEFAULT_MAX_REFETCH_PER_POLL))
    return GoogleCalendarSource(
        connector=bound_connector,
        clock=clock,
        calendar_id=str(config.get("calendar_id", "primary")),
        lookahead_hours=int(config.get("lookahead_hours", 24)),
        max_results=int(config.get("max_results", 10)),
        single_events=single_events,
        order_by=order_by,
        extra_params=extra_params,
        connector_alias=connector_alias,
        track_vanished=track_vanished,
        max_refetch_per_poll=max_refetch_per_poll,
        name=str(config.get("name", "googlecalendar")),
    )


def _build_gmail(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    bound_connector, extra_params, connector_alias = _extract_hosted_connector_options(
        "gmail", config, connector
    )
    if "query" in config:
        raw_query = config["query"]
        query = None if raw_query in (None, "") else str(raw_query)
    else:
        query = DEFAULT_GMAIL_QUERY
    track_vanished = bool(config.get("track_vanished", False))
    max_refetch_per_poll = int(config.get("max_refetch_per_poll", DEFAULT_MAX_REFETCH_PER_POLL))
    return GmailSource(
        connector=bound_connector,
        clock=clock,
        user_id=str(config.get("user_id", "me")),
        max_results=int(config.get("max_results", 10)),
        query=query,
        extra_params=extra_params,
        connector_alias=connector_alias,
        track_vanished=track_vanished,
        max_refetch_per_poll=max_refetch_per_poll,
        max_snippet_length=_extract_max_snippet_length(config),
        name=str(config.get("name", "gmail")),
    )


def _build_googletasks(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    bound_connector, extra_params, connector_alias = _extract_hosted_connector_options(
        "googletasks", config, connector
    )
    raw_due = config.get("due_lookahead_days")
    due_lookahead_days = int(raw_due) if raw_due is not None else None
    raw_filter = config.get("tasklist_filter")
    tasklist_filter = list(raw_filter) if isinstance(raw_filter, list | tuple) else None
    return GoogleTasksSource(
        connector=bound_connector,
        clock=clock,
        show_completed=bool(config.get("show_completed", False)),
        show_assigned=bool(config.get("show_assigned", False)),
        due_lookahead_days=due_lookahead_days,
        tasklist_filter=tasklist_filter,
        max_results=int(config.get("max_results", 50)),
        extra_params=extra_params,
        connector_alias=connector_alias,
        track_vanished=bool(config.get("track_vanished", True)),
        max_refetch_per_poll=int(config.get("max_refetch_per_poll", DEFAULT_MAX_REFETCH_PER_POLL)),
        max_snippet_length=_extract_max_snippet_length(config),
        name=str(config.get("name", "googletasks")),
    )


def _build_linear(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    bound_connector, extra_params, connector_alias = _extract_hosted_connector_options(
        "linear", config, connector
    )
    return LinearSource(
        connector=bound_connector,
        clock=clock,
        assignee_id=str(config.get("assignee_id", "me")),
        project_id=str(config.get("project_id", "")),
        exclude_completed=bool(config.get("exclude_completed", True)),
        max_results=int(config.get("max_results", 50)),
        extra_params=extra_params,
        connector_alias=connector_alias,
        track_vanished=bool(config.get("track_vanished", True)),
        max_refetch_per_poll=int(config.get("max_refetch_per_poll", DEFAULT_MAX_REFETCH_PER_POLL)),
        max_snippet_length=_extract_max_snippet_length(config),
        name=str(config.get("name", "linear")),
    )


def _build_notion(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    bound_connector, extra_params, connector_alias = _extract_hosted_connector_options(
        "notion", config, connector
    )
    raw_dbs = config.get("database_ids")
    database_ids = list(raw_dbs) if isinstance(raw_dbs, list | tuple) else []
    raw_filter = config.get("filter")
    filter_spec = dict(raw_filter) if isinstance(raw_filter, dict) else None
    raw_lifecycle_map = config.get("lifecycle_map")
    lifecycle_map = dict(raw_lifecycle_map) if isinstance(raw_lifecycle_map, dict) else None
    return NotionSource(
        connector=bound_connector,
        clock=clock,
        database_ids=database_ids,
        filter_spec=filter_spec,
        sort_timestamp=str(config.get("sort_timestamp", "last_edited_time")),
        title_property=str(config.get("title_property", "")),
        status_property=str(config.get("status_property", "")),
        due_property=str(config.get("due_property", "")),
        lifecycle_map=lifecycle_map,
        max_results=int(config.get("max_results", 25)),
        extra_params=extra_params,
        connector_alias=connector_alias,
        track_vanished=bool(config.get("track_vanished", False)),
        max_refetch_per_poll=int(config.get("max_refetch_per_poll", DEFAULT_MAX_REFETCH_PER_POLL)),
        max_snippet_length=_extract_max_snippet_length(config),
        name=str(config.get("name", "notion")),
    )


def _parse_generic_source_spec(
    source_kind: str,
    config: dict[str, Any],
) -> tuple[str, str, dict[str, Any] | None, FieldMapping]:
    """Validate common tool/name/params fields and build FieldMapping for generic sources."""
    raw_tool = config.get("tool")
    if not isinstance(raw_tool, str) or not raw_tool.strip():
        raise ValueError(f"Source '{source_kind}' requires a non-empty 'tool' string.")
    raw_name = config.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError(f"Source '{source_kind}' requires a non-empty 'name' string.")
    raw_params = config.get("params")
    params = dict(raw_params) if isinstance(raw_params, dict) else None
    raw_lifecycle_map = config.get("lifecycle_map")
    lifecycle_map = dict(raw_lifecycle_map) if isinstance(raw_lifecycle_map, dict) else None
    mapping = FieldMapping.from_raw(
        items_path=str(config.get("items_path", "") or ""),
        id_field=str(config.get("id_field", "id") or "id"),
        title_field=str(config.get("title_field", "title") or "title"),
        timestamp_field=str(config.get("timestamp_field", "") or ""),
        snippet_field=str(config.get("snippet_field", "") or ""),
        thread_field=str(config.get("thread_field", "") or ""),
        participants_field=str(config.get("participants_field", "") or ""),
        due_field=str(config.get("due_field", "") or ""),
        status_field=str(config.get("status_field", "") or ""),
        lifecycle_map=lifecycle_map,
    )
    return raw_tool.strip(), raw_name.strip(), params, mapping


def _build_connector(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    if connector is None:
        raise ValueError("Source 'connector' requires a ConnectorPort instance.")
    tool, name, params, field_mapping = _parse_generic_source_spec("connector", config)
    return GenericConnectorSource(
        connector=connector,
        tool=tool,
        name=name,
        params=params,
        field_mapping=field_mapping,
        clock=clock,
        max_snippet_length=_extract_max_snippet_length(config),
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
    tool, name, params, field_mapping = _parse_generic_source_spec("mcp", config)
    return GenericMcpSource(
        mcp_port=mcp_port,
        server=raw_server.strip(),
        tool=tool,
        name=name,
        params=params,
        field_mapping=field_mapping,
        clock=clock,
        max_snippet_length=_extract_max_snippet_length(config),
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
    tool, name, params, field_mapping = _parse_generic_source_spec("plugin", config)
    return GenericPluginSource(
        plugin_port=plugin_port,
        tool=tool,
        name=name,
        params=params,
        field_mapping=field_mapping,
        clock=clock,
        max_snippet_length=_extract_max_snippet_length(config),
    )


def _build_phone_reminders(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
    plugin_port: PluginToolPort | None,
) -> SourceAdapter:
    del connector
    if plugin_port is None:
        raise ValueError("Source 'phone_reminders' requires a PluginToolPort instance.")
    return PhoneRemindersSource(
        plugin_port=plugin_port,
        clock=clock,
        include_undated=bool(config.get("include_undated", True)),
        max_results=int(config.get("max_results", 20)),
        wait_seconds=int(config.get("wait_seconds", 10)),
        status=str(config.get("status", "incomplete")),
        max_snippet_length=_extract_max_snippet_length(config),
        name=str(config.get("name", "phone_reminders")),
    )


def _build_phone_calendar(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
    plugin_port: PluginToolPort | None,
) -> SourceAdapter:
    del connector
    if plugin_port is None:
        raise ValueError("Source 'phone_calendar' requires a PluginToolPort instance.")
    return PhoneCalendarSource(
        plugin_port=plugin_port,
        clock=clock,
        lookahead_hours=int(config.get("lookahead_hours", 24)),
        max_results=int(config.get("max_results", 20)),
        wait_seconds=int(config.get("wait_seconds", 10)),
        max_snippet_length=_extract_max_snippet_length(config),
        name=str(config.get("name", "phone_calendar")),
    )


class SourceRegistry:
    """Maps source type names to factories without mandating any specific source."""

    def __init__(self, *, register_builtins: bool = True) -> None:
        self._factories: dict[str, SourceFactory] = {}
        self._needs_mcp_port: set[str] = set()
        self._needs_plugin_port: set[str] = set()
        if register_builtins:
            self.register("googlecalendar", _build_googlecalendar)
            self.register("gmail", _build_gmail)
            self.register("googletasks", _build_googletasks)
            self.register("linear", _build_linear)
            self.register("notion", _build_notion)
            self.register("connector", _build_connector)
            self.register("mcp", _build_mcp, needs_mcp_port=True)
            self.register("plugin", _build_plugin, needs_plugin_port=True)
            self.register("phone_reminders", _build_phone_reminders, needs_plugin_port=True)
            self.register("phone_calendar", _build_phone_calendar, needs_plugin_port=True)

    def register(
        self,
        source_type: str,
        factory: SourceFactory,
        *,
        needs_mcp_port: bool = False,
        needs_plugin_port: bool = False,
    ) -> None:
        """Register or override a source factory under a normalized type name."""
        key = source_type.strip().lower()
        if not key:
            raise ValueError("source_type must be a non-empty string")
        self._factories[key] = factory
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
        mcp_port: McpToolPort | None = None,
        plugin_port: PluginToolPort | None = None,
        max_snippet_length: int | None = None,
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

        if max_snippet_length is not None:
            config.setdefault("max_snippet_length", max_snippet_length)

        factory = self._factories.get(source_type)
        if factory is None:
            available = ", ".join(self.available_types())
            raise ValueError(f"Unknown source type: {source_type!r}. Available: {available}")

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
        mcp_port: McpToolPort | None = None,
        plugin_port: PluginToolPort | None = None,
        max_snippet_length: int | None = None,
    ) -> list[SourceAdapter]:
        """Instantiate an ordered list of SourceAdapters (empty list is valid)."""
        return [
            self.build(
                spec,
                connector=connector,
                clock=clock,
                mcp_port=mcp_port,
                plugin_port=plugin_port,
                max_snippet_length=max_snippet_length,
            )
            for spec in specs
        ]
