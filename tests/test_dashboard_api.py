"""Unit tests for the Hermes Waltz Dashboard API service and FastAPI router."""

from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from dashboard.plugin_api import WaltzDashboardService, create_router
from waltz.kernel.models import RouteConfig, SourceError
from waltz.kernel.store import WaltzStore

try:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:
    FastAPI = None  # type: ignore[assignment]
    TestClient = None  # type: ignore[assignment]
    HAS_FASTAPI = False


def _seed_sample_db(db_path: Path) -> None:
    with WaltzStore(db_path) as store:
        store.upsert_route(
            RouteConfig(
                route_id="personal",
                session_key="telegram:dm:12345",
                sources=("googlecalendar",),
                poll_interval_sec=600,
                daily_brief_time="08:00",
                timezone="Asia/Tokyo",
            ),
            "2026-12-14T00:00:00+00:00",
        )
        store.mark_seeded("personal", "2026-12-14T00:01:00+00:00")
        store.update_last_daily_brief_date(
            "personal",
            "2026-12-14",
            "2026-12-14T00:02:00+00:00",
        )
        store.add_timer(
            "personal",
            "followup",
            "2026-12-14T15:00:00+00:00",
            "Check flight gate",
            created_at="2026-12-14T12:00:00+00:00",
            timer_id="timer-1",
        )
        store.record_run(
            "personal",
            trigger="poll",
            started_at="2026-12-14T12:00:00+00:00",
            finished_at="2026-12-14T12:00:02+00:00",
            changed_events=2,
            due_timers=0,
            decision="delivered",
            source_errors=[SourceError(source="gmail", error="timeout")],
        )


class TestWaltzDashboardService(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "waltz.db"
        self.fixed_now = datetime(2026, 12, 14, 13, 0, 0, tzinfo=UTC)
        self.service = WaltzDashboardService(
            db_path=self.db_path,
            now_fn=lambda: self.fixed_now,
        )

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_overview_when_db_does_not_exist(self) -> None:
        result = self.service.overview()
        self.assertIsNone(result["db_path"])
        self.assertEqual(result["routes"], [])
        self.assertIn("googlecalendar", result["available_sources"])
        self.assertIn("gmail", result["available_sources"])
        self.assertIn("weather", result["available_sources"])
        self.assertFalse(self.db_path.exists())

    def test_overview_with_routes_timers_and_runs(self) -> None:
        _seed_sample_db(self.db_path)

        result = self.service.overview()
        self.assertEqual(result["db_path"], str(self.db_path))
        self.assertEqual(len(result["routes"]), 1)

        route_entry = result["routes"][0]
        self.assertEqual(route_entry["route"]["route_id"], "personal")
        self.assertEqual(route_entry["route"]["session_key"], "telegram:dm:12345")
        self.assertEqual(route_entry["route"]["sources"], ["googlecalendar"])
        self.assertEqual(len(route_entry["active_timers"]), 1)
        self.assertEqual(route_entry["active_timers"][0]["id"], "timer-1")
        self.assertEqual(len(route_entry["recent_runs"]), 1)
        self.assertEqual(route_entry["recent_runs"][0]["decision"], "delivered")
        self.assertEqual(
            route_entry["source_errors"],
            [{"source": "gmail", "error": "timeout"}],
        )

    def test_update_route_happy_path_preserves_session_and_seed_metadata(self) -> None:
        _seed_sample_db(self.db_path)

        updated = self.service.update_route(
            "personal",
            {
                "sources": ["googlecalendar", "gmail", "weather"],
                "poll_interval_sec": 300,
                "daily_brief_time": "07:30",
                "timezone": "America/New_York",
            },
        )
        self.assertTrue(updated["ok"])
        route = updated["route"]
        self.assertEqual(route["session_key"], "telegram:dm:12345")
        self.assertEqual(route["seeded_at"], "2026-12-14T00:01:00+00:00")
        self.assertEqual(route["last_daily_brief_date"], "2026-12-14")
        self.assertEqual(route["sources"], ["googlecalendar", "gmail", "weather"])
        self.assertEqual(route["poll_interval_sec"], 300)
        self.assertEqual(route["daily_brief_time"], "07:30")
        self.assertEqual(route["timezone"], "America/New_York")

        cleared = self.service.update_route("personal", {"daily_brief_time": ""})
        self.assertIsNone(cleared["route"]["daily_brief_time"])

    def test_update_route_validation_errors(self) -> None:
        _seed_sample_db(self.db_path)

        with self.assertRaises(ValueError):
            self.service.update_route("personal", {"daily_brief_time": "25:99"})

        with self.assertRaises(ValueError):
            self.service.update_route("personal", {"timezone": "Mars/Olympus"})

        with self.assertRaises(ValueError):
            self.service.update_route("personal", {"poll_interval_sec": -10})

        with self.assertRaises(ValueError):
            self.service.update_route("personal", {"poll_interval_sec": True})

        with self.assertRaises(ValueError):
            self.service.update_route("personal", {"sources": ["nonexistent_source"]})

        with self.assertRaises(LookupError):
            self.service.update_route("missing-route", {"poll_interval_sec": 60})

    def test_create_and_cancel_timer(self) -> None:
        _seed_sample_db(self.db_path)

        by_delay = self.service.create_timer(
            "personal",
            {"title": "Review PR", "delay_minutes": 45},
        )
        self.assertTrue(by_delay["ok"])
        self.assertEqual(by_delay["timer"]["title"], "Review PR")
        self.assertEqual(by_delay["timer"]["due_at"], "2026-12-14T13:45:00+00:00")
        self.assertEqual(by_delay["timer"]["status"], "pending")

        by_due_at = self.service.create_timer(
            "personal",
            {"title": "Standup prep", "due_at": "2026-12-14T16:30:00+00:00"},
        )
        self.assertTrue(by_due_at["ok"])
        self.assertEqual(by_due_at["timer"]["due_at"], "2026-12-14T16:30:00+00:00")

        timer_id = by_delay["timer"]["id"]
        cancelled_first = self.service.cancel_timer("personal", timer_id)
        self.assertEqual(cancelled_first, {"ok": True, "cancelled": True})

        cancelled_second = self.service.cancel_timer("personal", timer_id)
        self.assertEqual(cancelled_second, {"ok": True, "cancelled": False})

        cancelled_missing = self.service.cancel_timer("personal", "no-such-timer")
        self.assertEqual(cancelled_missing, {"ok": True, "cancelled": False})

    def test_create_timer_validation_and_unknown_route(self) -> None:
        _seed_sample_db(self.db_path)

        with self.assertRaises(LookupError):
            self.service.create_timer("unknown", {"title": "Hi", "delay_minutes": 5})

        with self.assertRaises(ValueError):
            self.service.create_timer("personal", {"title": "   ", "delay_minutes": 5})

        with self.assertRaises(ValueError):
            self.service.create_timer("personal", {"title": "No time"})

        with self.assertRaises(ValueError):
            self.service.create_timer("personal", {"title": "Negative", "delay_minutes": -1})

        with self.assertRaises(ValueError):
            self.service.create_timer("personal", {"title": "Bad ISO", "due_at": "not-a-date"})

    def test_delete_route(self) -> None:
        _seed_sample_db(self.db_path)

        deleted = self.service.delete_route("personal")
        self.assertEqual(deleted, {"ok": True, "deleted": True})
        self.assertEqual(self.service.overview()["routes"], [])

        with self.assertRaises(LookupError):
            self.service.delete_route("personal")


@unittest.skipUnless(HAS_FASTAPI, "fastapi is not installed in this Python environment")
class TestWaltzDashboardRouter(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "waltz.db"
        _seed_sample_db(self.db_path)
        fixed_now = datetime(2026, 12, 14, 13, 0, 0, tzinfo=UTC)
        service = WaltzDashboardService(db_path=self.db_path, now_fn=lambda: fixed_now)
        app = FastAPI()
        app.include_router(create_router(service), prefix="/api/plugins/hermes-waltz")
        self.client = TestClient(app)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_fastapi_routes_status_codes(self) -> None:
        resp = self.client.get("/api/plugins/hermes-waltz/overview")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["routes"]), 1)

        ok_put = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "sources": ["gmail"],
                "poll_interval_sec": 120,
                "daily_brief_time": "09:15",
                "timezone": "UTC",
            },
        )
        self.assertEqual(ok_put.status_code, 200)
        self.assertEqual(ok_put.json()["route"]["sources"], ["gmail"])

        bad_put = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={"daily_brief_time": "25:99"},
        )
        self.assertEqual(bad_put.status_code, 400)

        missing_put = self.client.put(
            "/api/plugins/hermes-waltz/routes/unknown",
            json={"poll_interval_sec": 60},
        )
        self.assertEqual(missing_put.status_code, 404)

        post_timer = self.client.post(
            "/api/plugins/hermes-waltz/routes/personal/timers",
            json={"title": "Follow up", "delay_minutes": 15},
        )
        self.assertEqual(post_timer.status_code, 200)
        timer_id = post_timer.json()["timer"]["id"]

        bad_timer = self.client.post(
            "/api/plugins/hermes-waltz/routes/personal/timers",
            json={"title": ""},
        )
        self.assertEqual(bad_timer.status_code, 400)

        cancel_resp = self.client.delete(
            f"/api/plugins/hermes-waltz/routes/personal/timers/{timer_id}"
        )
        self.assertEqual(cancel_resp.status_code, 200)
        self.assertTrue(cancel_resp.json()["cancelled"])

        delete_ok = self.client.delete("/api/plugins/hermes-waltz/routes/personal")
        self.assertEqual(delete_ok.status_code, 200)
        self.assertTrue(delete_ok.json()["deleted"])

        delete_again = self.client.delete("/api/plugins/hermes-waltz/routes/personal")
        self.assertEqual(delete_again.status_code, 404)


if __name__ == "__main__":
    unittest.main()
