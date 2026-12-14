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
from waltz.kernel.models import RouteConfig, TimerRecord  # noqa: E402
from waltz.kernel.store import (  # noqa: E402
    WaltzStore,
    format_utc_timestamp,
    parse_utc_timestamp,
)
from waltz.sources.registry import SourceRegistry  # noqa: E402

_HHMM_RE = re.compile(r"^(\d{2}):(\d{2})$")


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


def _validate_daily_brief_time(raw_time: Any) -> str | None:
    if raw_time is None:
        return None
    if not isinstance(raw_time, str):
        raise ValueError("'daily_brief_time' must be a string in HH:MM format or null.")
    stripped = raw_time.strip()
    if not stripped:
        return None
    match = _HHMM_RE.fullmatch(stripped)
    if match is None:
        raise ValueError(f"Invalid HH:MM daily_brief_time: {raw_time!r}")
    hour = int(match.group(1))
    minute = int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Out-of-range HH:MM daily_brief_time: {raw_time!r}")
    return f"{hour:02d}:{minute:02d}"


def _validate_timezone(raw_tz: Any) -> str:
    if not isinstance(raw_tz, str) or not raw_tz.strip():
        raise ValueError("'timezone' must be a non-empty IANA timezone name.")
    tz_name = raw_tz.strip()
    try:
        ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ValueError(f"Invalid IANA timezone: {tz_name!r}") from exc
    return tz_name


class WaltzDashboardService:
    """Pure-Python service backing the Hermes Waltz Dashboard API."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        db_path_resolver: Callable[[], Path | None] | None = None,
        source_registry: SourceRegistry | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._explicit_db_path = Path(db_path) if db_path is not None else None
        self._db_path_resolver = db_path_resolver or resolve_active_db_path
        self._registry = source_registry or SourceRegistry()
        self._now_fn = now_fn or (lambda: datetime.now(UTC))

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

            updated = RouteConfig(
                route_id=existing.route_id,
                session_key=existing.session_key,
                sources=sources,
                poll_interval_sec=poll_interval_sec,
                daily_brief_time=daily_brief_time,
                timezone=timezone,
            )
            store.upsert_route(updated, self._now_iso())
            route_meta = store.get_route_meta(route_id)

        return {"ok": True, "route": route_meta}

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

    return api_router


router = create_router(_default_service)
