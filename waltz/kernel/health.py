"""Pure zero-LLM deterministic route health evaluation for Hermes Waltz."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from waltz.kernel.models import RouteConfig
from waltz.kernel.schedule import resolve_route_timezone
from waltz.kernel.scheduler import is_in_quiet_hours
from waltz.kernel.store import WaltzStore, format_utc_timestamp, parse_utc_timestamp

CheckStatus = Literal["ok", "warning", "error"]
RouteHealthStatus = Literal["healthy", "degraded", "unhealthy"]

_SCHEDULER_HEARTBEAT_MIN_THRESHOLD_SEC = 300.0
_SCHEDULER_FALLBACK_MIN_THRESHOLD_SEC = 900.0
_OUTBOX_BACKLOG_COUNT_THRESHOLD = 3
_OUTBOX_BACKLOG_AGE_SEC = 1800.0  # 30 minutes
_CONSECUTIVE_ERROR_THRESHOLD = 3
_RECENT_RUNS_HEALTH_LIMIT = 50


@dataclass(frozen=True)
class HealthCheckItem:
    """Result of a single deterministic operational health check."""

    code: str
    status: CheckStatus
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize this check item to a JSON-compatible dictionary."""
        return {
            "code": self.code,
            "status": self.status,
            "message": self.message,
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class RouteHealthReport:
    """Aggregated deterministic health report for a single bound route."""

    route_id: str
    status: RouteHealthStatus
    summary: str
    alert_fingerprint: str | None
    checked_at: str
    checks: tuple[HealthCheckItem, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize the full health report for waltz_health and Dashboard API."""
        return {
            "route_id": self.route_id,
            "status": self.status,
            "summary": self.summary,
            "alert_fingerprint": self.alert_fingerprint,
            "checked_at": self.checked_at,
            "checks": [check.to_dict() for check in self.checks],
        }

    def to_summary_dict(self) -> dict[str, Any]:
        """Serialize a compact summary for waltz_status and card headers."""
        failing_codes = [check.code for check in self.checks if check.status != "ok"]
        error_count = sum(1 for check in self.checks if check.status == "error")
        warning_count = sum(1 for check in self.checks if check.status == "warning")
        return {
            "status": self.status,
            "summary": self.summary,
            "error_count": error_count,
            "warning_count": warning_count,
            "failing_codes": failing_codes,
        }


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def is_route_in_quiet_hours(route: RouteConfig, now: datetime) -> bool:
    """Return True if the route's quiet_hours window is currently active at now."""
    quiet_hours = route.settings.get("quiet_hours")
    if not isinstance(quiet_hours, dict) or not quiet_hours.get("enabled"):
        return False
    tz = resolve_route_timezone(route.timezone)
    return is_in_quiet_hours(_to_utc(now).astimezone(tz), quiet_hours)


def _check_scheduler_stalled_fallback(
    route: RouteConfig,
    meta: dict[str, Any] | None,
    recent_runs: list[dict[str, Any]],
    *,
    now_utc: datetime,
) -> HealthCheckItem:
    if route.poll_interval_sec <= 0:
        return HealthCheckItem(
            code="SCHEDULER_STALLED",
            status="ok",
            message="Periodic polling is disabled (poll_interval_sec=0).",
            details={"mode": "fallback", "paused": False, "poll_interval_sec": 0},
        )

    if is_route_in_quiet_hours(route, now_utc):
        return HealthCheckItem(
            code="SCHEDULER_STALLED",
            status="ok",
            message="Route is currently inside quiet hours.",
            details={"mode": "fallback", "paused": False, "quiet_hours_active": True},
        )

    threshold_sec = max(3.0 * float(route.poll_interval_sec), _SCHEDULER_FALLBACK_MIN_THRESHOLD_SEC)
    raw_seeded_at = meta.get("seeded_at") if isinstance(meta, dict) else None
    if not isinstance(raw_seeded_at, str) or not raw_seeded_at.strip():
        return HealthCheckItem(
            code="SCHEDULER_STALLED",
            status="ok",
            message="Route has not completed initial seeding yet.",
            details={"mode": "fallback", "paused": False, "seeded": False},
        )

    try:
        seeded_utc = parse_utc_timestamp(raw_seeded_at.strip())
    except ValueError:
        return HealthCheckItem(
            code="SCHEDULER_STALLED",
            status="ok",
            message="Route seed timestamp is unavailable.",
            details={"mode": "fallback", "paused": False, "seeded": False},
        )

    seeded_age_sec = max(0.0, (now_utc - seeded_utc).total_seconds())
    if seeded_age_sec <= threshold_sec:
        return HealthCheckItem(
            code="SCHEDULER_STALLED",
            status="ok",
            message="Route was recently seeded.",
            details={
                "mode": "fallback",
                "paused": False,
                "seeded_at": raw_seeded_at,
                "threshold_sec": int(threshold_sec),
            },
        )

    latest_poll_run = next(
        (run for run in recent_runs if run.get("trigger") != "outbox_retry"),
        None,
    )
    if latest_poll_run is None:
        return HealthCheckItem(
            code="SCHEDULER_STALLED",
            status="error",
            message=(
                f"No poll run recorded since seeding ({int(seeded_age_sec)}s ago; "
                f"threshold {int(threshold_sec)}s)."
            ),
            details={
                "mode": "fallback",
                "paused": False,
                "seeded_at": raw_seeded_at,
                "latest_run_started_at": None,
                "age_sec": round(seeded_age_sec, 1),
                "threshold_sec": int(threshold_sec),
            },
        )

    raw_started = str(latest_poll_run.get("started_at") or "").strip()
    try:
        latest_started_utc = parse_utc_timestamp(raw_started)
    except ValueError:
        latest_started_utc = seeded_utc
    age_sec = max(0.0, (now_utc - latest_started_utc).total_seconds())
    fallback_details: dict[str, Any] = {
        "mode": "fallback",
        "paused": False,
        "latest_run_started_at": raw_started or None,
        "age_sec": round(age_sec, 1),
        "threshold_sec": int(threshold_sec),
    }
    if age_sec > threshold_sec:
        return HealthCheckItem(
            code="SCHEDULER_STALLED",
            status="error",
            message=(f"Latest poll run was {int(age_sec)}s ago (threshold {int(threshold_sec)}s)."),
            details=fallback_details,
        )
    return HealthCheckItem(
        code="SCHEDULER_STALLED",
        status="ok",
        message="Recent poll runs are on schedule.",
        details=fallback_details,
    )


def _check_scheduler_stalled(
    route: RouteConfig,
    meta: dict[str, Any] | None,
    recent_runs: list[dict[str, Any]],
    *,
    now_utc: datetime,
    last_tick_at: datetime | None,
    tick_interval_sec: int | float,
    paused: bool,
) -> HealthCheckItem:
    if paused:
        return HealthCheckItem(
            code="SCHEDULER_STALLED",
            status="ok",
            message="Scheduler is paused (ESTOP).",
            details={"paused": True},
        )

    if last_tick_at is not None:
        tick_utc = _to_utc(last_tick_at)
        threshold_sec = max(3.0 * float(tick_interval_sec), _SCHEDULER_HEARTBEAT_MIN_THRESHOLD_SEC)
        age_sec = max(0.0, (now_utc - tick_utc).total_seconds())
        details: dict[str, Any] = {
            "mode": "heartbeat",
            "paused": False,
            "last_tick_at": format_utc_timestamp(tick_utc),
            "age_sec": round(age_sec, 1),
            "threshold_sec": int(threshold_sec),
        }
        if age_sec > threshold_sec:
            return HealthCheckItem(
                code="SCHEDULER_STALLED",
                status="error",
                message=(
                    f"Scheduler heartbeat stalled ({int(age_sec)}s since last tick; "
                    f"threshold {int(threshold_sec)}s)."
                ),
                details=details,
            )
        return HealthCheckItem(
            code="SCHEDULER_STALLED",
            status="ok",
            message="Scheduler heartbeat is active.",
            details=details,
        )

    return _check_scheduler_stalled_fallback(route, meta, recent_runs, now_utc=now_utc)


def _check_workspace_dir_missing(
    route: RouteConfig,
    *,
    dir_exists: Callable[[str], bool],
) -> HealthCheckItem:
    triage_enabled = bool(route.settings.get("triage_enabled", True))
    triage_mode = str(route.settings.get("triage_mode", "light"))
    workspace_dir = str(route.settings.get("workspace_dir") or "").strip()
    details: dict[str, Any] = {
        "triage_enabled": triage_enabled,
        "triage_mode": triage_mode,
        "workspace_dir": workspace_dir,
    }
    if not (triage_enabled and triage_mode == "full" and workspace_dir):
        return HealthCheckItem(
            code="WORKSPACE_DIR_MISSING",
            status="ok",
            message="Workspace directory check not required for current triage settings.",
            details=details,
        )
    if not dir_exists(workspace_dir):
        return HealthCheckItem(
            code="WORKSPACE_DIR_MISSING",
            status="error",
            message=f"Configured workspace_dir does not exist: {workspace_dir}",
            details=details,
        )
    return HealthCheckItem(
        code="WORKSPACE_DIR_MISSING",
        status="ok",
        message="Configured workspace_dir exists.",
        details=details,
    )


def _check_delivery_unreachable(delivery_health: dict[str, Any]) -> HealthCheckItem:
    warning = bool(delivery_health.get("warning"))
    details: dict[str, Any] = {
        "delivery_status": delivery_health.get("status", "healthy"),
        "consecutive_failures": int(delivery_health.get("consecutive_failures") or 0),
        "expired_outbox_count": int(delivery_health.get("expired_outbox_count") or 0),
        "awaiting_verification": bool(delivery_health.get("awaiting_verification")),
    }
    if warning:
        message = str(
            delivery_health.get("warning_message") or "Bound delivery channel appears unreachable."
        )
        return HealthCheckItem(
            code="DELIVERY_UNREACHABLE",
            status="error",
            message=message,
            details=details,
        )
    return HealthCheckItem(
        code="DELIVERY_UNREACHABLE",
        status="ok",
        message="Bound delivery channel is reachable.",
        details=details,
    )


def _check_outbox_backlog(
    pending_count: int,
    oldest_pending_at: str | None,
    *,
    now_utc: datetime,
) -> HealthCheckItem:
    oldest_age_sec: float | None = None
    if oldest_pending_at:
        try:
            oldest_dt = parse_utc_timestamp(oldest_pending_at)
            oldest_age_sec = max(0.0, (now_utc - oldest_dt).total_seconds())
        except ValueError:
            oldest_age_sec = None

    details: dict[str, Any] = {
        "pending_count": pending_count,
        "oldest_pending_at": oldest_pending_at,
        "oldest_age_sec": round(oldest_age_sec, 1) if oldest_age_sec is not None else None,
    }
    count_exceeded = pending_count >= _OUTBOX_BACKLOG_COUNT_THRESHOLD
    age_exceeded = oldest_age_sec is not None and oldest_age_sec >= _OUTBOX_BACKLOG_AGE_SEC
    if count_exceeded or age_exceeded:
        age_part = (
            f", oldest {int(oldest_age_sec // 60)}m old" if oldest_age_sec is not None else ""
        )
        return HealthCheckItem(
            code="OUTBOX_BACKLOG",
            status="warning",
            message=f"{pending_count} pending outbox delivery item(s){age_part}.",
            details=details,
        )
    return HealthCheckItem(
        code="OUTBOX_BACKLOG",
        status="ok",
        message="Outbox queue has no backlog.",
        details=details,
    )


def _check_triage_error_loop(recent_runs: list[dict[str, Any]]) -> HealthCheckItem:
    triage_runs = [run for run in recent_runs if run.get("triage_ran") is True]
    consecutive = 0
    for run in triage_runs:
        if run.get("decision") == "TRIAGE_ERROR":
            consecutive += 1
        else:
            break

    details: dict[str, Any] = {
        "consecutive_triage_errors": consecutive,
        "threshold": _CONSECUTIVE_ERROR_THRESHOLD,
    }
    if consecutive >= _CONSECUTIVE_ERROR_THRESHOLD:
        return HealthCheckItem(
            code="TRIAGE_ERROR_LOOP",
            status="error",
            message=(f"The last {consecutive} consecutive triage runs ended with TRIAGE_ERROR."),
            details=details,
        )
    return HealthCheckItem(
        code="TRIAGE_ERROR_LOOP",
        status="ok",
        message="No consecutive TRIAGE_ERROR loop detected.",
        details=details,
    )


def _collect_enabled_sources(route: RouteConfig) -> list[str]:
    enabled: list[str] = []
    seen: set[str] = set()
    for src in route.sources:
        name = src.strip() if isinstance(src, str) else ""
        if name and name not in seen:
            seen.add(name)
            enabled.append(name)
    raw_custom = route.settings.get("custom_sources")
    if isinstance(raw_custom, list):
        for entry in raw_custom:
            if not isinstance(entry, dict):
                continue
            if entry.get("enabled", True) is False:
                continue
            raw_name = entry.get("name")
            name = raw_name.strip() if isinstance(raw_name, str) else ""
            if name and name not in seen:
                seen.add(name)
                enabled.append(name)
    return enabled


def _source_error_is_latest(state: dict[str, Any] | None) -> bool:
    if not isinstance(state, dict):
        return False
    raw_err_at = state.get("last_error_at")
    if not isinstance(raw_err_at, str) or not raw_err_at.strip():
        return False
    raw_ok_at = state.get("last_ok_at")
    if not isinstance(raw_ok_at, str) or not raw_ok_at.strip():
        return True
    try:
        return parse_utc_timestamp(raw_err_at.strip()) > parse_utc_timestamp(raw_ok_at.strip())
    except ValueError:
        return True


def _run_has_source_error(run: dict[str, Any], source_name: str) -> bool:
    errors = run.get("source_errors")
    if not isinstance(errors, list):
        return False
    return any(isinstance(entry, dict) and entry.get("source") == source_name for entry in errors)


def _check_source_consecutive_errors(
    route: RouteConfig,
    source_states: dict[str, dict[str, Any]],
    recent_runs: list[dict[str, Any]],
) -> HealthCheckItem:
    enabled_sources = _collect_enabled_sources(route)
    failing_sources: list[str] = []
    for src in enabled_sources:
        if not _source_error_is_latest(source_states.get(src)):
            continue
        polled_runs = [
            run
            for run in recent_runs
            if run.get("trigger") != "outbox_retry" and src in (run.get("sources_polled") or ())
        ][:_CONSECUTIVE_ERROR_THRESHOLD]
        if len(polled_runs) >= _CONSECUTIVE_ERROR_THRESHOLD and all(
            _run_has_source_error(run, src) for run in polled_runs
        ):
            failing_sources.append(src)

    details: dict[str, Any] = {
        "failing_sources": failing_sources,
        "enabled_sources": enabled_sources,
        "threshold": _CONSECUTIVE_ERROR_THRESHOLD,
    }
    if not failing_sources:
        return HealthCheckItem(
            code="SOURCE_CONSECUTIVE_ERRORS",
            status="ok",
            message="No sources with consecutive polling failures.",
            details=details,
        )

    all_failing = len(enabled_sources) > 0 and len(failing_sources) == len(enabled_sources)
    status: CheckStatus = "error" if all_failing else "warning"
    sources_str = ", ".join(failing_sources)
    message = (
        f"All enabled sources failing consecutively ({sources_str})."
        if all_failing
        else f"Source(s) failing in {_CONSECUTIVE_ERROR_THRESHOLD} consecutive polls: {sources_str}."
    )
    return HealthCheckItem(
        code="SOURCE_CONSECUTIVE_ERRORS",
        status=status,
        message=message,
        details=details,
    )


def _build_alert_fingerprint(checks: tuple[HealthCheckItem, ...]) -> str | None:
    tokens: set[str] = set()
    for check in checks:
        if check.status == "ok" or check.code == "DELIVERY_UNREACHABLE":
            continue
        if check.code == "SOURCE_CONSECUTIVE_ERRORS":
            failing = check.details.get("failing_sources")
            if isinstance(failing, list) and failing:
                for src in failing:
                    if isinstance(src, str) and src.strip():
                        tokens.add(f"{check.code}:{src.strip()}")
                continue
        tokens.add(check.code)
    if not tokens:
        return None
    return json.dumps(sorted(tokens), separators=(",", ":"))


def _build_summary(checks: tuple[HealthCheckItem, ...]) -> str:
    errors = [check for check in checks if check.status == "error"]
    warnings = [check for check in checks if check.status == "warning"]
    if not errors and not warnings:
        return f"All {len(checks)} checks passing"
    count_parts: list[str] = []
    if errors:
        count_parts.append(f"{len(errors)} {'error' if len(errors) == 1 else 'errors'}")
    if warnings:
        count_parts.append(f"{len(warnings)} {'warning' if len(warnings) == 1 else 'warnings'}")
    failing_codes = [check.code for check in checks if check.status != "ok"]
    return f"{', '.join(count_parts)}: {', '.join(failing_codes)}"


def evaluate_route_health(
    store: WaltzStore,
    route: RouteConfig,
    *,
    now: datetime,
    last_tick_at: datetime | None = None,
    tick_interval_sec: int | float = 60,
    paused: bool = False,
    dir_exists: Callable[[str], bool] | None = None,
) -> RouteHealthReport:
    """Evaluate all 6 deterministic operational health checks for route."""
    now_utc = _to_utc(now)
    meta = store.get_route_meta(route.route_id)
    pending_count, oldest_pending_at = store.get_pending_outbox_stats(route.route_id)
    delivery_health = store.get_delivery_health(
        route.route_id,
        pending_outbox_count=pending_count,
    )
    source_states = store.get_source_states(route.route_id)
    recent_runs = store.list_recent_runs_for_health(
        route.route_id,
        limit=_RECENT_RUNS_HEALTH_LIMIT,
    )
    check_dir = dir_exists or (lambda path_str: Path(path_str).is_dir())

    checks = (
        _check_scheduler_stalled(
            route,
            meta,
            recent_runs,
            now_utc=now_utc,
            last_tick_at=last_tick_at,
            tick_interval_sec=tick_interval_sec,
            paused=paused,
        ),
        _check_workspace_dir_missing(route, dir_exists=check_dir),
        _check_delivery_unreachable(delivery_health),
        _check_outbox_backlog(pending_count, oldest_pending_at, now_utc=now_utc),
        _check_triage_error_loop(recent_runs),
        _check_source_consecutive_errors(route, source_states, recent_runs),
    )

    if any(check.status == "error" for check in checks):
        overall: RouteHealthStatus = "unhealthy"
    elif any(check.status == "warning" for check in checks):
        overall = "degraded"
    else:
        overall = "healthy"

    return RouteHealthReport(
        route_id=route.route_id,
        status=overall,
        summary=_build_summary(checks),
        alert_fingerprint=_build_alert_fingerprint(checks),
        checked_at=format_utc_timestamp(now_utc),
        checks=checks,
    )
