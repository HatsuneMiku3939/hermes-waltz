"""FastAPI dashboard backend and pure-Python service for Hermes Waltz."""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

if TYPE_CHECKING:
    from fastapi import APIRouter as _FastAPIRouter
    from fastapi import HTTPException as _FastAPIHTTPException
    from fastapi import Request

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

from waltz.hermes_adapter.db_path import resolve_active_db_path  # noqa: E402
from waltz.kernel.explain import explain_item  # noqa: E402
from waltz.kernel.health import evaluate_route_health  # noqa: E402
from waltz.kernel.models import TimerRecord, parse_duration_minutes  # noqa: E402
from waltz.kernel.store import (  # noqa: E402
    WaltzStore,
    format_utc_timestamp,
    parse_utc_timestamp,
    resolve_followup_item_link,
)
from waltz.sources.registry import SourceRegistry  # noqa: E402
from waltz.sources.validation import (  # noqa: E402
    MAX_CONFIG_BACKUP_BYTES,
    apply_route_update,
    export_route_config,
    prepare_route_import,
)

DEFAULT_AVAILABLE_SOURCES: tuple[str, ...] = (
    "googlecalendar",
    "gmail",
    "googletasks",
    "linear",
    "notion",
)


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
        "item_source": timer.item_source,
        "item_id": timer.item_id,
        "item_snapshot": timer.item_snapshot,
    }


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

    def _resolve_existing_db_path(
        self,
        route_id: str,
        *,
        error_message: str | None = None,
    ) -> Path:
        path = self._resolve_db_path()
        if path is None or not path.is_file():
            raise LookupError(error_message or f"Unknown route: {route_id}")
        return path

    def _now_utc(self) -> datetime:
        current = self._now_fn()
        if current.tzinfo is None:
            return current.replace(tzinfo=UTC)
        return current.astimezone(UTC)

    def _now_iso(self) -> str:
        return format_utc_timestamp(self._now_utc())

    def overview(self) -> dict[str, Any]:
        """Return DB status, available source types, and status for all bound routes."""
        registered_types = set(self._registry.available_types())
        available_sources = [
            source for source in DEFAULT_AVAILABLE_SOURCES if source in registered_types
        ]
        path = self._resolve_db_path()
        if path is None or not path.is_file():
            return {
                "db_path": None,
                "available_sources": available_sources,
                "routes": [],
            }

        now_utc = self._now_utc()
        with WaltzStore(path) as store:
            routes: list[dict[str, Any]] = []
            for route in store.list_routes():
                entry = store.route_status(route.route_id)
                entry["health"] = evaluate_route_health(store, route, now=now_utc).to_dict()
                routes.append(entry)

        return {
            "db_path": str(path),
            "available_sources": available_sources,
            "routes": routes,
        }

    def get_route_health(self, route_id: str) -> dict[str, Any]:
        """Return deterministic health report for an existing route."""
        path = self._resolve_existing_db_path(route_id)

        with WaltzStore(path) as store:
            route = store.get_route(route_id)
            if route is None:
                raise LookupError(f"Unknown route: {route_id}")
            return evaluate_route_health(store, route, now=self._now_utc()).to_dict()

    def update_route(self, route_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Validate and persist editable route settings while preserving session/seed metadata."""
        if not isinstance(body, dict):
            raise ValueError("Request body must be a JSON object.")

        path = self._resolve_existing_db_path(route_id)

        with WaltzStore(path) as store:
            existing = store.get_route(route_id)
            if existing is None:
                raise LookupError(f"Unknown route: {route_id}")

            available_types = self._registry.available_types()
            updated = apply_route_update(
                existing,
                body,
                available_types,
                merge_source_configs=False,
            )
            store.upsert_route(updated, self._now_iso())
            route_meta = store.get_route_meta(route_id)

        return {"ok": True, "route": route_meta}

    @staticmethod
    def _parse_import_request(body: Any) -> tuple[dict[str, Any], bool]:
        if not isinstance(body, dict):
            raise ValueError("Request body must be a JSON object.")
        unknown_keys = sorted(
            str(key) for key in body if key not in {"bundle", "apply_workspace_dir"}
        )
        if unknown_keys:
            raise ValueError(f"Unsupported key(s) in import request: {', '.join(unknown_keys)}.")
        bundle = body.get("bundle")
        if not isinstance(bundle, dict):
            raise ValueError("Request body must include a 'bundle' JSON object.")
        apply_workspace_dir = body.get("apply_workspace_dir", False)
        if not isinstance(apply_workspace_dir, bool):
            raise ValueError("'apply_workspace_dir' must be a boolean.")
        return bundle, apply_workspace_dir

    def export_route_config(self, route_id: str) -> dict[str, Any]:
        """Return portable schema_version=1 JSON configuration bundle for an existing route."""
        path = self._resolve_existing_db_path(route_id)

        with WaltzStore(path) as store:
            route = store.get_route(route_id)
            if route is None:
                raise LookupError(f"Unknown route: {route_id}")
            return export_route_config(route, exported_at=self._now_iso())

    def preview_route_import(self, route_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Validate and diff a route config backup bundle without mutating SQLite."""
        bundle, apply_workspace_dir = self._parse_import_request(body)
        path = self._resolve_existing_db_path(route_id)

        with WaltzStore(path) as store:
            existing = store.get_route(route_id)
            if existing is None:
                raise LookupError(f"Unknown route: {route_id}")
            result = prepare_route_import(
                existing,
                bundle,
                self._registry.available_types(),
                apply_workspace_dir=apply_workspace_dir,
            )

        return {
            "ok": True,
            "has_changes": result.has_changes,
            "diff": result.diff,
            "warnings": list(result.warnings),
        }

    def import_route_config(self, route_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Validate and apply a route config backup bundle while preserving bindings & state."""
        bundle, apply_workspace_dir = self._parse_import_request(body)
        path = self._resolve_existing_db_path(route_id)

        with WaltzStore(path) as store:
            existing = store.get_route(route_id)
            if existing is None:
                raise LookupError(f"Unknown route: {route_id}")
            result = prepare_route_import(
                existing,
                bundle,
                self._registry.available_types(),
                apply_workspace_dir=apply_workspace_dir,
            )
            store.upsert_route(result.updated, self._now_iso())
            route_meta = store.get_route_meta(route_id)

        return {
            "ok": True,
            "route": route_meta,
            "has_changes": result.has_changes,
            "diff": result.diff,
            "warnings": list(result.warnings),
        }

    def request_wake(self, route_id: str) -> dict[str, Any]:
        """Queue a durable manual wake for an existing route."""
        path = self._resolve_existing_db_path(route_id)

        with WaltzStore(path) as store:
            queued = store.request_manual_wake(route_id)

        if not queued:
            raise LookupError(f"Unknown route: {route_id}")
        return {"ok": True, "queued": True}

    def get_skills(self) -> dict[str, str]:
        """Return read-only bundled SKILL.md contents (with backward-compatible operator_md key)."""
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
        path = self._resolve_existing_db_path(route_id)

        with WaltzStore(path) as store:
            deleted = store.delete_route(route_id)

        if not deleted:
            raise LookupError(f"Unknown route: {route_id}")
        return {"ok": True, "deleted": True}

    def create_timer(self, route_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Create a 1-shot follow-up timer for an existing route."""
        if not isinstance(body, dict):
            raise ValueError("Request body must be a JSON object.")

        path = self._resolve_existing_db_path(route_id)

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
            raw_delay_str = body.get("delay")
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
            elif raw_delay_str is not None:
                delay_min = parse_duration_minutes(raw_delay_str)
                resolved_due_at = format_utc_timestamp(now_utc + timedelta(minutes=delay_min))
            elif raw_delay is not None:
                if isinstance(raw_delay, bool):
                    raise ValueError("'delay_minutes' must be a non-negative number.")
                try:
                    delay_minutes_float = float(raw_delay)
                except (TypeError, ValueError) as exc:
                    raise ValueError("'delay_minutes' must be a non-negative number.") from exc
                if (
                    delay_minutes_float < 0
                    or math.isnan(delay_minutes_float)
                    or math.isinf(delay_minutes_float)
                ):
                    raise ValueError("'delay_minutes' must be a non-negative number.")
                resolved_due_at = format_utc_timestamp(
                    now_utc + timedelta(minutes=delay_minutes_float)
                )
            else:
                raise ValueError("Provide 'due_at', 'delay' (e.g. '1h30m'), or 'delay_minutes'.")

            payload = body.get("payload")
            if payload is not None and not isinstance(payload, dict):
                raise ValueError("Optional 'payload' must be a JSON object.")

            item_source, item_id, item_snapshot, warning = resolve_followup_item_link(
                store,
                route_id,
                source=body.get("source"),
                item_id=body.get("item_id"),
                captured_at=now_iso,
            )

            timer = store.add_timer(
                route_id,
                "followup",
                resolved_due_at,
                title,
                payload=payload,
                created_at=now_iso,
                item_source=item_source,
                item_id=item_id,
                item_snapshot=item_snapshot,
            )

        result: dict[str, Any] = {"ok": True, "timer": _timer_to_dict(timer)}
        if warning:
            result["warning"] = warning
        return result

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

        path = self._resolve_existing_db_path(route_id)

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
        path = self._resolve_existing_db_path(
            route_id,
            error_message=f"Unknown route or run: {route_id}/{run_id}",
        )

        with WaltzStore(path) as store:
            if store.get_route(route_id) is None:
                raise LookupError(f"Unknown route: {route_id}")
            detail = store.get_run_detail(route_id, run_id)

        if detail is None:
            raise LookupError(f"Unknown run: {run_id}")
        return detail

    def explain_item(
        self,
        route_id: str,
        *,
        source: str,
        item_id: str,
    ) -> dict[str, Any]:
        """Return chronological 'Why' replay for a tracked item on an existing route."""
        clean_source = source.strip() if isinstance(source, str) else ""
        clean_item_id = item_id.strip() if isinstance(item_id, str) else ""
        if not clean_source:
            raise ValueError("Query parameter 'source' must be a non-empty string.")
        if not clean_item_id:
            raise ValueError("Query parameter 'item_id' must be a non-empty string.")

        path = self._resolve_existing_db_path(route_id)
        with WaltzStore(path) as store:
            if store.get_route(route_id) is None:
                raise LookupError(f"Unknown route: {route_id}")
            return explain_item(
                store,
                route_id,
                source=clean_source,
                item_id=clean_item_id,
            )


_default_service = WaltzDashboardService()

APIRouter: type[_FastAPIRouter] | None
Body: Any
HTTPException: type[_FastAPIHTTPException] | None
try:
    from fastapi import APIRouter as _APIRouter
    from fastapi import Body as _Body
    from fastapi import HTTPException as _HTTPException

    if not TYPE_CHECKING:
        from fastapi import Request

    APIRouter = _APIRouter
    Body = _Body
    HTTPException = _HTTPException
except ImportError:  # pragma: no cover - optional in minimal test environments
    APIRouter = None
    Body = None
    HTTPException = None
    if not TYPE_CHECKING:
        Request = None  # type: ignore[assignment,misc]


async def _read_bounded_json_object(request: Any) -> dict[str, Any]:
    """Read and parse a JSON object request body enforcing MAX_CONFIG_BACKUP_BYTES."""
    assert HTTPException is not None
    raw = await request.body()
    if len(raw) > MAX_CONFIG_BACKUP_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Request body exceeds maximum allowed size of {MAX_CONFIG_BACKUP_BYTES} bytes.",
        )
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Request body must be valid UTF-8 JSON: {exc}",
        ) from exc
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
    return parsed


def create_router(service: WaltzDashboardService | None = None) -> Any:
    """Create a FastAPI APIRouter bound to the given WaltzDashboardService."""
    if APIRouter is None or Body is None or HTTPException is None:
        return None

    svc = service or _default_service
    api_router = APIRouter()

    @api_router.get("/overview")
    def get_overview() -> dict[str, Any]:
        return svc.overview()

    @api_router.get("/routes/{route_id}/health")
    def get_route_health(route_id: str) -> dict[str, Any]:
        try:
            return svc.get_route_health(route_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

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

    @api_router.get("/routes/{route_id}/items/explain")
    def get_item_explain(
        route_id: str,
        source: str = "",
        item_id: str = "",
    ) -> dict[str, Any]:
        try:
            return svc.explain_item(route_id, source=source, item_id=item_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api_router.get("/routes/{route_id}/export")
    def get_route_export(route_id: str) -> dict[str, Any]:
        try:
            return svc.export_route_config(route_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api_router.post("/routes/{route_id}/import/preview")
    async def post_route_import_preview(route_id: str, request: Request) -> dict[str, Any]:
        body = await _read_bounded_json_object(request)
        try:
            return svc.preview_route_import(route_id, body)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api_router.post("/routes/{route_id}/import")
    async def post_route_import(route_id: str, request: Request) -> dict[str, Any]:
        body = await _read_bounded_json_object(request)
        try:
            return svc.import_route_config(route_id, body)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return api_router


router = create_router(_default_service)
