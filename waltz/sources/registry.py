"""Config-driven registry for built-in and custom read-only Inbox sources."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from waltz.kernel.ports import Clock, SourceAdapter
from waltz.sources.connector_port import ConnectorPort
from waltz.sources.gmail import DEFAULT_GMAIL_QUERY, GmailSource
from waltz.sources.googlecalendar import GoogleCalendarSource
from waltz.sources.weather import OpenMeteoWeatherSource

SourceFactory = Callable[[dict[str, Any], ConnectorPort | None, Clock | None], SourceAdapter]


def _build_googlecalendar(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    if connector is None:
        raise ValueError("Source 'googlecalendar' requires a ConnectorPort instance.")
    return GoogleCalendarSource(
        connector=connector,
        clock=clock,
        calendar_id=str(config.get("calendar_id", "primary")),
        lookahead_hours=int(config.get("lookahead_hours", 24)),
        max_results=int(config.get("max_results", 10)),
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
    return GmailSource(
        connector=connector,
        clock=clock,
        user_id=str(config.get("user_id", "me")),
        max_results=int(config.get("max_results", 10)),
        query=query,
        name=str(config.get("name", "gmail")),
    )


def _build_weather(
    config: dict[str, Any],
    connector: ConnectorPort | None,
    clock: Clock | None,
) -> SourceAdapter:
    del connector, clock
    label = config.get("label")
    return OpenMeteoWeatherSource(
        latitude=float(config.get("latitude", 0.0)),
        longitude=float(config.get("longitude", 0.0)),
        name=str(config.get("name", "weather")),
        label=str(label) if label is not None else None,
        timeout_sec=float(config.get("timeout_sec", 10.0)),
        http_get=config.get("http_get"),
    )


class SourceRegistry:
    """Maps source type names to factories without mandating any specific source."""

    def __init__(self, *, register_builtins: bool = True) -> None:
        self._factories: dict[str, SourceFactory] = {}
        if register_builtins:
            self.register("googlecalendar", _build_googlecalendar)
            self.register("gmail", _build_gmail)
            self.register("weather", _build_weather)

    def register(self, source_type: str, factory: SourceFactory) -> None:
        """Register or override a source factory under a normalized type name."""
        key = source_type.strip().lower()
        if not key:
            raise ValueError("source_type must be a non-empty string")
        self._factories[key] = factory

    def available_types(self) -> tuple[str, ...]:
        """Return all registered source type names in sorted order."""
        return tuple(sorted(self._factories))

    def build(
        self,
        spec: str | dict[str, Any],
        *,
        connector: ConnectorPort | None = None,
        clock: Clock | None = None,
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

        return factory(config, connector, clock)

    def build_many(
        self,
        specs: Iterable[str | dict[str, Any]],
        *,
        connector: ConnectorPort | None = None,
        clock: Clock | None = None,
    ) -> list[SourceAdapter]:
        """Instantiate an ordered list of SourceAdapters (empty list is valid)."""
        return [self.build(spec, connector=connector, clock=clock) for spec in specs]
