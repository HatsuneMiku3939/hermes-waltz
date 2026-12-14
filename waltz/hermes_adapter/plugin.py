"""Hermes plugin runtime, background scheduler loop, and waltz_* tool registration."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
from contextlib import suppress
from datetime import timedelta
from pathlib import Path
from typing import Any

from waltz.hermes_adapter.connector_port import HermesConnectorAdapter
from waltz.hermes_adapter.db_path import record_active_db_path
from waltz.hermes_adapter.delivery_port import HermesDeliveryAdapter
from waltz.hermes_adapter.filter_port import HermesTriageFilter
from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import RouteConfig, WakeResult
from waltz.kernel.ports import Clock, SystemClock
from waltz.kernel.scheduler import WaltzScheduler
from waltz.kernel.store import WaltzStore, format_utc_timestamp, parse_utc_timestamp
from waltz.sources.connector_port import ConnectorPort
from waltz.sources.registry import SourceRegistry

logger = logging.getLogger(__name__)
_PLUGIN_ROOT = Path(__file__).resolve().parent.parent.parent
_OPERATOR_SKILL_DESCRIPTION = (
    "Operate the Hermes Waltz proactive personal assistant plugin "
    "(route binding, durable status lookup, one-shot follow-ups, "
    "and handling quiet-by-default wake payloads)."
)

_WALTZ_BIND_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "route_id": {
            "type": "string",
            "description": "Logical route identifier (default: 'personal').",
            "default": "personal",
        },
        "session_key": {
            "type": "string",
            "description": (
                "Optional explicit Hermes session_key override. "
                "Defaults to the current chat session."
            ),
        },
        "sources": {
            "type": "array",
            "description": (
                "Optional list of Inbox source names or spec objects "
                "(e.g. ['googlecalendar', 'gmail'])."
            ),
            "items": {"oneOf": [{"type": "string"}, {"type": "object"}]},
        },
        "poll_interval_sec": {
            "type": "integer",
            "description": "Periodic poll interval in seconds (default: 600).",
            "minimum": 0,
        },
        "daily_brief_time": {
            "type": ["string", "null"],
            "description": "Optional daily brief wall-clock time in HH:MM format.",
        },
        "timezone": {
            "type": "string",
            "description": "IANA timezone name for daily briefs (default: 'UTC').",
        },
        "seed": {
            "type": "boolean",
            "description": (
                "When true (default), silently seeds existing items so binding "
                "does not flood the channel with historical alerts."
            ),
            "default": True,
        },
    },
    "additionalProperties": False,
}

_WALTZ_STATUS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "route_id": {
            "type": "string",
            "description": "Optional route_id to inspect. Omit to inspect all registered routes.",
        },
    },
    "additionalProperties": False,
}

_WALTZ_FOLLOWUP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "route_id": {
            "type": "string",
            "description": "Target route_id (default: 'personal').",
            "default": "personal",
        },
        "title": {
            "type": "string",
            "description": "Short human-readable description of the follow-up reminder.",
        },
        "due_at": {
            "type": "string",
            "description": "ISO-8601 UTC timestamp when the follow-up should fire.",
        },
        "delay_minutes": {
            "type": "number",
            "description": "Alternative to due_at: minutes from now until the follow-up fires.",
            "minimum": 0,
        },
        "payload": {
            "type": "object",
            "description": "Optional structured metadata attached to the follow-up timer.",
        },
    },
    "required": ["title"],
    "additionalProperties": False,
}

_WALTZ_WAKE_NOW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "route_id": {
            "type": "string",
            "description": "Route identifier to wake immediately (default: 'personal').",
            "default": "personal",
        },
        "force_brief": {
            "type": "boolean",
            "description": "If true, bypass triage and force a briefing delivery.",
            "default": False,
        },
    },
    "additionalProperties": False,
}


def _json_dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _wake_result_to_dict(result: WakeResult) -> dict[str, Any]:
    data: dict[str, Any] = {
        "route_id": result.route_id,
        "trigger": result.trigger,
        "decision": result.decision,
        "changed_events": result.changed_events,
        "due_timers": result.due_timers,
        "delivered": result.delivered,
        "digest_hash": result.digest_hash,
        "source_errors": [
            {"source": err.source, "error": err.error} for err in result.source_errors
        ],
    }
    if result.triage_decision is not None:
        data["triage_decision"] = {
            "should_notify": result.triage_decision.should_notify,
            "urgency": result.triage_decision.urgency,
            "reason": result.triage_decision.reason,
            "brief_hint": result.triage_decision.brief_hint,
        }
    return data


def _normalize_routes_config(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, dict[str, Any]] = {}
    for route_id, entry in raw.items():
        if isinstance(route_id, str) and route_id.strip() and isinstance(entry, dict):
            normalized[route_id.strip()] = dict(entry)
    return normalized


def _build_source_specs(
    sources: list[Any] | tuple[str, ...],
    source_configs: dict[str, Any] | None = None,
) -> list[Any]:
    configs = source_configs if isinstance(source_configs, dict) else {}
    specs: list[Any] = []
    for entry in sources:
        if isinstance(entry, str):
            src_name = entry.strip().lower()
            cfg = configs.get(src_name)
            if isinstance(cfg, dict) and cfg:
                specs.append({**cfg, "type": src_name})
            else:
                specs.append(entry)
        elif isinstance(entry, dict):
            specs.append(dict(entry))
        else:
            specs.append(entry)
    return specs


def _source_config_signature(
    sources: tuple[str, ...],
    source_configs: dict[str, Any] | None,
) -> tuple[tuple[str, ...], str]:
    normalized = source_configs if isinstance(source_configs, dict) else {}
    return (
        tuple(sources),
        json.dumps(normalized, sort_keys=True, default=str),
    )


def _resolve_bound_session_key() -> str | None:
    try:
        from gateway.session_context import bound_session_key
    except Exception:
        return None
    try:
        key = bound_session_key()
    except Exception:
        return None
    if isinstance(key, str) and key.strip():
        return key.strip()
    return None


class WaltzPluginRuntime:
    """Owns the Waltz Kernel, SQLite store, scheduler task, and tool handlers."""

    def __init__(
        self,
        ctx: Any,
        *,
        clock: Clock | None = None,
        connector: ConnectorPort | None = None,
        registry: SourceRegistry | None = None,
    ) -> None:
        self.ctx = ctx
        self.clock: Clock = clock or SystemClock()

        data_dir = Path(ctx.state.data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = data_dir / "waltz.db"
        self.store = WaltzStore(self.db_path)

        explicit_owner_home = ctx.get_config("owner_home", None)
        env_hermes_home = os.environ.get("HERMES_HOME")
        owner_home = explicit_owner_home or env_hermes_home
        self._maybe_record_active_db_path(
            data_dir=data_dir,
            explicit_owner_home=explicit_owner_home,
            env_hermes_home=env_hermes_home,
        )
        self.connector: ConnectorPort = connector or HermesConnectorAdapter(
            owner_home=owner_home,
        )
        self.registry = registry or SourceRegistry()

        llm = getattr(ctx, "llm", None)
        self.filter_port = HermesTriageFilter(llm) if llm is not None else None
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
        self._configured_source_signatures: dict[str, tuple[tuple[str, ...], str]] = {}
        raw_tick = ctx.get_config("tick_interval_sec", 30.0)
        self._tick_interval_sec = max(0.05, float(raw_tick))
        self._scheduler_task: asyncio.Task[Any] | None = None
        self._scheduler_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._stopped = False

        self._init_configured_sources()

    def _maybe_record_active_db_path(
        self,
        *,
        data_dir: Path,
        explicit_owner_home: Any,
        env_hermes_home: str | None,
    ) -> None:
        if explicit_owner_home:
            record_active_db_path(self.db_path, hermes_home=Path(explicit_owner_home))
            return
        candidate_home = Path(env_hermes_home) if env_hermes_home else Path.home() / ".hermes"
        with suppress(OSError):
            if data_dir.resolve().is_relative_to(candidate_home.resolve()):
                record_active_db_path(self.db_path, hermes_home=candidate_home)

    def _init_configured_sources(self) -> None:
        configured_ids: set[str] = set()
        for route in self.store.list_routes():
            source_configs = route.settings.get("source_configs")
            specs = _build_source_specs(route.sources, source_configs)
            try:
                self._configure_route_sources(
                    route.route_id,
                    specs,
                    source_configs=source_configs,
                )
                configured_ids.add(route.route_id)
            except Exception as exc:
                logger.warning(
                    "Failed to restore persisted sources for route %s: %s",
                    route.route_id,
                    exc,
                )

        for route_id, cfg in self._routes_config.items():
            if route_id in configured_ids:
                continue
            specs = cfg.get("sources") or []
            try:
                self._configure_route_sources(route_id, specs)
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
    ) -> tuple[str, ...]:
        adapters = self.registry.build_many(
            source_specs,
            connector=self.connector,
            clock=self.clock,
        )
        self.kernel.register_sources(route_id, adapters)
        names = tuple(adapter.name for adapter in adapters)
        self._configured_source_names[route_id] = names
        self._configured_source_signatures[route_id] = _source_config_signature(
            names,
            source_configs,
        )
        return names

    def _sync_route_sources_from_store(self, route_id: str) -> None:
        route = self.store.get_route(route_id)
        if route is None:
            return
        source_configs = route.settings.get("source_configs")
        signature = _source_config_signature(route.sources, source_configs)
        if self._configured_source_signatures.get(route_id) == signature:
            return
        specs = _build_source_specs(route.sources, source_configs)
        try:
            self._configure_route_sources(
                route_id,
                specs,
                source_configs=source_configs,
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

    def register_tools(self) -> None:
        """Register the four Level 1 read-only/state waltz_* tools."""
        self.ctx.register_tool(
            name="waltz_bind",
            toolset="waltz",
            schema=_WALTZ_BIND_SCHEMA,
            handler=self.handle_bind,
            description=(
                "Bind a Waltz route to the current chat channel and perform a silent baseline seed."
            ),
            emoji="🔗",
        )
        self.ctx.register_tool(
            name="waltz_status",
            toolset="waltz",
            schema=_WALTZ_STATUS_SCHEMA,
            handler=self.handle_status,
            description=(
                "Inspect durable Waltz SQLite state (active timers, recent runs, "
                "source errors, tracked events) for one or all routes."
            ),
            emoji="📊",
        )
        self.ctx.register_tool(
            name="waltz_followup",
            toolset="waltz",
            schema=_WALTZ_FOLLOWUP_SCHEMA,
            handler=self.handle_followup,
            description="Schedule a one-shot follow-up reminder timer on a Waltz route.",
            emoji="⏰",
        )
        self.ctx.register_tool(
            name="waltz_wake_now",
            toolset="waltz",
            schema=_WALTZ_WAKE_NOW_SCHEMA,
            handler=self.handle_wake_now,
            description="Run an immediate manual wake cycle for a bound Waltz route.",
            emoji="🔔",
        )

    def start_scheduler(self) -> None:
        """Spawn the background scheduler loop (asyncio task or daemon thread fallback)."""
        if self._stopped:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            if self._scheduler_thread is None or not self._scheduler_thread.is_alive():
                thread = threading.Thread(
                    target=self._run_scheduler_thread_loop,
                    name="waltz-scheduler",
                    daemon=True,
                )
                self._scheduler_thread = thread
                thread.start()
            return
        self._scheduler_task = self.ctx.spawn_task(
            self.run_scheduler_loop(),
            name="waltz-scheduler",
        )

    def run_scheduler_tick_sync(self) -> list[WakeResult]:
        """Run one scheduler tick synchronously, executing manual and scheduled due wakes."""
        results: list[WakeResult] = []
        manual_woken: set[str] = set()

        for route in self.store.list_routes():
            if not self.store.consume_manual_wake(route.route_id):
                continue
            manual_woken.add(route.route_id)
            try:
                self._sync_route_sources_from_store(route.route_id)
                result = self.kernel.wake_route(
                    route.route_id,
                    trigger="manual",
                    force_brief=False,
                )
                results.append(result)
            except Exception as exc:
                logger.warning(
                    "Waltz manual wake failed for route %s: %s",
                    route.route_id,
                    exc,
                )

        wakes = self.scheduler.due_wakes()
        for wake in wakes:
            if wake.route_id in manual_woken and wake.trigger != "daily_brief":
                continue
            try:
                self._sync_route_sources_from_store(wake.route_id)
                result = self.kernel.wake_route(
                    wake.route_id,
                    trigger=wake.trigger,
                    force_brief=wake.force_brief,
                )
                results.append(result)
            except Exception as exc:
                logger.warning(
                    "Waltz scheduled wake failed for route %s (%s): %s",
                    wake.route_id,
                    wake.trigger,
                    exc,
                )
        return results

    async def run_scheduler_tick(self) -> list[WakeResult]:
        """Run one scheduler tick, executing all due wakes off the event loop thread."""
        return await asyncio.to_thread(self.run_scheduler_tick_sync)

    def _run_scheduler_thread_loop(self) -> None:
        """Periodically check due wakes on a daemon thread until stopped."""
        while not self._stopped:
            if self._stop_event.wait(self._tick_interval_sec):
                break
            if self._stopped:
                break
            try:
                self.run_scheduler_tick_sync()
            except Exception:
                logger.exception("Waltz background scheduler thread tick failed.")

    async def run_scheduler_loop(self) -> None:
        """Periodically check due wakes until cancelled or closed."""
        try:
            while not self._stopped:
                await self.run_scheduler_tick()
                await asyncio.sleep(self._tick_interval_sec)
        except asyncio.CancelledError:
            logger.debug("Waltz background scheduler loop cancelled.")

    def close(self) -> None:
        """Stop the background scheduler (task or thread) and close the SQLite store."""
        self._stopped = True
        self._stop_event.set()
        task = self._scheduler_task
        self._scheduler_task = None
        if task is not None and not task.done():
            task.cancel()
        thread = self._scheduler_thread
        self._scheduler_thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self.store.close()

    def handle_bind(self, args: dict[str, Any], **kwargs: Any) -> str:
        """Tool handler for waltz_bind."""
        del kwargs
        raw_route_id = args.get("route_id", "personal")
        route_id = str(raw_route_id).strip() or "personal"

        explicit_session = args.get("session_key")
        session_key = (
            explicit_session.strip()
            if isinstance(explicit_session, str) and explicit_session.strip()
            else _resolve_bound_session_key()
        )
        if not session_key:
            return _json_dumps(
                {
                    "ok": False,
                    "error": "SESSION_KEY_REQUIRED",
                    "message": (
                        "Could not resolve a bound session_key from the current chat. "
                        "Invoke waltz_bind inside a bound channel or pass session_key explicitly."
                    ),
                }
            )

        route_defaults = self._routes_config.get(route_id, {})
        existing = self.store.get_route(route_id)

        if "sources" in args and args["sources"] is not None:
            source_specs = list(args["sources"])
        elif "sources" in route_defaults:
            source_specs = list(route_defaults["sources"])
        elif existing is not None:
            source_specs = list(existing.sources)
        else:
            source_specs = []

        existing_settings = dict(existing.settings) if existing is not None else {}
        existing_source_configs = existing_settings.get("source_configs")
        effective_specs = _build_source_specs(source_specs, existing_source_configs)

        try:
            source_names = self._configure_route_sources(
                route_id,
                effective_specs,
                source_configs=existing_source_configs,
            )
        except Exception as exc:
            return _json_dumps(
                {
                    "ok": False,
                    "error": "INVALID_SOURCE_CONFIG",
                    "message": str(exc),
                }
            )

        default_poll_interval = int(self.ctx.get_config("default_poll_interval_sec", 600))
        poll_interval_sec = int(
            args.get(
                "poll_interval_sec",
                route_defaults.get(
                    "poll_interval_sec",
                    existing.poll_interval_sec if existing is not None else default_poll_interval,
                ),
            )
        )
        if "daily_brief_time" in args:
            daily_brief_time = args["daily_brief_time"]
        elif "daily_brief_time" in route_defaults:
            daily_brief_time = route_defaults["daily_brief_time"]
        elif existing is not None:
            daily_brief_time = existing.daily_brief_time
        else:
            daily_brief_time = None

        default_timezone = str(self.ctx.get_config("default_timezone", "UTC") or "UTC")
        timezone = str(
            args.get(
                "timezone",
                route_defaults.get(
                    "timezone",
                    existing.timezone if existing is not None else default_timezone,
                ),
            )
            or default_timezone
        )
        seed = bool(args.get("seed", True))

        config = RouteConfig(
            route_id=route_id,
            session_key=session_key,
            sources=source_names,
            poll_interval_sec=poll_interval_sec,
            daily_brief_time=daily_brief_time,
            timezone=timezone,
            settings=existing_settings,
        )
        wake_result = self.kernel.bind_route(config, seed=seed)
        return _json_dumps(
            {
                "ok": True,
                "route_id": route_id,
                "session_key": session_key,
                "sources": list(source_names),
                "poll_interval_sec": poll_interval_sec,
                "daily_brief_time": daily_brief_time,
                "timezone": timezone,
                "wake": _wake_result_to_dict(wake_result),
            }
        )

    def handle_status(self, args: dict[str, Any], **kwargs: Any) -> str:
        """Tool handler for waltz_status."""
        del kwargs
        route_id = args.get("route_id")
        if isinstance(route_id, str) and route_id.strip():
            key = route_id.strip()
            try:
                status = self.kernel.route_status(key)
            except KeyError:
                return _json_dumps(
                    {
                        "ok": False,
                        "error": "UNKNOWN_ROUTE",
                        "message": f"Route '{key}' is not bound.",
                    }
                )
            return _json_dumps({"ok": True, **status})

        routes_status = {
            route.route_id: self.kernel.route_status(route.route_id)
            for route in self.store.list_routes()
        }
        return _json_dumps({"ok": True, "routes": routes_status})

    def handle_followup(self, args: dict[str, Any], **kwargs: Any) -> str:
        """Tool handler for waltz_followup."""
        del kwargs
        route_id = str(args.get("route_id", "personal")).strip() or "personal"
        title = str(args.get("title", "")).strip()
        if not title:
            return _json_dumps(
                {
                    "ok": False,
                    "error": "INVALID_ARGUMENT",
                    "message": "Follow-up 'title' must be a non-empty string.",
                }
            )

        raw_due_at = args.get("due_at")
        raw_delay = args.get("delay_minutes")
        if isinstance(raw_due_at, str) and raw_due_at.strip():
            try:
                resolved_due_at = format_utc_timestamp(parse_utc_timestamp(raw_due_at.strip()))
            except ValueError as exc:
                return _json_dumps(
                    {
                        "ok": False,
                        "error": "INVALID_ARGUMENT",
                        "message": f"Invalid ISO-8601 due_at timestamp: {exc}",
                    }
                )
        elif raw_delay is not None:
            try:
                delay_min = float(raw_delay)
            except (TypeError, ValueError):
                return _json_dumps(
                    {
                        "ok": False,
                        "error": "INVALID_ARGUMENT",
                        "message": "delay_minutes must be a non-negative number.",
                    }
                )
            if delay_min < 0:
                return _json_dumps(
                    {
                        "ok": False,
                        "error": "INVALID_ARGUMENT",
                        "message": "delay_minutes must be a non-negative number.",
                    }
                )
            resolved_due_at = format_utc_timestamp(
                self.clock.now_utc() + timedelta(minutes=delay_min)
            )
        else:
            return _json_dumps(
                {
                    "ok": False,
                    "error": "INVALID_ARGUMENT",
                    "message": "Provide either 'due_at' or 'delay_minutes'.",
                }
            )

        payload = args.get("payload")
        if payload is not None and not isinstance(payload, dict):
            return _json_dumps(
                {
                    "ok": False,
                    "error": "INVALID_ARGUMENT",
                    "message": "Optional 'payload' must be a JSON object.",
                }
            )

        try:
            timer_id = self.kernel.add_followup(
                route_id,
                title,
                resolved_due_at,
                payload=payload,
            )
        except KeyError:
            return _json_dumps(
                {
                    "ok": False,
                    "error": "UNKNOWN_ROUTE",
                    "message": f"Route '{route_id}' is not bound. Run waltz_bind first.",
                }
            )

        return _json_dumps(
            {
                "ok": True,
                "timer_id": timer_id,
                "route_id": route_id,
                "due_at": resolved_due_at,
                "title": title,
            }
        )

    def handle_wake_now(self, args: dict[str, Any], **kwargs: Any) -> str:
        """Tool handler for waltz_wake_now."""
        del kwargs
        route_id = str(args.get("route_id", "personal")).strip() or "personal"
        force_brief = bool(args.get("force_brief", False))
        self._sync_route_sources_from_store(route_id)
        try:
            result = self.kernel.wake_route(
                route_id,
                trigger="manual",
                force_brief=force_brief,
            )
        except KeyError:
            return _json_dumps(
                {
                    "ok": False,
                    "error": "UNKNOWN_ROUTE",
                    "message": f"Route '{route_id}' is not bound. Run waltz_bind first.",
                }
            )
        return _json_dumps({"ok": True, **_wake_result_to_dict(result)})


def register(ctx: Any) -> WaltzPluginRuntime:
    """Hermes plugin entrypoint: wire Waltz runtime, tools, skills, scheduler, and cleanup."""
    runtime = WaltzPluginRuntime(ctx)
    runtime.register_tools()
    runtime.register_skills()
    ctx.on_unload(runtime.close)
    runtime.start_scheduler()
    return runtime
