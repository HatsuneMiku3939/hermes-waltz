"""Unit tests for pure zero-LLM deterministic route health checks (waltz.kernel.health)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from waltz.kernel.health import evaluate_route_health
from waltz.kernel.models import RouteConfig, SourceError
from waltz.kernel.store import WaltzStore, format_utc_timestamp


def _make_route(
    route_id: str = "personal",
    *,
    sources: tuple[str, ...] = ("gmail", "googlecalendar"),
    poll_interval_sec: int = 600,
    timezone: str = "UTC",
    settings: dict[str, Any] | None = None,
) -> RouteConfig:
    return RouteConfig(
        route_id=route_id,
        session_key="discord:dm:42",
        sources=sources,
        poll_interval_sec=poll_interval_sec,
        timezone=timezone,
        settings=settings or {},
    )


def _check_map(report_dict: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["code"]: item for item in report_dict["checks"]}


def test_healthy_route_passes_all_six_checks(tmp_path: Path) -> None:
    now = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
    now_iso = format_utc_timestamp(now)
    with WaltzStore(tmp_path / "waltz.db") as store:
        route = _make_route()
        store.upsert_route(route, now_iso)
        store.mark_seeded(route.route_id, format_utc_timestamp(now - timedelta(hours=2)))
        store.record_run(
            route.route_id,
            trigger="poll",
            started_at=format_utc_timestamp(now - timedelta(minutes=2)),
            finished_at=format_utc_timestamp(now - timedelta(minutes=2) + timedelta(seconds=1)),
            changed_events=0,
            due_timers=0,
            decision="SILENT",
            source_errors=[],
            trace={"sources_polled": ["gmail", "googlecalendar"], "triage": {"ran": False}},
        )

        report = evaluate_route_health(
            store,
            route,
            now=now,
            last_tick_at=now - timedelta(seconds=30),
            tick_interval_sec=60,
        )

    assert report.status == "healthy"
    assert report.alert_fingerprint is None
    assert report.summary == "All 6 checks passing"
    assert len(report.checks) == 6
    assert all(c.status == "ok" for c in report.checks)

    summary = report.to_summary_dict()
    assert summary == {
        "status": "healthy",
        "summary": "All 6 checks passing",
        "error_count": 0,
        "warning_count": 0,
        "failing_codes": [],
    }


def test_scheduler_stalled_heartbeat_and_paused_suppression(tmp_path: Path) -> None:
    now = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
    with WaltzStore(tmp_path / "waltz.db") as store:
        route = _make_route()
        store.upsert_route(route, format_utc_timestamp(now))

        stalled = evaluate_route_health(
            store,
            route,
            now=now,
            last_tick_at=now - timedelta(seconds=305),
            tick_interval_sec=60,
            paused=False,
        )
        checks = _check_map(stalled.to_dict())
        assert stalled.status == "unhealthy"
        assert checks["SCHEDULER_STALLED"]["status"] == "error"
        assert stalled.alert_fingerprint == '["SCHEDULER_STALLED"]'

        suppressed = evaluate_route_health(
            store,
            route,
            now=now,
            last_tick_at=now - timedelta(hours=2),
            tick_interval_sec=60,
            paused=True,
        )
        sup_checks = _check_map(suppressed.to_dict())
        assert suppressed.status == "healthy"
        assert sup_checks["SCHEDULER_STALLED"]["status"] == "ok"
        assert sup_checks["SCHEDULER_STALLED"]["details"]["paused"] is True


def test_scheduler_stalled_no_heartbeat_fallback_rules(tmp_path: Path) -> None:
    now = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
    with WaltzStore(tmp_path / "waltz.db") as store:
        # 1. Unseeded route -> ok
        route = _make_route(poll_interval_sec=600)
        store.upsert_route(route, format_utc_timestamp(now - timedelta(hours=2)))
        rep_unseeded = evaluate_route_health(store, route, now=now)
        assert _check_map(rep_unseeded.to_dict())["SCHEDULER_STALLED"]["status"] == "ok"

        # 2. Seeded > 3*poll_interval_sec ago, only outbox_retry run -> stalled
        store.mark_seeded(route.route_id, format_utc_timestamp(now - timedelta(minutes=45)))
        store.record_run(
            route.route_id,
            trigger="outbox_retry",
            started_at=format_utc_timestamp(now - timedelta(minutes=1)),
            finished_at=format_utc_timestamp(now - timedelta(minutes=1)),
            changed_events=0,
            due_timers=0,
            decision="DELIVERED",
            source_errors=[],
            trace={"sources_polled": [], "triage": {"ran": False}},
        )
        rep_stalled = evaluate_route_health(store, route, now=now)
        assert _check_map(rep_stalled.to_dict())["SCHEDULER_STALLED"]["status"] == "error"

        # 3. Inside quiet_hours -> suppressed
        quiet_route = _make_route(
            poll_interval_sec=600,
            settings={"quiet_hours": {"enabled": True, "start": "09:00", "end": "11:00"}},
        )
        store.upsert_route(quiet_route, format_utc_timestamp(now))
        rep_quiet = evaluate_route_health(store, quiet_route, now=now)
        assert _check_map(rep_quiet.to_dict())["SCHEDULER_STALLED"]["status"] == "ok"
        assert _check_map(rep_quiet.to_dict())["SCHEDULER_STALLED"]["details"]["quiet_hours_active"]

        # 4. poll_interval_sec == 0 -> suppressed
        timer_only = _make_route(poll_interval_sec=0)
        store.upsert_route(timer_only, format_utc_timestamp(now))
        rep_disabled = evaluate_route_health(store, timer_only, now=now)
        assert _check_map(rep_disabled.to_dict())["SCHEDULER_STALLED"]["status"] == "ok"


def test_workspace_dir_missing_only_for_full_triage_enabled(tmp_path: Path) -> None:
    now = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
    with WaltzStore(tmp_path / "waltz.db") as store:
        full_route = _make_route(
            settings={
                "triage_enabled": True,
                "triage_mode": "full",
                "workspace_dir": "/missing/dir",
            }
        )
        store.upsert_route(full_route, format_utc_timestamp(now))

        missing_report = evaluate_route_health(
            store,
            full_route,
            now=now,
            last_tick_at=now,
            dir_exists=lambda _p: False,
        )
        assert missing_report.status == "unhealthy"
        assert _check_map(missing_report.to_dict())["WORKSPACE_DIR_MISSING"]["status"] == "error"
        assert missing_report.alert_fingerprint == '["WORKSPACE_DIR_MISSING"]'

        present_report = evaluate_route_health(
            store,
            full_route,
            now=now,
            last_tick_at=now,
            dir_exists=lambda _p: True,
        )
        assert present_report.status == "healthy"

        light_route = _make_route(
            settings={
                "triage_enabled": True,
                "triage_mode": "light",
                "workspace_dir": "/missing/dir",
            }
        )
        store.upsert_route(light_route, format_utc_timestamp(now))
        light_report = evaluate_route_health(
            store,
            light_route,
            now=now,
            last_tick_at=now,
            dir_exists=lambda _p: False,
        )
        assert light_report.status == "healthy"


def test_delivery_unreachable_and_outbox_backlog_independent(tmp_path: Path) -> None:
    now = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
    with WaltzStore(tmp_path / "waltz.db") as store:
        route = _make_route()
        store.upsert_route(route, format_utc_timestamp(now))

        # Trigger DELIVERY_UNREACHABLE via 3 direct delivery failures.
        for i in range(3):
            store.record_direct_delivery_failure(
                route.route_id,
                now_iso=format_utc_timestamp(now - timedelta(minutes=3 - i)),
                error="Channel not found",
            )

        # Enqueue 1 pending outbox row older than 30 minutes -> OUTBOX_BACKLOG warning.
        store.enqueue_outbox(
            route.route_id,
            digest_hash="hash-old-1",
            summary="old pending item",
            payload_data={},
            now_iso=format_utc_timestamp(now - timedelta(minutes=35)),
            expires_at=format_utc_timestamp(now + timedelta(hours=5)),
            items=[],
            timer_ids=[],
        )

        report = evaluate_route_health(store, route, now=now, last_tick_at=now)
        checks = _check_map(report.to_dict())
        assert report.status == "unhealthy"
        assert checks["DELIVERY_UNREACHABLE"]["status"] == "error"
        assert checks["OUTBOX_BACKLOG"]["status"] == "warning"
        # DELIVERY_UNREACHABLE is excluded from alert_fingerprint, OUTBOX_BACKLOG is included.
        assert report.alert_fingerprint == '["OUTBOX_BACKLOG"]'


def test_outbox_backlog_triggers_on_count_threshold(tmp_path: Path) -> None:
    now = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
    with WaltzStore(tmp_path / "waltz.db") as store:
        route = _make_route()
        store.upsert_route(route, format_utc_timestamp(now))
        for idx in range(3):
            store.enqueue_outbox(
                route.route_id,
                digest_hash=f"hash-{idx}",
                summary=f"pending {idx}",
                payload_data={},
                now_iso=format_utc_timestamp(now - timedelta(minutes=1)),
                expires_at=format_utc_timestamp(now + timedelta(hours=5)),
                items=[],
                timer_ids=[],
            )

        count, oldest = store.get_pending_outbox_stats(route.route_id)
        assert count == 3
        assert oldest is not None

        report = evaluate_route_health(store, route, now=now, last_tick_at=now)
        assert report.status == "degraded"
        assert _check_map(report.to_dict())["OUTBOX_BACKLOG"]["status"] == "warning"


def test_triage_error_loop_ignores_non_triage_runs(tmp_path: Path) -> None:
    now = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
    with WaltzStore(tmp_path / "waltz.db") as store:
        route = _make_route()
        store.upsert_route(route, format_utc_timestamp(now))

        # 3 TRIAGE_ERROR runs with trace.triage.ran == True, interleaved with SILENT (ran=False).
        for idx in range(3):
            t_err = now - timedelta(minutes=10 - idx * 3)
            store.record_run(
                route.route_id,
                trigger="poll",
                started_at=format_utc_timestamp(t_err),
                finished_at=format_utc_timestamp(t_err + timedelta(seconds=2)),
                changed_events=1,
                due_timers=0,
                decision="TRIAGE_ERROR",
                source_errors=[],
                trace={"sources_polled": ["gmail"], "triage": {"ran": True}},
            )
            t_silent = t_err + timedelta(minutes=1)
            store.record_run(
                route.route_id,
                trigger="poll",
                started_at=format_utc_timestamp(t_silent),
                finished_at=format_utc_timestamp(t_silent + timedelta(seconds=1)),
                changed_events=0,
                due_timers=0,
                decision="SILENT",
                source_errors=[],
                trace={"sources_polled": ["gmail"], "triage": {"ran": False}},
            )

        report = evaluate_route_health(store, route, now=now, last_tick_at=now)
        checks = _check_map(report.to_dict())
        assert report.status == "unhealthy"
        assert checks["TRIAGE_ERROR_LOOP"]["status"] == "error"
        assert checks["TRIAGE_ERROR_LOOP"]["details"]["consecutive_triage_errors"] == 3

        # A successful triage run breaks the loop.
        store.record_run(
            route.route_id,
            trigger="poll",
            started_at=format_utc_timestamp(now - timedelta(seconds=30)),
            finished_at=format_utc_timestamp(now - timedelta(seconds=28)),
            changed_events=1,
            due_timers=0,
            decision="TRIAGED_SILENT",
            source_errors=[],
            trace={"sources_polled": ["gmail"], "triage": {"ran": True}},
        )
        recovered = evaluate_route_health(store, route, now=now, last_tick_at=now)
        assert _check_map(recovered.to_dict())["TRIAGE_ERROR_LOOP"]["status"] == "ok"


def test_source_consecutive_errors_partial_warning_and_all_error(tmp_path: Path) -> None:
    now = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
    with WaltzStore(tmp_path / "waltz.db") as store:
        route = _make_route(sources=("gmail", "googlecalendar"))
        store.upsert_route(route, format_utc_timestamp(now))
        store.record_source_poll_result(
            route.route_id,
            "gmail",
            ok=False,
            now_iso=format_utc_timestamp(now - timedelta(minutes=1)),
            error="rate limited",
        )
        store.record_source_poll_result(
            route.route_id,
            "googlecalendar",
            ok=True,
            now_iso=format_utc_timestamp(now - timedelta(minutes=1)),
        )

        for idx in range(3):
            ts = format_utc_timestamp(now - timedelta(minutes=5 - idx))
            store.record_run(
                route.route_id,
                trigger="poll",
                started_at=ts,
                finished_at=ts,
                changed_events=0,
                due_timers=0,
                decision="SILENT",
                source_errors=[SourceError(source="gmail", error="rate limited")],
                trace={"sources_polled": ["gmail", "googlecalendar"], "triage": {"ran": False}},
            )
        # outbox_retry run with no errors must not reset polling streak.
        store.record_run(
            route.route_id,
            trigger="outbox_retry",
            started_at=format_utc_timestamp(now - timedelta(seconds=30)),
            finished_at=format_utc_timestamp(now - timedelta(seconds=29)),
            changed_events=0,
            due_timers=0,
            decision="DELIVERED",
            source_errors=[],
            trace={"sources_polled": [], "triage": {"ran": False}},
        )

        partial = evaluate_route_health(store, route, now=now, last_tick_at=now)
        p_checks = _check_map(partial.to_dict())
        assert partial.status == "degraded"
        assert p_checks["SOURCE_CONSECUTIVE_ERRORS"]["status"] == "warning"
        assert p_checks["SOURCE_CONSECUTIVE_ERRORS"]["details"]["failing_sources"] == ["gmail"]
        assert partial.alert_fingerprint == json.dumps(
            ["SOURCE_CONSECUTIVE_ERRORS:gmail"],
            separators=(",", ":"),
        )

        # Now fail googlecalendar 3 times too -> all enabled sources failing -> error!
        store.record_source_poll_result(
            route.route_id,
            "googlecalendar",
            ok=False,
            now_iso=format_utc_timestamp(now),
            error="auth expired",
        )
        for idx in range(3):
            ts = format_utc_timestamp(now - timedelta(seconds=20 - idx * 5))
            store.record_run(
                route.route_id,
                trigger="poll",
                started_at=ts,
                finished_at=ts,
                changed_events=0,
                due_timers=0,
                decision="SILENT",
                source_errors=[
                    SourceError(source="gmail", error="rate limited"),
                    SourceError(source="googlecalendar", error="auth expired"),
                ],
                trace={"sources_polled": ["gmail", "googlecalendar"], "triage": {"ran": False}},
            )

        all_fail = evaluate_route_health(store, route, now=now, last_tick_at=now)
        a_checks = _check_map(all_fail.to_dict())
        assert all_fail.status == "unhealthy"
        assert a_checks["SOURCE_CONSECUTIVE_ERRORS"]["status"] == "error"
        assert set(a_checks["SOURCE_CONSECUTIVE_ERRORS"]["details"]["failing_sources"]) == {
            "gmail",
            "googlecalendar",
        }
        assert all_fail.alert_fingerprint == json.dumps(
            ["SOURCE_CONSECUTIVE_ERRORS:gmail", "SOURCE_CONSECUTIVE_ERRORS:googlecalendar"],
            separators=(",", ":"),
        )


def test_source_consecutive_errors_respects_enabled_custom_sources(tmp_path: Path) -> None:
    now = datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC)
    with WaltzStore(tmp_path / "waltz.db") as store:
        route = _make_route(
            sources=("gmail",),
            settings={
                "custom_sources": [
                    {
                        "name": "rss_feed",
                        "tool": "rss_fetch",
                    },
                ]
            },
        )
        # Simulate an unnormalized disabled entry alongside the enabled custom source.
        route.settings["custom_sources"].append(
            {"name": "disabled_feed", "enabled": False, "tool": "rss_fetch"}
        )
        store.upsert_route(route, format_utc_timestamp(now))
        store.record_source_poll_result(
            route.route_id,
            "gmail",
            ok=True,
            now_iso=format_utc_timestamp(now - timedelta(minutes=1)),
        )
        store.record_source_poll_result(
            route.route_id,
            "rss_feed",
            ok=False,
            now_iso=format_utc_timestamp(now - timedelta(minutes=1)),
            error="timeout",
        )
        store.record_source_poll_result(
            route.route_id,
            "disabled_feed",
            ok=False,
            now_iso=format_utc_timestamp(now - timedelta(minutes=1)),
            error="timeout",
        )

        for idx in range(3):
            ts = format_utc_timestamp(now - timedelta(minutes=5 - idx))
            store.record_run(
                route.route_id,
                trigger="poll",
                started_at=ts,
                finished_at=ts,
                changed_events=0,
                due_timers=0,
                decision="SILENT",
                source_errors=[
                    SourceError(source="rss_feed", error="timeout"),
                    SourceError(source="disabled_feed", error="timeout"),
                ],
                trace={"sources_polled": ["gmail", "rss_feed"], "triage": {"ran": False}},
            )

        partial = evaluate_route_health(store, route, now=now, last_tick_at=now)
        p_checks = _check_map(partial.to_dict())
        assert partial.status == "degraded"
        assert p_checks["SOURCE_CONSECUTIVE_ERRORS"]["status"] == "warning"
        assert p_checks["SOURCE_CONSECUTIVE_ERRORS"]["details"]["failing_sources"] == ["rss_feed"]
        assert p_checks["SOURCE_CONSECUTIVE_ERRORS"]["details"]["enabled_sources"] == [
            "gmail",
            "rss_feed",
        ]

        # Now fail gmail 3 times too -> both enabled sources ("gmail", "rss_feed") failing -> error.
        store.record_source_poll_result(
            route.route_id,
            "gmail",
            ok=False,
            now_iso=format_utc_timestamp(now),
            error="auth error",
        )
        for idx in range(3):
            ts = format_utc_timestamp(now - timedelta(seconds=20 - idx * 5))
            store.record_run(
                route.route_id,
                trigger="poll",
                started_at=ts,
                finished_at=ts,
                changed_events=0,
                due_timers=0,
                decision="SILENT",
                source_errors=[
                    SourceError(source="gmail", error="auth error"),
                    SourceError(source="rss_feed", error="timeout"),
                ],
                trace={"sources_polled": ["gmail", "rss_feed"], "triage": {"ran": False}},
            )

        all_fail = evaluate_route_health(store, route, now=now, last_tick_at=now)
        a_checks = _check_map(all_fail.to_dict())
        assert all_fail.status == "unhealthy"
        assert a_checks["SOURCE_CONSECUTIVE_ERRORS"]["status"] == "error"
        assert set(a_checks["SOURCE_CONSECUTIVE_ERRORS"]["details"]["failing_sources"]) == {
            "gmail",
            "rss_feed",
        }


def test_health_alert_state_persistence_and_legacy_schema_migration(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    # Create a legacy routes table lacking last_health_alert_* columns.
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE routes (
            route_id TEXT PRIMARY KEY,
            session_key TEXT NOT NULL,
            sources_json TEXT NOT NULL,
            poll_interval_sec INTEGER NOT NULL DEFAULT 600,
            daily_brief_time TEXT,
            timezone TEXT NOT NULL DEFAULT 'UTC',
            last_daily_brief_date TEXT,
            seeded_at TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        INSERT INTO routes (route_id, session_key, sources_json, updated_at)
        VALUES ('legacy', 'discord:dm:1', '[]', '2027-01-01T00:00:00+00:00')
        """
    )
    conn.commit()
    conn.close()

    with WaltzStore(db_path) as store:
        assert store.get_health_alert_state("legacy") == (None, None)
        store.set_health_alert_state("legacy", '["OUTBOX_BACKLOG"]', "2027-01-02T00:00:00+00:00")
        assert store.get_health_alert_state("legacy") == (
            '["OUTBOX_BACKLOG"]',
            "2027-01-02T00:00:00+00:00",
        )
        store.clear_health_alert_state("legacy")
        assert store.get_health_alert_state("legacy") == (None, None)
