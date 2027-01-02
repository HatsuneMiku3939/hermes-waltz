"""Inbound Scheduler Driver: async/thread wake loops, route concurrency, and retention."""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from waltz.hermes_adapter.config import PRUNE_INTERVAL_SEC
from waltz.hermes_adapter.profile_scope import (
    bind_profile_scope,
    import_hermes_constants,
    is_module_missing,
)
from waltz.kernel.engine import WaltzKernel
from waltz.kernel.health import evaluate_route_health, is_route_in_quiet_hours
from waltz.kernel.models import WakeResult
from waltz.kernel.ports import Clock, DeliveryAdapter
from waltz.kernel.scheduler import WaltzScheduler
from waltz.kernel.store import WaltzStore, format_utc_timestamp

logger = logging.getLogger("waltz.hermes_adapter.plugin")


def _resolve_estop_component(owner_home: Path) -> str:
    """Return a profile-scoped component name for ``agent.estop.check_paused``."""
    try:
        hermes_constants = import_hermes_constants()
    except Exception:
        hermes_constants = None
    profile_name_for_home = getattr(hermes_constants, "profile_name_for_home", None)
    if callable(profile_name_for_home):
        try:
            profile_name = profile_name_for_home(owner_home)
            if isinstance(profile_name, str) and profile_name.strip():
                return f"hermes-waltz:{profile_name.strip()}"
        except Exception:
            pass
    return f"hermes-waltz:{owner_home.expanduser().resolve(strict=False)}"


def _is_hermes_paused(owner_home: Path) -> bool:
    """Return True while Hermes ESTOP (``hermes pause``) is engaged.

    Returns False only when ``agent.estop`` itself is absent (Hermes < 1.1.0 or
    standalone offline environments). Any other import or runtime error fails
    safe (True) so autonomous ticks do not bypass an active pause.
    """
    try:
        from agent.estop import check_paused
    except ImportError as exc:
        if is_module_missing(exc, "agent.estop"):
            return False
        logger.warning(
            "Failed to import agent.estop.check_paused (%s); holding scheduler tick fail-safe",
            exc,
        )
        return True
    try:
        return bool(check_paused(_resolve_estop_component(owner_home), logger))
    except Exception as exc:
        logger.warning(
            "Failed to check Hermes pause state (%s); holding scheduler tick fail-safe",
            exc,
        )
        return True


class _SchedulerRunnerMixin:
    ctx: Any
    store: WaltzStore
    kernel: WaltzKernel
    scheduler: WaltzScheduler
    clock: Clock
    _owner_home: Path

    if TYPE_CHECKING:
        delivery_adapter: DeliveryAdapter
        _requires_task_multiplex: bool
        _retention_days: int
        _max_concurrent_routes: int
        _tick_interval_sec: float
        _last_prune_monotonic: float | None
        _last_tick_at: datetime | None
        _scheduler_task: asyncio.Task[Any] | None
        _scheduler_thread: threading.Thread | None
        _stop_event: threading.Event
        _stopped: bool

        def _sync_route_sources_from_store(self, route_id: str) -> None: ...

    @property
    def last_tick_at(self) -> datetime | None:
        """Return the UTC timestamp of the most recent active scheduler tick."""
        return getattr(self, "_last_tick_at", None)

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

    def _execute_route_wake(
        self,
        route_id: str,
        trigger: str,
        force_brief: bool,
    ) -> WakeResult | None:
        """Execute a single route wake with per-route exception isolation."""
        try:
            with bind_profile_scope(
                self._owner_home,
                multiplex=self._requires_task_multiplex,
            ):
                self._sync_route_sources_from_store(route_id)
                return self.kernel.wake_route(
                    route_id,
                    trigger=trigger,
                    force_brief=force_brief,
                )
        except Exception as exc:
            logger.warning(
                "Waltz %s wake failed for route %s: %s",
                trigger,
                route_id,
                exc,
            )
            return None

    def _maybe_prune_history(self) -> None:
        """Run throttled periodic history pruning at most once per PRUNE_INTERVAL_SEC."""
        if self._retention_days <= 0:
            return
        now_mono = time.monotonic()
        if (
            self._last_prune_monotonic is not None
            and (now_mono - self._last_prune_monotonic) < PRUNE_INTERVAL_SEC
        ):
            return
        self._last_prune_monotonic = now_mono
        try:
            pruned = self.store.prune_history(
                retention_days=self._retention_days,
                now_utc=self.clock.now_utc(),
            )
            if any(pruned.values()):
                logger.info(
                    "Pruned aged Waltz history (retention_days=%d): %s",
                    self._retention_days,
                    pruned,
                )
        except Exception as exc:
            logger.warning("Waltz history pruning failed: %s", exc)

    def _evaluate_health_transition_alerts(self) -> None:
        """Evaluate route health and emit one-shot pointer-only transition alerts."""
        now_utc = self.clock.now_utc()
        self._last_tick_at = now_utc
        now_iso = format_utc_timestamp(now_utc)
        for route in self.store.list_routes():
            try:
                report = evaluate_route_health(
                    self.store,
                    route,
                    now=now_utc,
                    last_tick_at=self.last_tick_at,
                    tick_interval_sec=self._tick_interval_sec,
                    paused=False,
                )
                prev_fingerprint, _prev_alerted_at = self.store.get_health_alert_state(
                    route.route_id
                )
                if report.alert_fingerprint is None:
                    if prev_fingerprint is not None:
                        self.store.clear_health_alert_state(route.route_id)
                    continue

                if report.alert_fingerprint == prev_fingerprint:
                    continue

                if any(
                    check.code == "DELIVERY_UNREACHABLE" and check.status != "ok"
                    for check in report.checks
                ):
                    continue

                if is_route_in_quiet_hours(route, now_utc):
                    continue

                failing_codes = ",".join(
                    check.code
                    for check in report.checks
                    if check.status != "ok" and check.code != "DELIVERY_UNREACHABLE"
                )
                content = (
                    f"[hermes-waltz] route={route.route_id} trigger=health_alert "
                    f"status={report.status} codes={failing_codes} — "
                    f'Call waltz_health(route_id="{route.route_id}") for details.'
                )
                try:
                    delivered = bool(self.delivery_adapter.deliver(route.session_key, content))
                except Exception as exc:
                    logger.warning(
                        "Waltz health alert delivery raised for route %s: %s",
                        route.route_id,
                        exc,
                    )
                    delivered = False
                if delivered:
                    self.store.set_health_alert_state(
                        route.route_id,
                        report.alert_fingerprint,
                        now_iso,
                    )
                else:
                    self.store.record_direct_delivery_failure(
                        route.route_id,
                        now_iso=now_iso,
                        error="Health alert delivery failed",
                    )
            except Exception as exc:
                logger.warning(
                    "Waltz health transition check failed for route %s: %s",
                    route.route_id,
                    exc,
                )

    def run_scheduler_tick_sync(self) -> list[WakeResult]:
        """Run one scheduler tick synchronously, executing manual and scheduled due wakes."""
        with bind_profile_scope(
            self._owner_home,
            multiplex=self._requires_task_multiplex,
        ):
            if _is_hermes_paused(self._owner_home):
                return []
            self._last_tick_at = self.clock.now_utc()
            self._maybe_prune_history()
            tasks: list[tuple[str, str, bool]] = []
            manual_woken: set[str] = set()

            for route in self.store.list_routes():
                if not self.store.consume_manual_wake(route.route_id):
                    continue
                manual_woken.add(route.route_id)
                tasks.append((route.route_id, "manual", False))

            for wake in self.scheduler.due_wakes():
                if wake.route_id in manual_woken and wake.trigger != "daily_brief":
                    continue
                tasks.append((wake.route_id, wake.trigger, wake.force_brief))

            if not tasks:
                self._evaluate_health_transition_alerts()
                return []

            if len(tasks) <= 1 or self._max_concurrent_routes <= 1:
                results: list[WakeResult] = []
                for route_id, trigger, force_brief in tasks:
                    result = self._execute_route_wake(route_id, trigger, force_brief)
                    if result is not None:
                        results.append(result)
                self._evaluate_health_transition_alerts()
                return results

            max_workers = min(self._max_concurrent_routes, len(tasks))
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=max_workers,
                thread_name_prefix="waltz-route",
            ) as executor:
                futures = [
                    executor.submit(self._execute_route_wake, route_id, trigger, force_brief)
                    for route_id, trigger, force_brief in tasks
                ]
                results = []
                for future in futures:
                    result = future.result()
                    if result is not None:
                        results.append(result)
                self._evaluate_health_transition_alerts()
                return results

    async def run_scheduler_tick(self) -> list[WakeResult]:
        """Run one scheduler tick, executing all due wakes off the event loop thread."""
        return await asyncio.to_thread(contextvars.Context().run, self.run_scheduler_tick_sync)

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
                try:
                    await self.run_scheduler_tick()
                except Exception:
                    logger.exception("Waltz background scheduler loop tick failed.")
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
