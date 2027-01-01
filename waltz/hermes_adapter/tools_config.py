"""Operator-authorized route binding and configuration tool handlers (`waltz_bind`, `waltz_configure`)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from waltz.hermes_adapter.config import (
    build_source_specs,
    parse_default_triage_context_detail,
    parse_default_triage_mode,
    parse_default_triage_timeout_sec,
)
from waltz.hermes_adapter.context_guard import resolve_bound_session_key
from waltz.hermes_adapter.filter_port import WALTZ_FULL_TRIAGE_ACTIVE_ENV
from waltz.hermes_adapter.tools_common import error_json, json_dumps, wake_result_to_dict
from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import (
    DEFAULT_TRIAGE_CONTEXT_DETAIL,
    DEFAULT_TRIAGE_MODE,
    DEFAULT_TRIAGE_TIMEOUT_SEC,
    RouteConfig,
    resolve_triage_context_preset,
)
from waltz.kernel.ports import Clock
from waltz.kernel.store import WaltzStore, format_utc_timestamp
from waltz.sources.validation import (
    HOSTED_CONNECTOR_SOURCES,
    apply_route_update,
    check_hosted_connector_bindings,
    deep_merge_source_configs,
    extract_connector_alias,
    validate_daily_brief_time,
    validate_source_configs,
    validate_triage_context_detail,
    validate_workspace_dir,
)

if TYPE_CHECKING:
    from waltz.sources.registry import SourceRegistry


def _persist_hosted_connector_specs(
    specs: list[Any], settings: dict[str, Any], available_types: tuple[str, ...]
) -> list[Any]:
    """Use the same per-source settings for the first poll and restored routes."""
    configs = dict(settings.get("source_configs") or {})
    names = [
        str(spec.get("type") if isinstance(spec, dict) else spec).strip().lower() for spec in specs
    ]
    normalized = list(specs)
    for index, name in enumerate(names):
        if name not in HOSTED_CONNECTOR_SOURCES:
            continue
        spec = specs[index]
        previous = configs.get(name, {})
        inline = dict(spec) if isinstance(spec, dict) else {}
        inline.pop("type", None)
        params = inline.get("extra_params")
        has_previous_alias = (
            isinstance(previous, dict) and extract_connector_alias(previous) is not None
        )
        has_inline_alias = "connector_alias" in inline or (
            isinstance(params, dict) and "connector_alias" in params
        )
        if not has_previous_alias and not has_inline_alias:
            continue
        if names.count(name) != 1:
            raise ValueError(f"{name}: use a separate route for each account.")
        merged = deep_merge_source_configs({name: previous}, {name: inline})
        validated = validate_source_configs(merged, available_types)
        check_hosted_connector_bindings({name: previous}, validated)
        configs.update(validated)
        normalized[index] = name
    if configs or "source_configs" in settings:
        settings["source_configs"] = configs
    return normalized


def is_full_triage_active() -> bool:
    """Return True when running inside a Full Triage subprocess."""
    raw = os.environ.get(WALTZ_FULL_TRIAGE_ACTIVE_ENV, "").strip().lower()
    return raw not in ("", "0", "false", "no")


class ConfigToolsMixin:
    """Mixin implementing operator-authorized `waltz_bind` and `waltz_configure` handlers."""

    ctx: Any
    store: WaltzStore
    kernel: WaltzKernel
    clock: Clock

    if TYPE_CHECKING:
        registry: SourceRegistry
        _routes_config: dict[str, dict[str, Any]]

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
        ) -> tuple[str, ...]: ...
        def _sync_route_sources_from_store(self, route_id: str) -> None: ...

    def _check_bind_authorization_and_session(
        self,
        args: dict[str, Any],
    ) -> tuple[str, RouteConfig | None, str, str | None]:
        """Verify full-triage guard, delegated-child guard, route existence, and session key."""
        if is_full_triage_active():
            return (
                "",
                None,
                "",
                error_json(
                    "FULL_TRIAGE_FORBIDDEN",
                    "waltz_bind cannot be called during a Full Triage run.",
                ),
            )

        in_delegated_child_fn = getattr(self.ctx, "in_delegated_child", None)
        if callable(in_delegated_child_fn) and in_delegated_child_fn() is True:
            return (
                "",
                None,
                "",
                error_json(
                    "DELEGATED_CHILD_FORBIDDEN",
                    "waltz_bind cannot be called from a delegated subagent.",
                ),
            )

        raw_route_id = args.get("route_id", "personal")
        route_id = str(raw_route_id).strip() or "personal"
        existing = self.store.get_route(route_id)
        if bool(args.get("must_exist", False)) and existing is None:
            return (
                route_id,
                None,
                "",
                error_json(
                    "UNKNOWN_ROUTE",
                    f"Route '{route_id}' is not bound and must_exist=true was requested.",
                    available_routes=[route.route_id for route in self.store.list_routes()],
                ),
            )

        explicit_session = args.get("session_key")
        session_key = (
            explicit_session.strip()
            if isinstance(explicit_session, str) and explicit_session.strip()
            else resolve_bound_session_key()
        )
        if not session_key:
            return (
                route_id,
                existing,
                "",
                error_json(
                    "SESSION_KEY_REQUIRED",
                    "Could not resolve a bound session_key from the current chat. "
                    "Invoke waltz_bind inside a bound channel or pass session_key explicitly.",
                ),
            )

        return route_id, existing, session_key, None

    def _resolve_bind_workspace_dir(
        self,
        args: dict[str, Any],
        existing: RouteConfig | None,
        existing_settings: dict[str, Any],
        route_defaults: dict[str, Any],
    ) -> str | None:
        """Resolve and validate workspace_dir in a single pass; returns error JSON or None."""
        candidate: Any = None
        should_validate = False

        if "workspace_dir" in args and not (existing is not None and args["workspace_dir"] is None):
            candidate = args["workspace_dir"]
            should_validate = True
        elif not (existing is not None and existing_settings.get("workspace_dir")):
            detected_cwd = ""
            session_cwd_fn = getattr(self.ctx, "session_cwd", None)
            if callable(session_cwd_fn):
                try:
                    raw_cwd = session_cwd_fn()
                except Exception:
                    raw_cwd = None
                if isinstance(raw_cwd, (str, Path)):
                    detected_cwd = str(raw_cwd).strip()
            if detected_cwd:
                candidate = detected_cwd
                should_validate = True
            elif not existing_settings.get("workspace_dir") and "workspace_dir" in route_defaults:
                candidate = route_defaults["workspace_dir"]
                should_validate = True

        if not should_validate:
            return None

        try:
            existing_settings["workspace_dir"] = validate_workspace_dir(candidate)
        except ValueError as exc:
            return error_json("INVALID_ARGUMENT", str(exc))
        return None

    def _resolve_bind_schedule_and_defaults(
        self,
        args: dict[str, Any],
        existing: RouteConfig | None,
        route_defaults: dict[str, Any],
        existing_settings: dict[str, Any],
    ) -> tuple[int, str | None, str, bool]:
        """Resolve poll interval, daily brief time, timezone, seed, and new-route defaults."""
        default_poll_interval = int(self.ctx.get_config("default_poll_interval_sec", 600))
        if "poll_interval_sec" in args and args["poll_interval_sec"] is not None:
            poll_interval_sec = int(args["poll_interval_sec"])
        elif existing is not None:
            poll_interval_sec = existing.poll_interval_sec
        else:
            poll_interval_sec = int(route_defaults.get("poll_interval_sec", default_poll_interval))

        if "daily_brief_time" in args:
            daily_brief_time = args["daily_brief_time"]
        elif existing is not None:
            daily_brief_time = existing.daily_brief_time
        elif "daily_brief_time" in route_defaults:
            daily_brief_time = route_defaults["daily_brief_time"]
        else:
            raw_default_brief_time = self.ctx.get_config("default_daily_brief_time", "")
            try:
                daily_brief_time = validate_daily_brief_time(raw_default_brief_time)
            except ValueError:
                daily_brief_time = None

        if existing is None:
            raw_brief_enabled = args.get(
                "daily_brief_enabled",
                route_defaults.get(
                    "daily_brief_enabled",
                    self.ctx.get_config("default_daily_brief_enabled", True),
                ),
            )
            existing_settings["daily_brief_enabled"] = (
                raw_brief_enabled if isinstance(raw_brief_enabled, bool) else True
            )

            raw_triage_mode = args.get(
                "triage_mode",
                route_defaults.get(
                    "triage_mode",
                    self.ctx.get_config("default_triage_mode", DEFAULT_TRIAGE_MODE),
                ),
            )
            existing_settings["triage_mode"] = parse_default_triage_mode(raw_triage_mode)

            raw_triage_timeout = args.get(
                "triage_timeout_sec",
                route_defaults.get(
                    "triage_timeout_sec",
                    self.ctx.get_config("default_triage_timeout_sec", DEFAULT_TRIAGE_TIMEOUT_SEC),
                ),
            )
            existing_settings["triage_timeout_sec"] = parse_default_triage_timeout_sec(
                raw_triage_timeout
            )

        default_timezone = str(self.ctx.get_config("default_timezone", "UTC") or "UTC")
        if "timezone" in args and args["timezone"]:
            timezone = str(args["timezone"])
        elif existing is not None:
            timezone = existing.timezone or default_timezone
        else:
            timezone = str(route_defaults.get("timezone", default_timezone) or default_timezone)

        if "seed" in args and args["seed"] is not None:
            seed = bool(args["seed"])
        else:
            seed = existing is None

        return poll_interval_sec, daily_brief_time, timezone, seed

    def handle_bind(self, args: dict[str, Any], **kwargs: Any) -> str:
        """Tool handler for waltz_bind."""
        del kwargs
        route_id, existing, session_key, auth_error = self._check_bind_authorization_and_session(
            args
        )
        if auth_error is not None:
            return auth_error

        route_defaults = self._routes_config.get(route_id, {})

        sources_omitted = existing is not None and (
            "sources" not in args or args["sources"] is None
        )
        if not sources_omitted and "sources" in args and args["sources"] is not None:
            source_specs = list(args["sources"])
        elif existing is not None:
            source_specs = list(existing.sources)
        elif "sources" in route_defaults:
            source_specs = list(route_defaults["sources"])
        else:
            source_specs = []

        existing_settings = dict(existing.settings) if existing is not None else {}
        workspace_error = self._resolve_bind_workspace_dir(
            args, existing, existing_settings, route_defaults
        )
        if workspace_error is not None:
            return workspace_error

        if "triage_context_detail" in args and args["triage_context_detail"] is not None:
            try:
                existing_settings["triage_context_detail"] = validate_triage_context_detail(
                    args["triage_context_detail"]
                )
            except ValueError as exc:
                return error_json("INVALID_ARGUMENT", str(exc))
        elif existing is None:
            raw_triage_context_detail = route_defaults.get(
                "triage_context_detail",
                self.ctx.get_config(
                    "default_triage_context_detail",
                    DEFAULT_TRIAGE_CONTEXT_DETAIL,
                ),
            )
            existing_settings["triage_context_detail"] = parse_default_triage_context_detail(
                raw_triage_context_detail
            )
        resolved_snippet_length = resolve_triage_context_preset(
            existing_settings.get("triage_context_detail")
        ).max_snippet_length

        try:
            source_specs = _persist_hosted_connector_specs(
                source_specs, existing_settings, self.registry.available_types()
            )
            existing_source_configs = existing_settings.get("source_configs")
            existing_custom_sources = existing_settings.get("custom_sources")
            effective_specs = build_source_specs(source_specs, existing_source_configs)
            source_names = self._configure_route_sources(
                route_id,
                effective_specs,
                source_configs=existing_source_configs,
                custom_sources=existing_custom_sources,
                route_sources=(
                    existing.sources if (sources_omitted and existing is not None) else None
                ),
                max_snippet_length=resolved_snippet_length,
                skip_unknown=sources_omitted,
            )
        except Exception as exc:
            return error_json("INVALID_SOURCE_CONFIG", str(exc))
        persisted_sources = (
            existing.sources if (sources_omitted and existing is not None) else source_names
        )

        poll_interval_sec, daily_brief_time, timezone, seed = (
            self._resolve_bind_schedule_and_defaults(
                args, existing, route_defaults, existing_settings
            )
        )

        config = RouteConfig(
            route_id=route_id,
            session_key=session_key,
            sources=persisted_sources,
            poll_interval_sec=poll_interval_sec,
            daily_brief_time=daily_brief_time,
            timezone=timezone,
            settings=existing_settings,
        )
        wake_result = self.kernel.bind_route(config, seed=seed)
        return json_dumps(
            {
                "ok": True,
                "route_id": route_id,
                "session_key": session_key,
                "rebound": existing is not None,
                "previous_session_key": existing.session_key if existing is not None else None,
                "session_key_changed": existing is not None and existing.session_key != session_key,
                "seeded": seed,
                "sources": list(persisted_sources),
                "poll_interval_sec": poll_interval_sec,
                "daily_brief_time": daily_brief_time,
                "timezone": timezone,
                "workspace_dir": config.settings.get("workspace_dir", ""),
                "delivery_health": self.kernel.route_status(route_id)["delivery_health"],
                "wake": wake_result_to_dict(wake_result),
            }
        )

    def handle_configure(self, args: dict[str, Any], **kwargs: Any) -> str:
        """Tool handler for waltz_configure."""
        del kwargs
        if is_full_triage_active():
            return error_json(
                "FULL_TRIAGE_FORBIDDEN",
                "waltz_configure cannot be called during a Full Triage run.",
            )
        raw_route_id = args.get("route_id")
        if not isinstance(raw_route_id, str) or not raw_route_id.strip():
            return error_json("INVALID_ARGUMENT", "'route_id' must be a non-empty string.")
        route_id = raw_route_id.strip()

        existing = self.store.get_route(route_id)
        if existing is None:
            return error_json(
                "UNKNOWN_ROUTE",
                f"Route '{route_id}' is not bound. Run waltz_bind first.",
            )

        update_body = {k: v for k, v in args.items() if k != "route_id"}
        try:
            updated = apply_route_update(
                existing,
                update_body,
                self.registry.available_types(),
                merge_source_configs=True,
            )
        except ValueError as exc:
            return error_json("INVALID_ARGUMENT", str(exc))

        now_iso = format_utc_timestamp(self.clock.now_utc())
        self.store.upsert_route(updated, now_iso)
        self._sync_route_sources_from_store(route_id)
        route_meta = self.store.get_route_meta(route_id)
        return json_dumps({"ok": True, "route": route_meta})
