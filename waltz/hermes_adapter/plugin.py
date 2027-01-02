"""Composition Root for the Hermes Waltz plugin runtime."""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from waltz.hermes_adapter.config import (
    _DEFAULT_MAX_CONCURRENT_ROUTES,
    _DEFAULT_RETENTION_DAYS,
    _normalize_routes_config,
    _parse_hermes_bin,
    _parse_max_concurrent_routes,
    _parse_retention_days,
    _source_config_signature,
    build_source_specs,
    parse_default_triage_timeout_sec,
)
from waltz.hermes_adapter.connector_port import HermesConnectorAdapter
from waltz.hermes_adapter.context_guard import (
    _ContextGuardMixin,
    _normalize_explicit_owner_home,
    _requires_task_multiplex,
)
from waltz.hermes_adapter.db_path import (
    DB_FILENAME,
    is_within_plugin_data,
    migrate_legacy_db_if_needed,
    resolve_plugin_storage_dir,
)
from waltz.hermes_adapter.delivery_port import HermesDeliveryAdapter
from waltz.hermes_adapter.filter_port import HermesTriageFilter
from waltz.hermes_adapter.mcp_port import HermesMcpToolAdapter
from waltz.hermes_adapter.plugin_port import HermesPluginToolAdapter
from waltz.hermes_adapter.profile_scope import resolve_hermes_home
from waltz.hermes_adapter.scheduler_runner import _SchedulerRunnerMixin
from waltz.hermes_adapter.tools import _ToolsAdapterMixin
from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import (
    DEFAULT_TRIAGE_CONTEXT_DETAIL,
    DEFAULT_TRIAGE_TIMEOUT_SEC,
    TRIAGE_CONTEXT_PRESETS,
    resolve_triage_context_preset,
)
from waltz.kernel.ports import Clock, SystemClock
from waltz.kernel.scheduler import WaltzScheduler
from waltz.kernel.store import WaltzStore
from waltz.sources.connector_port import ConnectorPort
from waltz.sources.mcp_port import McpToolPort
from waltz.sources.phone import READONLY_PHONE_TOOLS
from waltz.sources.plugin_port import PluginToolPort
from waltz.sources.registry import SourceRegistry

logger = logging.getLogger(__name__)
_PLUGIN_ROOT = Path(__file__).resolve().parent.parent.parent
_OPERATOR_SKILL_DESCRIPTION = (
    "Operate the Hermes Waltz proactive personal assistant plugin "
    "(route binding, durable status lookup, one-shot follow-ups, "
    "and handling quiet-by-default wake payloads)."
)


class WaltzPluginRuntime(
    _ContextGuardMixin,
    _ToolsAdapterMixin,
    _SchedulerRunnerMixin,
):
    """Owns the Waltz Kernel, SQLite store, scheduler task, and tool handlers."""

    def __init__(
        self,
        ctx: Any,
        *,
        clock: Clock | None = None,
        connector: ConnectorPort | None = None,
        mcp_port: McpToolPort | None = None,
        plugin_port: PluginToolPort | None = None,
        builtin_plugin_port: PluginToolPort | None = None,
        registry: SourceRegistry | None = None,
        max_concurrent_routes: int | None = None,
        retention_days: int | None = None,
    ) -> None:
        self.ctx = ctx
        self.clock: Clock = clock or SystemClock()

        ctx_data_dir = Path(ctx.state.data_dir)
        explicit_owner_home = _normalize_explicit_owner_home(ctx.get_config("owner_home", None))
        self._owner_home: Path = resolve_hermes_home(explicit_owner_home)
        self._requires_task_multiplex: bool = _requires_task_multiplex(self._owner_home)
        legacy_db_path = ctx_data_dir / DB_FILENAME
        self._validate_storage_ownership(
            data_dir=ctx_data_dir,
            db_path=legacy_db_path,
            owner_home=self._owner_home,
            explicit_owner_home=explicit_owner_home,
        )

        if is_within_plugin_data(ctx_data_dir, self._owner_home):
            storage_dir = resolve_plugin_storage_dir(hermes_home=explicit_owner_home)
            if storage_dir is None:
                raise ValueError(
                    f"Plugin storage directory could not be resolved under owner_home "
                    f"({self._owner_home})"
                )
            self.db_path = storage_dir / DB_FILENAME
            self._validate_storage_ownership(
                data_dir=storage_dir,
                db_path=self.db_path,
                owner_home=self._owner_home,
                explicit_owner_home=explicit_owner_home,
            )
            storage_dir.mkdir(parents=True, exist_ok=True)
            migrate_legacy_db_if_needed(legacy_db_path, self.db_path)
        else:
            ctx_data_dir.mkdir(parents=True, exist_ok=True)
            self.db_path = legacy_db_path

        self.store = WaltzStore(self.db_path)
        self.connector: ConnectorPort = connector or HermesConnectorAdapter(
            owner_home=self._owner_home,
        )
        self.mcp_port: McpToolPort = mcp_port or HermesMcpToolAdapter(
            ctx=self.ctx,
            owner_home=self._owner_home,
        )
        self.plugin_port: PluginToolPort = plugin_port or HermesPluginToolAdapter(
            ctx=self.ctx,
            owner_home=self._owner_home,
        )
        self.builtin_plugin_port: PluginToolPort = builtin_plugin_port or HermesPluginToolAdapter(
            ctx=self.ctx,
            owner_home=self._owner_home,
            builtin_allowlist=READONLY_PHONE_TOOLS,
        )
        self.registry = registry or SourceRegistry()

        hermes_bin = _parse_hermes_bin(ctx.get_config("hermes_bin", "hermes"))
        default_triage_timeout_sec = parse_default_triage_timeout_sec(
            ctx.get_config("default_triage_timeout_sec", DEFAULT_TRIAGE_TIMEOUT_SEC)
        )
        llm = getattr(ctx, "llm", None)
        self.filter_port = (
            HermesTriageFilter(
                llm,
                hermes_home=self._owner_home,
                hermes_bin=hermes_bin,
                full_timeout_sec=float(default_triage_timeout_sec),
                store=self.store,
            )
            if llm is not None
            else None
        )
        self.delivery_adapter = HermesDeliveryAdapter(ctx)

        self.kernel = WaltzKernel(
            self.store,
            filter_port=self.filter_port,
            delivery_adapter=self.delivery_adapter,
            clock=self.clock,
        )
        self.scheduler = WaltzScheduler(self.store, clock=self.clock)

        self._routes_config = _normalize_routes_config(ctx.get_config("routes", {}))
        self._configured_source_names: dict[str, tuple[str, ...]] = {}
        self._configured_source_signatures: dict[
            str, tuple[tuple[str, ...], str, str, int | None]
        ] = {}
        raw_tick = ctx.get_config("tick_interval_sec", 30.0)
        self._tick_interval_sec = max(0.05, float(raw_tick))
        raw_max_concurrent = (
            max_concurrent_routes
            if max_concurrent_routes is not None
            else ctx.get_config("max_concurrent_routes", _DEFAULT_MAX_CONCURRENT_ROUTES)
        )
        self._max_concurrent_routes = _parse_max_concurrent_routes(raw_max_concurrent)
        raw_retention_days = (
            retention_days
            if retention_days is not None
            else ctx.get_config("retention_days", _DEFAULT_RETENTION_DAYS)
        )
        self._retention_days = _parse_retention_days(raw_retention_days)
        self._last_prune_monotonic: float | None = None
        self._last_tick_at: datetime | None = None
        self._scheduler_task: asyncio.Task[Any] | None = None
        self._scheduler_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._stopped = False

        self._init_configured_sources()

    def _init_configured_sources(self) -> None:
        configured_ids: set[str] = set()
        for route in self.store.list_routes():
            source_configs = route.settings.get("source_configs")
            custom_sources = route.settings.get("custom_sources")
            preset = resolve_triage_context_preset(route.settings.get("triage_context_detail"))
            specs = build_source_specs(route.sources, source_configs)
            try:
                self._configure_route_sources(
                    route.route_id,
                    specs,
                    source_configs=source_configs,
                    custom_sources=custom_sources,
                    route_sources=route.sources,
                    max_snippet_length=preset.max_snippet_length,
                    skip_unknown=True,
                )
                configured_ids.add(route.route_id)
            except Exception as exc:
                logger.warning(
                    "Failed to restore persisted sources for route %s: %s",
                    route.route_id,
                    exc,
                )

        default_detail = self.ctx.get_config(
            "default_triage_context_detail", DEFAULT_TRIAGE_CONTEXT_DETAIL
        )
        for route_id, cfg in self._routes_config.items():
            if route_id in configured_ids:
                continue
            specs = cfg.get("sources") or []
            preset = resolve_triage_context_preset(cfg.get("triage_context_detail", default_detail))
            try:
                self._configure_route_sources(
                    route_id,
                    specs,
                    max_snippet_length=preset.max_snippet_length,
                )
                configured_ids.add(route_id)
            except Exception as exc:
                logger.warning(
                    "Failed to initialize configured sources for route %s: %s",
                    route_id,
                    exc,
                )

    def _configure_route_sources(
        self,
        route_id: str,
        source_specs: list[Any],
        *,
        source_configs: dict[str, Any] | None = None,
        custom_sources: list[dict[str, Any]] | None = None,
        route_sources: tuple[str, ...] | None = None,
        max_snippet_length: int | None = None,
        skip_unknown: bool = False,
    ) -> tuple[str, ...]:
        if skip_unknown:
            available = set(self.registry.available_types())
            filtered_specs: list[Any] = []
            for spec in source_specs:
                raw_type = (
                    spec
                    if isinstance(spec, str)
                    else spec.get("type")
                    if isinstance(spec, dict)
                    else None
                )
                src_type = raw_type.strip().lower() if isinstance(raw_type, str) else ""
                if src_type and src_type not in available:
                    logger.warning(
                        "Skipping unknown persisted source %r for route %s",
                        src_type,
                        route_id,
                    )
                    continue
                filtered_specs.append(spec)
            source_specs = filtered_specs
        effective_snippet_length = (
            max_snippet_length
            if max_snippet_length is not None
            else TRIAGE_CONTEXT_PRESETS[DEFAULT_TRIAGE_CONTEXT_DETAIL].max_snippet_length
        )
        builtin_adapters = self.registry.build_many(
            source_specs,
            connector=self.connector,
            clock=self.clock,
            mcp_port=self.mcp_port,
            plugin_port=self.builtin_plugin_port,
            max_snippet_length=effective_snippet_length,
        )
        custom_specs = [
            {
                **entry,
                "type": str(entry.get("kind") or "connector").strip().lower() or "connector",
            }
            for entry in (custom_sources or [])
            if isinstance(entry, dict)
        ]
        custom_adapters = (
            self.registry.build_many(
                custom_specs,
                connector=self.connector,
                clock=self.clock,
                mcp_port=self.mcp_port,
                plugin_port=self.plugin_port,
                max_snippet_length=effective_snippet_length,
            )
            if custom_specs
            else []
        )
        all_adapters = [*builtin_adapters, *custom_adapters]
        self.kernel.register_sources(route_id, all_adapters)
        builtin_names = tuple(adapter.name for adapter in builtin_adapters)
        all_names = tuple(adapter.name for adapter in all_adapters)
        self._configured_source_names[route_id] = all_names
        sig_sources = route_sources if route_sources is not None else builtin_names
        self._configured_source_signatures[route_id] = _source_config_signature(
            sig_sources,
            source_configs,
            custom_sources,
            max_snippet_length=effective_snippet_length,
        )
        return builtin_names

    def _sync_route_sources_from_store(self, route_id: str) -> None:
        route = self.store.get_route(route_id)
        if route is None:
            return
        source_configs = route.settings.get("source_configs")
        custom_sources = route.settings.get("custom_sources")
        max_snippet_length = resolve_triage_context_preset(
            route.settings.get("triage_context_detail")
        ).max_snippet_length
        signature = _source_config_signature(
            route.sources,
            source_configs,
            custom_sources,
            max_snippet_length=max_snippet_length,
        )
        if self._configured_source_signatures.get(route_id) == signature:
            return
        specs = build_source_specs(route.sources, source_configs)
        try:
            self._configure_route_sources(
                route_id,
                specs,
                source_configs=source_configs,
                custom_sources=custom_sources,
                route_sources=route.sources,
                max_snippet_length=max_snippet_length,
                skip_unknown=True,
            )
        except Exception as exc:
            logger.warning(
                "Failed to refresh persisted sources for route %s: %s",
                route_id,
                exc,
            )

    def register_skills(self) -> None:
        """Register the bundled operator skill when supported by the Hermes runtime."""
        register_skill = getattr(self.ctx, "register_skill", None)
        if not callable(register_skill):
            return
        skill_path = _PLUGIN_ROOT / "skills" / "hermes-waltz" / "SKILL.md"
        if not skill_path.is_file():
            return
        register_skill(
            "operator",
            skill_path,
            description=_OPERATOR_SKILL_DESCRIPTION,
        )


def register(ctx: Any) -> WaltzPluginRuntime:
    """Hermes plugin entrypoint: wire Waltz runtime, tools, skills, scheduler, and cleanup."""
    runtime = WaltzPluginRuntime(ctx)
    runtime.register_tools()
    runtime.register_skills()
    ctx.on_unload(runtime.close)
    runtime.start_scheduler()
    return runtime
