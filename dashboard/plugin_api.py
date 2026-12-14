"""FastAPI dashboard backend and pure-Python service for Hermes Waltz."""

from __future__ import annotations

import math
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from waltz.hermes_adapter.db_path import resolve_active_db_path  # noqa: E402
from waltz.kernel.models import (  # noqa: E402
    MAX_CUSTOM_INSTRUCTIONS_LEN,
    RouteConfig,
    TimerRecord,
    normalize_route_settings,
)
from waltz.kernel.store import (  # noqa: E402
    WaltzStore,
    format_utc_timestamp,
    parse_utc_timestamp,
)
from waltz.sources.registry import SourceRegistry  # noqa: E402

_HHMM_RE = re.compile(r"^(\d{2}):(\d{2})$")
_MAX_RESULTS_MIN = 1
_MAX_RESULTS_MAX = 100
_LOOKAHEAD_HOURS_MIN = 1
_LOOKAHEAD_HOURS_MAX = 720


def _timer_to_dict(timer: TimerRecord) -> dict[str, Any]:
    return {
        "id": timer.id,
        "route_id": timer.route_id,
        "kind": timer.kind,
        "due_at": timer.due_at,
        "title": timer.title,
        "payload": timer.payload,
        "status": timer.status,
        "created_at": timer.created_at,
        "completed_at": timer.completed_at,
    }


def _validate_sources(raw_sources: Any, available_types: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(raw_sources, list):
        raise ValueError("'sources' must be a list of source type names.")
    allowed = set(available_types)
    normalized: list[str] = []
    seen: set[str] = set()
    for entry in raw_sources:
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError("Each entry in 'sources' must be a non-empty string.")
        source_name = entry.strip().lower()
        if source_name not in allowed:
            available = ", ".join(available_types)
            raise ValueError(f"Unknown source type: {source_name!r}. Available: {available}")
        if source_name not in seen:
            seen.add(source_name)
            normalized.append(source_name)
    return tuple(normalized)


def _validate_poll_interval(raw_poll: Any) -> int:
    if isinstance(raw_poll, bool) or not isinstance(raw_poll, int):
        raise ValueError("'poll_interval_sec' must be a non-negative integer.")
    if raw_poll < 0:
        raise ValueError("'poll_interval_sec' must be >= 0.")
    return raw_poll


def _validate_hhmm(raw_time: Any, field_name: str) -> str:
    if not isinstance(raw_time, str):
        raise ValueError(f"'{field_name}' must be a string in HH:MM format.")
    stripped = raw_time.strip()
    match = _HHMM_RE.fullmatch(stripped)
    if match is None:
        raise ValueError(f"Invalid HH:MM {field_name}: {raw_time!r}")
    hour = int(match.group(1))
    minute = int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Out-of-range HH:MM {field_name}: {raw_time!r}")
    return f"{hour:02d}:{minute:02d}"


def _validate_daily_brief_time(raw_time: Any) -> str | None:
    if raw_time is None:
        return None
    if not isinstance(raw_time, str):
        raise ValueError("'daily_brief_time' must be a string in HH:MM format or null.")
    if not raw_time.strip():
        return None
    return _validate_hhmm(raw_time, "daily_brief_time")


def _validate_timezone(raw_tz: Any) -> str:
    if not isinstance(raw_tz, str) or not raw_tz.strip():
        raise ValueError("'timezone' must be a non-empty IANA timezone name.")
    tz_name = raw_tz.strip()
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ValueError(f"Invalid IANA timezone: {tz_name!r}") from exc
    return tz_name


def _validate_int_bounds(raw: Any, field_name: str, *, minimum: int, maximum: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"'{field_name}' must be an integer between {minimum} and {maximum}.")
    if raw < minimum or raw > maximum:
        raise ValueError(f"'{field_name}' must be between {minimum} and {maximum}.")
    return raw


def _validate_float_bounds(raw: Any, field_name: str, *, minimum: float, maximum: float) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"'{field_name}' must be a number between {minimum} and {maximum}.")
    value = float(raw)
    if math.isnan(value) or math.isinf(value) or value < minimum or value > maximum:
        raise ValueError(f"'{field_name}' must be between {minimum} and {maximum}.")
    return value


def _validate_quiet_hours(raw_quiet: Any, existing: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw_quiet, dict):
        raise ValueError("'quiet_hours' must be a JSON object.")
    enabled = existing.get("enabled", False)
    if "enabled" in raw_quiet:
        if not isinstance(raw_quiet["enabled"], bool):
            raise ValueError("'quiet_hours.enabled' must be a boolean.")
        enabled = raw_quiet["enabled"]

    start = str(existing.get("start", "23:00"))
    if "start" in raw_quiet:
        start = _validate_hhmm(raw_quiet["start"], "quiet_hours.start")

    end = str(existing.get("end", "07:00"))
    if "end" in raw_quiet:
        end = _validate_hhmm(raw_quiet["end"], "quiet_hours.end")

    return {"enabled": enabled, "start": start, "end": end}


def _validate_triage_enabled(raw_triage: Any) -> bool:
    if not isinstance(raw_triage, bool):
        raise ValueError("'triage_enabled' must be a boolean.")
    return raw_triage


def _validate_custom_instructions(raw_instructions: Any) -> str:
    if raw_instructions is None:
        return ""
    if not isinstance(raw_instructions, str):
        raise ValueError("'custom_instructions' must be a string.")
    if len(raw_instructions) > MAX_CUSTOM_INSTRUCTIONS_LEN:
        raise ValueError(
            f"'custom_instructions' must be at most {MAX_CUSTOM_INSTRUCTIONS_LEN} characters."
        )
    return raw_instructions


def _validate_source_configs(
    raw_configs: Any,
    available_types: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_configs, dict):
        raise ValueError("'source_configs' must be a JSON object.")
    allowed = set(available_types)
    validated: dict[str, dict[str, Any]] = {}

    for raw_name, raw_cfg in raw_configs.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError("Each key in 'source_configs' must be a non-empty source name.")
        source_name = raw_name.strip().lower()
        if source_name not in allowed:
            available = ", ".join(available_types)
            raise ValueError(
                f"Unknown source type in 'source_configs': {source_name!r}. Available: {available}"
            )
        if not isinstance(raw_cfg, dict):
            raise ValueError(f"'source_configs.{source_name}' must be a JSON object.")

        cleaned: dict[str, Any] = dict(raw_cfg)
        if source_name == "gmail":
            if "query" in cleaned:
                raw_query = cleaned["query"]
                if raw_query is not None and not isinstance(raw_query, str):
                    raise ValueError("'source_configs.gmail.query' must be a string or null.")
            if "max_results" in cleaned:
                cleaned["max_results"] = _validate_int_bounds(
                    cleaned["max_results"],
                    "source_configs.gmail.max_results",
                    minimum=_MAX_RESULTS_MIN,
                    maximum=_MAX_RESULTS_MAX,
                )
        elif source_name == "googlecalendar":
            if "calendar_id" in cleaned:
                raw_cal = cleaned["calendar_id"]
                if not isinstance(raw_cal, str) or not raw_cal.strip():
                    raise ValueError(
                        "'source_configs.googlecalendar.calendar_id' must be a non-empty string."
                    )
                cleaned["calendar_id"] = raw_cal.strip()
            if "lookahead_hours" in cleaned:
                cleaned["lookahead_hours"] = _validate_int_bounds(
                    cleaned["lookahead_hours"],
                    "source_configs.googlecalendar.lookahead_hours",
                    minimum=_LOOKAHEAD_HOURS_MIN,
                    maximum=_LOOKAHEAD_HOURS_MAX,
                )
            if "max_results" in cleaned:
                cleaned["max_results"] = _validate_int_bounds(
                    cleaned["max_results"],
                    "source_configs.googlecalendar.max_results",
                    minimum=_MAX_RESULTS_MIN,
                    maximum=_MAX_RESULTS_MAX,
                )
        elif source_name == "weather":
            if "latitude" in cleaned:
                cleaned["latitude"] = _validate_float_bounds(
                    cleaned["latitude"],
                    "source_configs.weather.latitude",
                    minimum=-90.0,
                    maximum=90.0,
                )
            if "longitude" in cleaned:
                cleaned["longitude"] = _validate_float_bounds(
                    cleaned["longitude"],
                    "source_configs.weather.longitude",
                    minimum=-180.0,
                    maximum=180.0,
                )
            if "label" in cleaned:
                raw_label = cleaned["label"]
                if raw_label is not None and not isinstance(raw_label, str):
                    raise ValueError("'source_configs.weather.label' must be a string or null.")

        validated[source_name] = cleaned

    return validated


class WaltzDashboardService:
    """Pure-Python service backing the Hermes Waltz Dashboard API."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        db_path_resolver: Callable[[], Path | None] | None = None,
        source_registry: SourceRegistry | None = None,
        now_fn: Callable[[], datetime] | None = None,
        skills_dir: Path | str | None = None,
    ) -> None:
        self._explicit_db_path = Path(db_path) if db_path is not None else None
        self._db_path_resolver = db_path_resolver or resolve_active_db_path
        self._registry = source_registry or SourceRegistry()
        self._now_fn = now_fn or (lambda: datetime.now(UTC))
        self._skills_dir = (
            Path(skills_dir) if skills_dir is not None else PLUGIN_DIR / "skills" / "hermes-waltz"
        )

    def _resolve_db_path(self) -> Path | None:
        if self._explicit_db_path is not None:
            return self._explicit_db_path
        return self._db_path_resolver()

    def _now_utc(self) -> datetime:
        current = self._now_fn()
        if current.tzinfo is None:
            return current.replace(tzinfo=UTC)
        return current.astimezone(UTC)

    def _now_iso(self) -> str:
        return format_utc_timestamp(self._now_utc())

    def overview(self) -> dict[str, Any]:
        """Return DB status, available source types, and status for all bound routes."""
        available_sources = list(self._registry.available_types())
        path = self._resolve_db_path()
        if path is None or not path.is_file():
            return {
                "db_path": None,
                "available_sources": available_sources,
                "routes": [],
            }

        with WaltzStore(path) as store:
            routes = [store.route_status(route.route_id) for route in store.list_routes()]

        return {
            "db_path": str(path),
            "available_sources": available_sources,
            "routes": routes,
        }

    def update_route(self, route_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Validate and persist editable route settings while preserving session/seed metadata."""
        if not isinstance(body, dict):
            raise ValueError("Request body must be a JSON object.")

        path = self._resolve_db_path()
        if path is None or not path.is_file():
            raise LookupError(f"Unknown route: {route_id}")

        with WaltzStore(path) as store:
            existing = store.get_route(route_id)
            if existing is None:
                raise LookupError(f"Unknown route: {route_id}")

            available_types = self._registry.available_types()
            sources = (
                _validate_sources(body["sources"], available_types)
                if "sources" in body
                else existing.sources
            )
            poll_interval_sec = (
                _validate_poll_interval(body["poll_interval_sec"])
                if "poll_interval_sec" in body
                else existing.poll_interval_sec
            )
            daily_brief_time = (
                _validate_daily_brief_time(body["daily_brief_time"])
                if "daily_brief_time" in body
                else existing.daily_brief_time
            )
            timezone = (
                _validate_timezone(body["timezone"]) if "timezone" in body else existing.timezone
            )

            existing_settings = normalize_route_settings(existing.settings)
            nested_settings = body.get("settings")
            if nested_settings is not None and not isinstance(nested_settings, dict):
                raise ValueError("'settings' must be a JSON object.")

            merged_input: dict[str, Any] = {}
            if isinstance(nested_settings, dict):
                merged_input.update(nested_settings)
            for key in ("source_configs", "quiet_hours", "triage_enabled", "custom_instructions"):
                if key in body:
                    merged_input[key] = body[key]

            source_configs = (
                _validate_source_configs(merged_input["source_configs"], available_types)
                if "source_configs" in merged_input
                else existing_settings["source_configs"]
            )
            quiet_hours = (
                _validate_quiet_hours(merged_input["quiet_hours"], existing_settings["quiet_hours"])
                if "quiet_hours" in merged_input
                else existing_settings["quiet_hours"]
            )
            triage_enabled = (
                _validate_triage_enabled(merged_input["triage_enabled"])
                if "triage_enabled" in merged_input
                else existing_settings["triage_enabled"]
            )
            custom_instructions = (
                _validate_custom_instructions(merged_input["custom_instructions"])
                if "custom_instructions" in merged_input
                else existing_settings["custom_instructions"]
            )

            updated = RouteConfig(
                route_id=existing.route_id,
                session_key=existing.session_key,
                sources=sources,
                poll_interval_sec=poll_interval_sec,
                daily_brief_time=daily_brief_time,
                timezone=timezone,
                settings={
                    "source_configs": source_configs,
                    "quiet_hours": quiet_hours,
                    "triage_enabled": triage_enabled,
                    "custom_instructions": custom_instructions,
                },
            )
            store.upsert_route(updated, self._now_iso())
            route_meta = store.get_route_meta(route_id)

        return {"ok": True, "route": route_meta}

    def request_wake(self, route_id: str) -> dict[str, Any]:
        """Queue a durable manual wake for an existing route."""
        path = self._resolve_db_path()
        if path is None or not path.is_file():
            raise LookupError(f"Unknown route: {route_id}")

        with WaltzStore(path) as store:
            queued = store.request_manual_wake(route_id)

        if not queued:
            raise LookupError(f"Unknown route: {route_id}")
        return {"ok": True, "queued": True}

    def get_skills(self) -> dict[str, str]:
        """Return read-only bundled SKILL.md and OPERATOR.md contents."""
        skill_path = self._skills_dir / "SKILL.md"
        operator_path = self._skills_dir / "OPERATOR.md"
        return {
            "skill_md": skill_path.read_text(encoding="utf-8") if skill_path.is_file() else "",
            "operator_md": (
                operator_path.read_text(encoding="utf-8") if operator_path.is_file() else ""
            ),
        }

    def delete_route(self, route_id: str) -> dict[str, Any]:
        """Delete a route and all of its state, raising LookupError if not found."""
        path = self._resolve_db_path()
        if path is None or not path.is_file():
            raise LookupError(f"Unknown route: {route_id}")

        with WaltzStore(path) as store:
            deleted = store.delete_route(route_id)

        if not deleted:
            raise LookupError(f"Unknown route: {route_id}")
        return {"ok": True, "deleted": True}

    def create_timer(self, route_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Create a 1-shot follow-up timer for an existing route."""
        if not isinstance(body, dict):
            raise ValueError("Request body must be a JSON object.")

        path = self._resolve_db_path()
        if path is None or not path.is_file():
            raise LookupError(f"Unknown route: {route_id}")

        with WaltzStore(path) as store:
            if store.get_route(route_id) is None:
                raise LookupError(f"Unknown route: {route_id}")

            raw_title = body.get("title")
            if not isinstance(raw_title, str) or not raw_title.strip():
                raise ValueError("Follow-up 'title' must be a non-empty string.")
            title = raw_title.strip()

            now_utc = self._now_utc()
            now_iso = format_utc_timestamp(now_utc)

            raw_due_at = body.get("due_at")
            raw_delay = body.get("delay_minutes")

            if raw_due_at is not None and not (
                isinstance(raw_due_at, str) and not raw_due_at.strip()
            ):
                if not isinstance(raw_due_at, str):
                    raise ValueError("'due_at' must be an ISO-8601 timestamp string.")
                try:
                    resolved_due_at = format_utc_timestamp(parse_utc_timestamp(raw_due_at.strip()))
                except ValueError as exc:
                    raise ValueError(f"Invalid ISO-8601 due_at timestamp: {exc}") from exc
            elif raw_delay is not None:
                if isinstance(raw_delay, bool):
                    raise ValueError("'delay_minutes' must be a non-negative number.")
                try:
                    delay_min = float(raw_delay)
                except (TypeError, ValueError) as exc:
                    raise ValueError("'delay_minutes' must be a non-negative number.") from exc
                if delay_min < 0 or math.isnan(delay_min) or math.isinf(delay_min):
                    raise ValueError("'delay_minutes' must be a non-negative number.")
                resolved_due_at = format_utc_timestamp(now_utc + timedelta(minutes=delay_min))
            else:
                raise ValueError("Provide either 'due_at' or 'delay_minutes'.")

            payload = body.get("payload")
            if payload is not None and not isinstance(payload, dict):
                raise ValueError("Optional 'payload' must be a JSON object.")

            timer = store.add_timer(
                route_id,
                "followup",
                resolved_due_at,
                title,
                payload=payload,
                created_at=now_iso,
            )

        return {"ok": True, "timer": _timer_to_dict(timer)}

    def cancel_timer(self, route_id: str, timer_id: str) -> dict[str, Any]:
        """Cancel a pending timer; returns cancelled=False if missing or not pending."""
        path = self._resolve_db_path()
        if path is None or not path.is_file():
            return {"ok": True, "cancelled": False}

        with WaltzStore(path) as store:
            cancelled = store.cancel_timer(route_id, timer_id, self._now_iso())

        return {"ok": True, "cancelled": cancelled}

    def list_runs(
        self,
        route_id: str,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return paginated wake runs for an existing route."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 100:
            raise ValueError("'limit' must be an integer between 1 and 100.")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("'offset' must be an integer >= 0.")

        path = self._resolve_db_path()
        if path is None or not path.is_file():
            raise LookupError(f"Unknown route: {route_id}")

        with WaltzStore(path) as store:
            if store.get_route(route_id) is None:
                raise LookupError(f"Unknown route: {route_id}")
            items, total = store.list_runs(route_id, limit=limit, offset=offset)

        return {
            "route_id": route_id,
            "runs": items,
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": (offset + len(items)) < total,
        }

    def get_run_detail(self, route_id: str, run_id: int) -> dict[str, Any]:
        """Return detailed run record including trace, raising LookupError if not found."""
        path = self._resolve_db_path()
        if path is None or not path.is_file():
            raise LookupError(f"Unknown route or run: {route_id}/{run_id}")

        with WaltzStore(path) as store:
            if store.get_route(route_id) is None:
                raise LookupError(f"Unknown route: {route_id}")
            detail = store.get_run_detail(route_id, run_id)

        if detail is None:
            raise LookupError(f"Unknown run: {run_id}")
        return detail


_default_service = WaltzDashboardService()

try:
    from fastapi import APIRouter, Body, HTTPException
except ImportError:  # pragma: no cover - optional in minimal test environments
    APIRouter = None  # type: ignore[assignment]
    Body = None  # type: ignore[assignment]
    HTTPException = None  # type: ignore[assignment]


def create_router(service: WaltzDashboardService | None = None) -> Any:
    """Create a FastAPI APIRouter bound to the given WaltzDashboardService."""
    if APIRouter is None or Body is None or HTTPException is None:
        return None

    svc = service or _default_service
    api_router = APIRouter()

    @api_router.get("/overview")
    def get_overview() -> dict[str, Any]:
        return svc.overview()

    @api_router.put("/routes/{route_id}")
    def put_route(
        route_id: str,
        body: Annotated[dict[str, Any], Body()],
    ) -> dict[str, Any]:
        try:
            return svc.update_route(route_id, body)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api_router.delete("/routes/{route_id}")
    def delete_route(route_id: str) -> dict[str, Any]:
        try:
            return svc.delete_route(route_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api_router.post("/routes/{route_id}/wake")
    def post_wake(route_id: str) -> dict[str, Any]:
        try:
            return svc.request_wake(route_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api_router.get("/skills")
    def get_skills() -> dict[str, str]:
        return svc.get_skills()

    @api_router.post("/routes/{route_id}/timers")
    def post_timer(
        route_id: str,
        body: Annotated[dict[str, Any], Body()],
    ) -> dict[str, Any]:
        try:
            return svc.create_timer(route_id, body)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api_router.delete("/routes/{route_id}/timers/{timer_id}")
    def delete_timer(route_id: str, timer_id: str) -> dict[str, Any]:
        return svc.cancel_timer(route_id, timer_id)

    @api_router.get("/routes/{route_id}/runs")
    def get_route_runs(route_id: str, limit: int = 20, offset: int = 0) -> dict[str, Any]:
        try:
            return svc.list_runs(route_id, limit=limit, offset=offset)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api_router.get("/routes/{route_id}/runs/{run_id}")
    def get_run_detail(route_id: str, run_id: int) -> dict[str, Any]:
        try:
            return svc.get_run_detail(route_id, run_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return api_router


router = create_router(_default_service)
