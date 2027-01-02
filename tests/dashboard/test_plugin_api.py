"""Unit tests for the Hermes Waltz Dashboard API service and FastAPI router."""

from __future__ import annotations

import concurrent.futures
import contextvars
import os
import sys
import tempfile
import threading
import types
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

from dashboard.plugin_api import WaltzDashboardService, create_router
from waltz.kernel.models import (
    DEFAULT_BRIEF_INSTRUCTIONS,
    DEFAULT_TRIAGE_INSTRUCTIONS,
    RouteConfig,
    SourceError,
)
from waltz.kernel.store import WaltzStore
from waltz.sources.validation import validate_auto_actions, validate_triage_rules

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
            trace={
                "sources_polled": ["googlecalendar"],
                "fetched_count": 1,
                "items": [
                    {
                        "source": "googlecalendar",
                        "item_id": "evt-1",
                        "kind": "calendar_event",
                        "title": "Flight Check-in",
                        "status": "changed",
                        "snapshot_hash": "abcd1234abcd1234",
                        "timestamp": "2026-12-14T14:00:00+00:00",
                        "unread": None,
                    }
                ],
                "due_timers": [],
                "triage": {
                    "ran": True,
                    "skipped_reason": None,
                    "notify": True,
                    "urgency": "high",
                    "reason": "upcoming flight",
                    "selected_item_ids": ["evt-1"],
                },
                "delivery": {
                    "attempted": True,
                    "delivered": True,
                    "digest_hash": "deadbeef00112233",
                    "payload_preview": "[hermes-waltz] route=personal ...",
                },
            },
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
        self.assertEqual(
            result["available_sources"],
            ["googlecalendar", "gmail", "googletasks", "linear", "notion"],
        )
        self.assertFalse(self.db_path.exists())

    def test_update_route_round_trips_googletasks_linear_and_notion_configs(self) -> None:
        _seed_sample_db(self.db_path)
        db_compact = "260beeb057b480dfacc9c3620f730dee"
        db_uuid = "260beeb0-57b4-80df-acc9-c3620f730dee"

        with self.assertRaisesRegex(ValueError, "database_ids"):
            self.service.update_route(
                "personal",
                {"sources": ["googlecalendar", "notion"]},
            )

        updated = self.service.update_route(
            "personal",
            {
                "sources": ["googlecalendar", "googletasks", "linear", "notion"],
                "source_configs": {
                    "googletasks": {
                        "show_completed": False,
                        "due_lookahead_days": 7,
                        "tasklist_filter": ["Work"],
                        "max_results": 30,
                    },
                    "linear": {
                        "assignee_id": "me",
                        "project_id": "proj-1",
                        "exclude_completed": True,
                        "max_results": 40,
                    },
                    "notion": {
                        "database_ids": [f"https://www.notion.so/team/Board-{db_compact}?v=1"],
                        "sort_timestamp": "last_edited_time",
                        "status_property": "Status",
                        "due_property": "Due Date",
                        "max_results": 25,
                    },
                },
            },
        )
        route = updated["route"]
        self.assertEqual(
            route["sources"],
            ["googlecalendar", "googletasks", "linear", "notion"],
        )
        sc = route["settings"]["source_configs"]
        self.assertEqual(sc["googletasks"]["due_lookahead_days"], 7)
        self.assertEqual(sc["linear"]["project_id"], "proj-1")
        self.assertEqual(sc["notion"]["database_ids"], [db_uuid])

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
        self.assertEqual(route_entry["total_runs"], 1)
        self.assertEqual(route_entry["recent_runs"][0]["decision"], "delivered")
        self.assertEqual(
            route_entry["source_errors"],
            [{"source": "gmail", "error": "timeout"}],
        )
        self.assertEqual(
            route_entry["route"]["settings"],
            {
                "source_configs": {},
                "custom_sources": [],
                "quiet_hours": {"enabled": False, "start": "23:00", "end": "07:00"},
                "daily_brief_enabled": True,
                "brief_instructions": DEFAULT_BRIEF_INSTRUCTIONS,
                "triage_enabled": True,
                "triage_mode": "light",
                "triage_context_detail": "medium",
                "triage_timeout_sec": 300,
                "triage_model": "",
                "triage_provider": "",
                "triage_instructions": DEFAULT_TRIAGE_INSTRUCTIONS,
                "triage_rules": [],
                "auto_actions": [],
                "workspace_dir": "",
            },
        )
        self.assertFalse(route_entry["route"]["pending_manual_wake"])

    def test_update_route_happy_path_preserves_session_and_seed_metadata(self) -> None:
        """[UI-AC-001] Webapp route update validates and persists settings while preserving bind metadata."""
        _seed_sample_db(self.db_path)

        updated = self.service.update_route(
            "personal",
            {
                "sources": ["googlecalendar", "gmail", "phone_reminders"],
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
        self.assertEqual(route["sources"], ["googlecalendar", "gmail", "phone_reminders"])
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

    def test_duplicate_rule_ids_rejected(self) -> None:
        _seed_sample_db(self.db_path)

        dup_auto = [
            {"id": "dup-1", "title": "Rule A", "instruction": "Do A."},
            {"id": " dup-1 ", "title": "Rule B", "instruction": "Do B."},
        ]
        with self.assertRaisesRegex(ValueError, "Duplicate 'auto_actions' id: 'dup-1'"):
            validate_auto_actions(dup_auto)
        with self.assertRaisesRegex(ValueError, "Duplicate 'auto_actions' id: 'dup-1'"):
            self.service.update_route("personal", {"auto_actions": dup_auto})

        dup_triage = [
            {"id": "tr-dup", "title": "Triage A", "instruction": "Check A."},
            {"id": "tr-dup", "title": "Triage B", "instruction": "Check B."},
        ]
        with self.assertRaisesRegex(ValueError, "Duplicate 'triage_rules' id: 'tr-dup'"):
            validate_triage_rules(dup_triage)
        with self.assertRaisesRegex(ValueError, "Duplicate 'triage_rules' id: 'tr-dup'"):
            self.service.update_route("personal", {"triage_rules": dup_triage})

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

    def test_list_runs_pagination_and_validation(self) -> None:
        _seed_sample_db(self.db_path)
        with WaltzStore(self.db_path) as store:
            for idx in range(4):
                store.record_run(
                    "personal",
                    trigger="poll",
                    started_at=f"2026-12-14T12:1{idx}:00+00:00",
                    finished_at=f"2026-12-14T12:1{idx}:01+00:00",
                    changed_events=idx,
                    due_timers=0,
                    decision="SILENT",
                    source_errors=[],
                )

        page1 = self.service.list_runs("personal", limit=2, offset=0)
        self.assertEqual(page1["route_id"], "personal")
        self.assertEqual(page1["total"], 5)
        self.assertEqual(page1["limit"], 2)
        self.assertEqual(page1["offset"], 0)
        self.assertEqual(len(page1["runs"]), 2)
        self.assertTrue(page1["has_more"])

        page2 = self.service.list_runs("personal", limit=2, offset=2)
        self.assertEqual(page2["total"], 5)
        self.assertEqual(len(page2["runs"]), 2)
        self.assertTrue(page2["has_more"])

        page3 = self.service.list_runs("personal", limit=2, offset=4)
        self.assertEqual(page3["total"], 5)
        self.assertEqual(len(page3["runs"]), 1)
        self.assertFalse(page3["has_more"])

        # Bounds validation -> ValueError
        for bad_kwargs in (
            {"limit": 0, "offset": 0},
            {"limit": 101, "offset": 0},
            {"limit": -5, "offset": 0},
            {"limit": 20, "offset": -1},
            {"limit": True, "offset": 0},
            {"limit": 20, "offset": False},
        ):
            with self.assertRaises(ValueError):
                self.service.list_runs("personal", **bad_kwargs)

        # Unknown route -> LookupError
        with self.assertRaises(LookupError):
            self.service.list_runs("missing", limit=20, offset=0)

    def test_create_timer_with_inbox_item_link_and_warning(self) -> None:
        from waltz.kernel.models import InboxItem

        _seed_sample_db(self.db_path)
        with WaltzStore(self.db_path) as store:
            store.upsert_and_diff_events(
                "personal",
                [
                    InboxItem(
                        source="gmail",
                        item_id="msg-dash-1",
                        kind="email",
                        snapshot_hash="hash-dash-1",
                        metadata={"subject": "Invoice #104", "sender": "billing@example.com"},
                    )
                ],
                "2026-12-14T12:30:00+00:00",
            )

        res_ok = self.service.create_timer(
            "personal",
            {
                "title": "Follow up on invoice",
                "delay": "1h",
                "source": "gmail",
                "item_id": "msg-dash-1",
            },
        )
        self.assertTrue(res_ok["ok"])
        self.assertNotIn("warning", res_ok)
        self.assertEqual(res_ok["timer"]["item_source"], "gmail")
        self.assertEqual(res_ok["timer"]["item_id"], "msg-dash-1")
        self.assertTrue(res_ok["timer"]["item_snapshot"]["found"])
        self.assertEqual(
            res_ok["timer"]["item_snapshot"]["metadata"]["subject"],
            "Invoice #104",
        )

        res_miss = self.service.create_timer(
            "personal",
            {
                "title": "Follow up on missing item",
                "delay": "2h",
                "source": "gmail",
                "item_id": "msg-missing",
            },
        )
        self.assertTrue(res_miss["ok"])
        self.assertIn("warning", res_miss)
        self.assertEqual(res_miss["timer"]["item_source"], "gmail")
        self.assertEqual(res_miss["timer"]["item_id"], "msg-missing")
        self.assertFalse(res_miss["timer"]["item_snapshot"]["found"])

        with self.assertRaises(ValueError):
            self.service.create_timer(
                "personal",
                {"title": "Partial link", "delay": "30m", "source": "gmail"},
            )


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

        post_human_delay = self.client.post(
            "/api/plugins/hermes-waltz/routes/personal/timers",
            json={"title": "Follow up human delay", "delay": "2h15m"},
        )
        self.assertEqual(post_human_delay.status_code, 200)
        self.assertEqual(
            post_human_delay.json()["timer"]["due_at"],
            "2026-12-14T15:15:00+00:00",
        )

        bad_delay_timer = self.client.post(
            "/api/plugins/hermes-waltz/routes/personal/timers",
            json={"title": "Bad delay", "delay": "nope"},
        )
        self.assertEqual(bad_delay_timer.status_code, 400)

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

    def test_fastapi_rich_settings_wake_and_skills(self) -> None:
        # PUT rich settings
        resp = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "sources": ["gmail", "googlecalendar"],
                "source_configs": {
                    "gmail": {"query": "is:unread label:important", "max_results": 15},
                    "googlecalendar": {
                        "calendar_id": "work@acme.com",
                        "lookahead_hours": 48,
                        "max_results": 25,
                    },
                },
                "quiet_hours": {"enabled": True, "start": "22:30", "end": "06:30"},
                "daily_brief_enabled": False,
                "brief_instructions": "Short morning schedule only.",
                "triage_enabled": False,
                "triage_mode": "full",
                "triage_instructions": "Prioritize flight alerts.",
            },
        )
        self.assertEqual(resp.status_code, 200)
        settings = resp.json()["route"]["settings"]
        self.assertEqual(
            settings["source_configs"]["gmail"],
            {"query": "is:unread label:important", "max_results": 15},
        )
        self.assertEqual(
            settings["source_configs"]["googlecalendar"],
            {"calendar_id": "work@acme.com", "lookahead_hours": 48, "max_results": 25},
        )
        self.assertEqual(
            settings["quiet_hours"],
            {"enabled": True, "start": "22:30", "end": "06:30"},
        )
        self.assertFalse(settings["daily_brief_enabled"])
        self.assertEqual(settings["brief_instructions"], "Short morning schedule only.")
        self.assertFalse(settings["triage_enabled"])
        self.assertEqual(settings["triage_mode"], "full")
        self.assertEqual(settings["triage_instructions"], "Prioritize flight alerts.")
        self.assertNotIn("custom_instructions", settings)

        # Explicitly clearing instructions to "" is allowed; None resets to default.
        resp_clear = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={"brief_instructions": "", "triage_instructions": ""},
        )
        self.assertEqual(resp_clear.status_code, 200)
        self.assertEqual(resp_clear.json()["route"]["settings"]["brief_instructions"], "")
        self.assertEqual(resp_clear.json()["route"]["settings"]["triage_instructions"], "")

        resp_reset = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={"brief_instructions": None, "triage_instructions": None},
        )
        self.assertEqual(resp_reset.status_code, 200)
        self.assertEqual(
            resp_reset.json()["route"]["settings"]["brief_instructions"],
            DEFAULT_BRIEF_INSTRUCTIONS,
        )
        self.assertEqual(
            resp_reset.json()["route"]["settings"]["triage_instructions"],
            DEFAULT_TRIAGE_INSTRUCTIONS,
        )

        # Switch triage_mode back to 'light', set triage_timeout_sec and workspace_dir
        resp_light = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "triage_mode": "light",
                "triage_timeout_sec": 450,
                "workspace_dir": "  /srv/workspaces/personal  ",
            },
        )
        self.assertEqual(resp_light.status_code, 200)
        self.assertEqual(resp_light.json()["route"]["settings"]["triage_mode"], "light")
        self.assertEqual(resp_light.json()["route"]["settings"]["triage_timeout_sec"], 450)
        self.assertEqual(
            resp_light.json()["route"]["settings"]["workspace_dir"],
            "/srv/workspaces/personal",
        )

        # Validation errors on rich settings
        bad_payloads = [
            {"quiet_hours": {"enabled": True, "start": "25:00", "end": "07:00"}},
            {"quiet_hours": {"enabled": True, "start": "23:00", "end": "7:00"}},
            {"daily_brief_enabled": "yes"},
            {"brief_instructions": 123},
            {"brief_instructions": "x" * 10_001},
            {"triage_enabled": "yes"},
            {"triage_mode": "invalid"},
            {"triage_mode": 123},
            {"triage_timeout_sec": 9},
            {"triage_timeout_sec": 1801},
            {"triage_timeout_sec": True},
            {"triage_timeout_sec": "300"},
            {"workspace_dir": 123},
            {"workspace_dir": "x" * 1025},
            {"triage_instructions": 123},
            {"triage_instructions": "x" * 10_001},
            {"source_configs": {"gmail": {"max_results": 0}}},
            {"source_configs": {"gmail": {"max_results": 500}}},
            {"source_configs": {"gmail": {"track_vanished": "yes"}}},
            {"source_configs": {"gmail": {"max_refetch_per_poll": 0}}},
            {"source_configs": {"gmail": {"max_refetch_per_poll": 51}}},
            {"source_configs": {"googlecalendar": {"lookahead_hours": 0}}},
            {"source_configs": {"googlecalendar": {"lookahead_hours": 1000}}},
            {"source_configs": {"googlecalendar": {"track_vanished": "no"}}},
            {"source_configs": {"googlecalendar": {"max_refetch_per_poll": 0}}},
            {"source_configs": {"googlecalendar": {"max_refetch_per_poll": 51}}},
            {"source_configs": {"unknown_src": {"foo": "bar"}}},
        ]
        for payload in bad_payloads:
            bad_resp = self.client.put(
                "/api/plugins/hermes-waltz/routes/personal",
                json=payload,
            )
            self.assertEqual(bad_resp.status_code, 400, f"Expected 400 for {payload!r}")

        # POST /routes/{route_id}/wake
        wake_resp = self.client.post("/api/plugins/hermes-waltz/routes/personal/wake")
        self.assertEqual(wake_resp.status_code, 200)
        self.assertEqual(wake_resp.json(), {"ok": True, "queued": True})

        overview = self.client.get("/api/plugins/hermes-waltz/overview").json()
        self.assertTrue(overview["routes"][0]["route"]["pending_manual_wake"])

        missing_wake = self.client.post("/api/plugins/hermes-waltz/routes/missing/wake")
        self.assertEqual(missing_wake.status_code, 404)

        # GET /skills
        skills_resp = self.client.get("/api/plugins/hermes-waltz/skills")
        self.assertEqual(skills_resp.status_code, 200)
        skills_data = skills_resp.json()
        self.assertIn("Hermes Waltz Operator Skill", skills_data["skill_md"])
        self.assertIn("Source & Query Pitfalls", skills_data["skill_md"])
        self.assertEqual(skills_data["operator_md"], "")

    def test_fastapi_extra_params_and_custom_sources(self) -> None:
        resp = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "source_configs": {
                    "gmail": {
                        "query": "is:unread",
                        "extra_params": {"include_spam_trash": False},
                    },
                    "googlecalendar": {
                        "single_events": True,
                        "order_by": "startTime",
                        "extra_params": {"showDeleted": False},
                    },
                },
                "custom_sources": [
                    {
                        "name": "linear-issues",
                        "tool": "connectors__linear__LIST_ISSUES",
                        "params": {"team": "ENG"},
                        "items_path": "data.issues",
                        "id_field": "id",
                        "title_field": "title",
                        "timestamp_field": "updatedAt",
                        "snippet_field": "description",
                    }
                ],
            },
        )
        self.assertEqual(resp.status_code, 200)
        settings = resp.json()["route"]["settings"]
        self.assertEqual(
            settings["source_configs"]["gmail"]["extra_params"],
            {"include_spam_trash": False},
        )
        self.assertTrue(settings["source_configs"]["googlecalendar"]["single_events"])
        self.assertEqual(settings["source_configs"]["googlecalendar"]["order_by"], "startTime")
        self.assertEqual(
            settings["source_configs"]["googlecalendar"]["extra_params"],
            {"showDeleted": False},
        )
        self.assertEqual(len(settings["custom_sources"]), 1)
        self.assertEqual(settings["custom_sources"][0]["name"], "linear-issues")
        self.assertEqual(
            settings["custom_sources"][0]["tool"],
            "connectors__linear__LIST_ISSUES",
        )

        # Reject write tool in custom_sources with HTTP 400
        bad_write = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "custom_sources": [
                    {
                        "name": "send-mail",
                        "tool": "connectors__gmail__SEND_EMAIL",
                        "params": {},
                    }
                ]
            },
        )
        self.assertEqual(bad_write.status_code, 400)

        # Reject duplicate custom_sources names with HTTP 400
        bad_dup = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "custom_sources": [
                    {"name": "gh", "tool": "connectors__github__LIST_ISSUES"},
                    {"name": "GH", "tool": "connectors__github__SEARCH_ISSUES"},
                ]
            },
        )
        self.assertEqual(bad_dup.status_code, 400)

        # Reject non-dict extra_params with HTTP 400
        bad_extra = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={"source_configs": {"gmail": {"extra_params": "not-a-dict"}}},
        )
        self.assertEqual(bad_extra.status_code, 400)

    def test_fastapi_triage_context_detail_round_trip_and_validation(self) -> None:
        ok_resp = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={"triage_context_detail": "high"},
        )
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp.json()["route"]["settings"]["triage_context_detail"], "high")

        overview = self.client.get("/api/plugins/hermes-waltz/overview")
        self.assertEqual(overview.status_code, 200)
        self.assertEqual(
            overview.json()["routes"][0]["route"]["settings"]["triage_context_detail"],
            "high",
        )

        bad_resp = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={"triage_context_detail": "invalid"},
        )
        self.assertEqual(bad_resp.status_code, 400)

    def test_fastapi_track_vanished_and_max_refetch_round_trip(self) -> None:
        resp = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "sources": ["googlecalendar", "gmail"],
                "source_configs": {
                    "googlecalendar": {
                        "calendar_id": "primary",
                        "lookahead_hours": 24,
                        "max_results": 20,
                        "single_events": True,
                        "order_by": "startTime",
                        "track_vanished": False,
                        "max_refetch_per_poll": 25,
                    },
                    "gmail": {
                        "query": "in:inbox is:unread",
                        "track_vanished": True,
                        "max_refetch_per_poll": 15,
                    },
                },
            },
        )
        self.assertEqual(resp.status_code, 200)
        sc = resp.json()["route"]["settings"]["source_configs"]
        self.assertFalse(sc["googlecalendar"]["track_vanished"])
        self.assertEqual(sc["googlecalendar"]["max_refetch_per_poll"], 25)
        self.assertTrue(sc["gmail"]["track_vanished"])
        self.assertEqual(sc["gmail"]["max_refetch_per_poll"], 15)

    def test_fastapi_get_run_detail_200_and_404(self) -> None:
        """[UI-AC-002] Run Trace Inspector endpoint returns full run details and 404 for unknown runs."""
        overview = self.client.get("/api/plugins/hermes-waltz/overview").json()
        run_summary = overview["routes"][0]["recent_runs"][0]
        run_id = run_summary["id"]
        self.assertTrue(run_summary["has_trace"])

        detail_resp = self.client.get(f"/api/plugins/hermes-waltz/routes/personal/runs/{run_id}")
        self.assertEqual(detail_resp.status_code, 200)
        detail = detail_resp.json()
        self.assertEqual(detail["id"], run_id)
        self.assertEqual(detail["route_id"], "personal")
        self.assertEqual(detail["trace"]["triage"]["reason"], "upcoming flight")
        self.assertEqual(detail["trace"]["items"][0]["title"], "Flight Check-in")
        self.assertTrue(detail["trace"]["delivery"]["delivered"])

        missing_run = self.client.get("/api/plugins/hermes-waltz/routes/personal/runs/999999")
        self.assertEqual(missing_run.status_code, 404)

        missing_route = self.client.get(f"/api/plugins/hermes-waltz/routes/unknown/runs/{run_id}")
        self.assertEqual(missing_route.status_code, 404)

    def test_fastapi_list_runs_pagination_and_errors(self) -> None:
        with WaltzStore(self.db_path) as store:
            for idx in range(4):
                store.record_run(
                    "personal",
                    trigger="poll",
                    started_at=f"2026-12-14T12:2{idx}:00+00:00",
                    finished_at=f"2026-12-14T12:2{idx}:01+00:00",
                    changed_events=idx,
                    due_timers=0,
                    decision="SILENT",
                    source_errors=[],
                )

        # Total is now 5 (1 seeded + 4 added); newest first -> IDs [5, 4, 3, 2, 1]
        page2 = self.client.get("/api/plugins/hermes-waltz/routes/personal/runs?limit=2&offset=2")
        self.assertEqual(page2.status_code, 200)
        body = page2.json()
        self.assertEqual(body["route_id"], "personal")
        self.assertEqual(body["total"], 5)
        self.assertEqual(body["limit"], 2)
        self.assertEqual(body["offset"], 2)
        self.assertTrue(body["has_more"])
        self.assertEqual([r["id"] for r in body["runs"]], [3, 2])

        last_page = self.client.get(
            "/api/plugins/hermes-waltz/routes/personal/runs?limit=2&offset=4"
        )
        self.assertEqual(last_page.status_code, 200)
        last_body = last_page.json()
        self.assertFalse(last_body["has_more"])
        self.assertEqual([r["id"] for r in last_body["runs"]], [1])

        # Invalid bounds -> 400
        for query in ("limit=0", "limit=101", "offset=-1", "limit=-1&offset=0"):
            bad = self.client.get(f"/api/plugins/hermes-waltz/routes/personal/runs?{query}")
            self.assertEqual(bad.status_code, 400, f"Expected 400 for query {query}")

        # Unknown route -> 404
        missing = self.client.get("/api/plugins/hermes-waltz/routes/unknown/runs?limit=2&offset=0")
        self.assertEqual(missing.status_code, 404)

    def test_fastapi_auto_actions_persist_and_validation(self) -> None:
        resp = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "auto_actions": [
                    {
                        "title": "Auto-RSVP standup",
                        "instruction": "Accept recurring standup invites if calendar is free.",
                    },
                    {
                        "id": "custom-1",
                        "title": "Draft urgent reply",
                        "enabled": False,
                        "sources": [" Gmail ", "gmail", "GoogleCalendar"],
                        "instruction": "Create a Gmail draft for VIP requests.",
                    },
                ]
            },
        )
        self.assertEqual(resp.status_code, 200)
        saved_actions = resp.json()["route"]["settings"]["auto_actions"]
        self.assertEqual(len(saved_actions), 2)
        self.assertTrue(saved_actions[0]["id"])
        self.assertEqual(saved_actions[0]["title"], "Auto-RSVP standup")
        self.assertTrue(saved_actions[0]["enabled"])
        self.assertEqual(saved_actions[0]["sources"], [])
        self.assertEqual(
            saved_actions[0]["instruction"],
            "Accept recurring standup invites if calendar is free.",
        )
        self.assertEqual(
            saved_actions[1],
            {
                "id": "custom-1",
                "title": "Draft urgent reply",
                "enabled": False,
                "sources": ["gmail", "googlecalendar"],
                "instruction": "Create a Gmail draft for VIP requests.",
            },
        )

        # Verify persisted via GET /overview
        overview = self.client.get("/api/plugins/hermes-waltz/overview").json()
        self.assertEqual(
            overview["routes"][0]["route"]["settings"]["auto_actions"],
            saved_actions,
        )

        # Invalid payloads -> 400
        too_many = [{"title": f"Rule {idx}", "instruction": "Do thing."} for idx in range(101)]
        bad_payloads = [
            {"auto_actions": "not-a-list"},
            {"auto_actions": ["not-a-dict"]},
            {"auto_actions": [{"title": "   ", "instruction": "Do something"}]},
            {"auto_actions": [{"title": "Missing instruction", "instruction": ""}]},
            {"auto_actions": [{"title": "x" * 121, "instruction": "Valid"}]},
            {"auto_actions": [{"title": "Valid", "instruction": "x" * 3001}]},
            {"auto_actions": [{"title": "Valid", "instruction": "Ok", "enabled": "yes"}]},
            {"auto_actions": [{"id": 123, "title": "Valid", "instruction": "Ok"}]},
            {"auto_actions": [{"title": "Valid", "instruction": "Ok", "sources": "gmail"}]},
            {"auto_actions": [{"title": "Valid", "instruction": "Ok", "sources": ["  "]}]},
            {"auto_actions": [{"title": "Valid", "instruction": "Ok", "sources": [123]}]},
            {
                "auto_actions": [
                    {"id": "dup-1", "title": "Rule A", "instruction": "Do A."},
                    {"id": "dup-1", "title": "Rule B", "instruction": "Do B."},
                ]
            },
            {"auto_actions": too_many},
        ]
        for payload in bad_payloads:
            bad = self.client.put(
                "/api/plugins/hermes-waltz/routes/personal",
                json=payload,
            )
            self.assertEqual(bad.status_code, 400, f"Expected 400 for {payload!r}")

    def test_fastapi_triage_rules_persist_and_validation(self) -> None:
        resp = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "triage_rules": [
                    {
                        "title": "VIP Gmail Rule",
                        "instruction": "Always notify for VIP sender emails.",
                    },
                    {
                        "id": "tr-custom-1",
                        "title": "Calendar Conflict Rule",
                        "enabled": False,
                        "sources": [" Gmail ", "gmail", "GoogleCalendar"],
                        "instruction": "Escalate overlapping calendar invites.",
                    },
                ]
            },
        )
        self.assertEqual(resp.status_code, 200)
        saved_rules = resp.json()["route"]["settings"]["triage_rules"]
        self.assertEqual(len(saved_rules), 2)
        self.assertTrue(saved_rules[0]["id"])
        self.assertEqual(saved_rules[0]["title"], "VIP Gmail Rule")
        self.assertTrue(saved_rules[0]["enabled"])
        self.assertEqual(saved_rules[0]["sources"], [])
        self.assertEqual(
            saved_rules[0]["instruction"],
            "Always notify for VIP sender emails.",
        )
        self.assertEqual(
            saved_rules[1],
            {
                "id": "tr-custom-1",
                "title": "Calendar Conflict Rule",
                "enabled": False,
                "sources": ["gmail", "googlecalendar"],
                "instruction": "Escalate overlapping calendar invites.",
            },
        )

        # Verify persisted via GET /overview
        overview = self.client.get("/api/plugins/hermes-waltz/overview").json()
        self.assertEqual(
            overview["routes"][0]["route"]["settings"]["triage_rules"],
            saved_rules,
        )

        # Invalid payloads -> 400
        too_many = [{"title": f"Rule {idx}", "instruction": "Check item."} for idx in range(101)]
        bad_payloads = [
            {"triage_rules": "not-a-list"},
            {"triage_rules": ["not-a-dict"]},
            {"triage_rules": [{"title": "   ", "instruction": "Valid instruction"}]},
            {"triage_rules": [{"title": "Missing instruction", "instruction": ""}]},
            {"triage_rules": [{"title": "x" * 121, "instruction": "Valid"}]},
            {"triage_rules": [{"title": "Valid", "instruction": "x" * 3001}]},
            {"triage_rules": [{"title": "Valid", "instruction": "Ok", "enabled": "yes"}]},
            {"triage_rules": [{"id": 123, "title": "Valid", "instruction": "Ok"}]},
            {"triage_rules": [{"title": "Valid", "instruction": "Ok", "sources": "gmail"}]},
            {"triage_rules": [{"title": "Valid", "instruction": "Ok", "sources": ["  "]}]},
            {"triage_rules": [{"title": "Valid", "instruction": "Ok", "sources": [123]}]},
            {
                "triage_rules": [
                    {"id": "dup-1", "title": "Rule A", "instruction": "Check A."},
                    {"id": " dup-1 ", "title": "Rule B", "instruction": "Check B."},
                ]
            },
            {"triage_rules": too_many},
        ]
        for payload in bad_payloads:
            bad = self.client.put(
                "/api/plugins/hermes-waltz/routes/personal",
                json=payload,
            )
            self.assertEqual(bad.status_code, 400, f"Expected 400 for {payload!r}")

    def test_fastapi_triage_model_and_provider_persist_clear_and_validation(self) -> None:
        resp = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "triage_model": "  openai/gpt-4o-mini  ",
                "triage_provider": "  openrouter  ",
            },
        )
        self.assertEqual(resp.status_code, 200)
        settings = resp.json()["route"]["settings"]
        self.assertEqual(settings["triage_model"], "openai/gpt-4o-mini")
        self.assertEqual(settings["triage_provider"], "openrouter")

        overview = self.client.get("/api/plugins/hermes-waltz/overview").json()
        persisted = overview["routes"][0]["route"]["settings"]
        self.assertEqual(persisted["triage_model"], "openai/gpt-4o-mini")
        self.assertEqual(persisted["triage_provider"], "openrouter")

        # Clear via empty string and null
        cleared = self.client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={"triage_model": "", "triage_provider": None},
        )
        self.assertEqual(cleared.status_code, 200)
        cleared_settings = cleared.json()["route"]["settings"]
        self.assertEqual(cleared_settings["triage_model"], "")
        self.assertEqual(cleared_settings["triage_provider"], "")

        bad_payloads = [
            {"triage_model": 123},
            {"triage_model": True},
            {"triage_model": ["gpt-4o"]},
            {"triage_model": "m" * 201},
            {"triage_model": "--yolo"},
            {"triage_model": "-m"},
            {"triage_model": "gpt-4o\n"},
            {"triage_model": "gpt-4o\r\n--yolo"},
            {"triage_model": "gpt-4o\x00"},
            {"triage_provider": 456},
            {"triage_provider": False},
            {"triage_provider": "p" * 101},
            {"triage_provider": "--provider"},
            {"triage_provider": "openrouter\nbad"},
            {"triage_provider": "openrouter\x00"},
        ]
        for payload in bad_payloads:
            bad = self.client.put(
                "/api/plugins/hermes-waltz/routes/personal",
                json=payload,
            )
            self.assertEqual(bad.status_code, 400, f"Expected 400 for {payload!r}")

    def test_fastapi_overview_exposes_summary_stats_24h_and_7d(self) -> None:
        resp = self.client.get("/api/plugins/hermes-waltz/overview")
        self.assertEqual(resp.status_code, 200)
        routes = resp.json()["routes"]
        self.assertEqual(len(routes), 1)
        summary_stats = routes[0].get("summary_stats")
        self.assertIsInstance(summary_stats, dict)
        for window in ("24h", "7d"):
            self.assertIn(window, summary_stats)
            bucket = summary_stats[window]
            for key in (
                "total_runs",
                "delivered",
                "silent",
                "errors",
                "source_error_runs",
                "pending_outbox",
            ):
                self.assertIn(key, bucket)
                self.assertIsInstance(bucket[key], int)

    def test_profile_request_read_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            profile_a = root / "profile-a"
            profile_b = profile_a / "profiles" / "work"

            db_a = profile_a / "plugin-data" / "hermes-waltz" / "waltz.db"
            db_b = profile_b / "plugin-data" / "hermes-waltz" / "waltz.db"

            def _seed_shared_route(
                db_path: Path,
                *,
                session_key: str,
                timezone: str,
                label: str,
                instructions: str,
            ) -> None:
                with WaltzStore(db_path) as store:
                    store.upsert_route(
                        RouteConfig(
                            route_id="shared",
                            session_key=session_key,
                            sources=("gmail",),
                            poll_interval_sec=600,
                            daily_brief_time="08:00",
                            timezone=timezone,
                            settings={
                                "brief_instructions": instructions,
                                "source_configs": {
                                    "gmail": {
                                        "query": f"label:{label}",
                                    }
                                },
                            },
                        ),
                        "2026-12-18T00:00:00+00:00",
                    )

            _seed_shared_route(
                db_a,
                session_key="telegram:dm:profile-a",
                timezone="Asia/Seoul",
                label="Profile-A",
                instructions="PROFILE_A_BRIEF",
            )
            _seed_shared_route(
                db_b,
                session_key="telegram:dm:profile-b",
                timezone="America/New_York",
                label="Profile-B",
                instructions="PROFILE_B_BRIEF",
            )

            home_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
                "test_dashboard_profile_home", default=None
            )
            active_barrier: dict[str, threading.Barrier | None] = {"barrier": None}

            hermes_constants = types.ModuleType("hermes_constants")

            def get_hermes_home() -> str:
                barrier = active_barrier["barrier"]
                if barrier is not None:
                    barrier.wait()
                return home_var.get() or str(profile_a)

            hermes_constants.get_hermes_home = get_hermes_home

            shared_service = WaltzDashboardService()
            shared_router = create_router(shared_service)
            app = FastAPI()
            app.include_router(shared_router, prefix="/api/plugins/hermes-waltz")

            def _wrap_profile_asgi(inner_app: Any, target_home: Path) -> Any:
                async def _asgi(scope: Any, receive: Any, send: Any) -> None:
                    token = home_var.set(str(target_home))
                    try:
                        await inner_app(scope, receive, send)
                    finally:
                        home_var.reset(token)

                return _asgi

            ambient_home = str(profile_a)
            with (
                mock.patch.dict(sys.modules, {"hermes_constants": hermes_constants}),
                mock.patch.dict(os.environ, {"HERMES_HOME": ambient_home}, clear=False),
            ):
                client_a = TestClient(_wrap_profile_asgi(app, profile_a))
                client_b = TestClient(_wrap_profile_asgi(app, profile_b))

                # 1. Overlapping GET /overview requests through the single shared service/router.
                active_barrier["barrier"] = threading.Barrier(2, timeout=5.0)
                try:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                        fut_a = pool.submit(client_a.get, "/api/plugins/hermes-waltz/overview")
                        fut_b = pool.submit(client_b.get, "/api/plugins/hermes-waltz/overview")
                        resp_a = fut_a.result(timeout=5.0)
                        resp_b = fut_b.result(timeout=5.0)
                finally:
                    active_barrier["barrier"] = None

                self.assertEqual(resp_a.status_code, 200)
                self.assertEqual(resp_b.status_code, 200)
                body_a = resp_a.json()
                body_b = resp_b.json()
                self.assertEqual(body_a["db_path"], str(db_a.resolve()))
                self.assertEqual(body_b["db_path"], str(db_b.resolve()))
                self.assertEqual(len(body_a["routes"]), 1)
                self.assertEqual(len(body_b["routes"]), 1)
                route_a = body_a["routes"][0]["route"]
                route_b = body_b["routes"][0]["route"]
                self.assertEqual(route_a["route_id"], "shared")
                self.assertEqual(route_b["route_id"], "shared")
                self.assertEqual(route_a["timezone"], "Asia/Seoul")
                self.assertEqual(route_b["timezone"], "America/New_York")
                self.assertEqual(route_a["settings"]["brief_instructions"], "PROFILE_A_BRIEF")
                self.assertEqual(route_b["settings"]["brief_instructions"], "PROFILE_B_BRIEF")
                self.assertEqual(
                    route_a["settings"]["source_configs"]["gmail"]["query"], "label:Profile-A"
                )
                self.assertEqual(
                    route_b["settings"]["source_configs"]["gmail"]["query"], "label:Profile-B"
                )
                self.assertEqual(os.environ.get("HERMES_HOME"), ambient_home)

                # 2. Overlapping POST /routes/shared/wake for B and GET /overview for A:
                #    only B's DB gets manual_wake_requested; A remains untouched.
                active_barrier["barrier"] = threading.Barrier(2, timeout=5.0)
                try:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                        fut_wake_b = pool.submit(
                            client_b.post, "/api/plugins/hermes-waltz/routes/shared/wake"
                        )
                        fut_overview_a = pool.submit(
                            client_a.get, "/api/plugins/hermes-waltz/overview"
                        )
                        wake_b = fut_wake_b.result(timeout=5.0)
                        overview_a = fut_overview_a.result(timeout=5.0)
                finally:
                    active_barrier["barrier"] = None

                self.assertEqual(wake_b.status_code, 200)
                self.assertEqual(wake_b.json(), {"ok": True, "queued": True})
                self.assertEqual(overview_a.status_code, 200)
                self.assertEqual(overview_a.json()["db_path"], str(db_a.resolve()))
                self.assertFalse(overview_a.json()["routes"][0]["route"]["pending_manual_wake"])

                with WaltzStore(db_a) as store_a, WaltzStore(db_b) as store_b:
                    meta_a = store_a.get_route_meta("shared")
                    meta_b = store_b.get_route_meta("shared")
                    assert meta_a is not None
                    assert meta_b is not None
                    self.assertFalse(meta_a["pending_manual_wake"])
                    self.assertTrue(meta_b["pending_manual_wake"])

                # 3. Missing B storage returns empty overview and 404 on wake, never exposing A
                #    (even when client headers attempt to spoof profile A).
                db_b.unlink()
                spoofed_headers = {
                    "X-Hermes-Profile": "default",
                    "X-Hermes-Home": str(profile_a),
                }
                missing_overview = client_b.get(
                    "/api/plugins/hermes-waltz/overview", headers=spoofed_headers
                )
                self.assertEqual(missing_overview.status_code, 200)
                self.assertIsNone(missing_overview.json()["db_path"])
                self.assertEqual(missing_overview.json()["routes"], [])

                missing_wake = client_b.post(
                    "/api/plugins/hermes-waltz/routes/shared/wake", headers=spoofed_headers
                )
                self.assertEqual(missing_wake.status_code, 404)

                # 4. Stale pointer files and legacy hashed directories in B are ignored.
                b_plugin_data = profile_b / "plugin-data"
                (b_plugin_data / "hermes-waltz-db-path.txt").write_text(
                    str(db_a.resolve()) + "\n", encoding="utf-8"
                )
                evil_hashed = b_plugin_data / "agent-plugin-hermes-waltz-evil"
                evil_hashed.symlink_to(db_a.parent, target_is_directory=True)
                legacy_overview = client_b.get("/api/plugins/hermes-waltz/overview")
                self.assertEqual(legacy_overview.status_code, 200)
                self.assertIsNone(legacy_overview.json()["db_path"])
                self.assertEqual(legacy_overview.json()["routes"], [])
                self.assertEqual(
                    client_b.post("/api/plugins/hermes-waltz/routes/shared/wake").status_code,
                    404,
                )

                # 5. Symlinked waltz.db inside B/plugin-data/hermes-waltz escaping to A is rejected.
                evil_direct_dir = b_plugin_data / "hermes-waltz"
                evil_direct_dir.mkdir(parents=True, exist_ok=True)
                (evil_direct_dir / "waltz.db").symlink_to(db_a)

                sym_overview = client_b.get("/api/plugins/hermes-waltz/overview")
                self.assertEqual(sym_overview.status_code, 200)
                self.assertIsNone(sym_overview.json()["db_path"])
                self.assertEqual(sym_overview.json()["routes"], [])
                self.assertEqual(
                    client_b.post("/api/plugins/hermes-waltz/routes/shared/wake").status_code,
                    404,
                )

                # Verify A remains healthy and untouched throughout all negative B scenarios.
                still_a = client_a.get("/api/plugins/hermes-waltz/overview")
                self.assertEqual(still_a.status_code, 200)
                self.assertEqual(still_a.json()["db_path"], str(db_a.resolve()))
                self.assertFalse(still_a.json()["routes"][0]["route"]["pending_manual_wake"])
                with WaltzStore(db_a) as store_a:
                    meta_a = store_a.get_route_meta("shared")
                    assert meta_a is not None
                    self.assertFalse(meta_a["pending_manual_wake"])


class TestDashboardHealthEndpoints(unittest.TestCase):
    def test_overview_includes_health_and_route_health_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "waltz.db"
            _seed_sample_db(db_path)
            fixed_now = datetime(2026, 12, 14, 12, 5, 0, tzinfo=UTC)
            service = WaltzDashboardService(db_path=db_path, now_fn=lambda: fixed_now)

            overview = service.overview()
            self.assertEqual(len(overview["routes"]), 1)
            route_health = overview["routes"][0]["health"]
            self.assertEqual(route_health["route_id"], "personal")
            self.assertEqual(route_health["status"], "healthy")
            self.assertEqual(len(route_health["checks"]), 6)

            direct = service.get_route_health("personal")
            self.assertEqual(direct["route_id"], "personal")
            self.assertEqual(direct["status"], "healthy")

            with self.assertRaises(LookupError):
                service.get_route_health("unknown")

            if HAS_FASTAPI and FastAPI is not None and TestClient is not None:
                app = FastAPI()
                router = create_router(service)
                assert router is not None
                app.include_router(router, prefix="/api/plugins/hermes-waltz")
                client = TestClient(app)

                resp = client.get("/api/plugins/hermes-waltz/routes/personal/health")
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertEqual(body["route_id"], "personal")
                self.assertEqual(body["status"], "healthy")
                self.assertEqual(len(body["checks"]), 6)

                missing = client.get("/api/plugins/hermes-waltz/routes/missing/health")
                self.assertEqual(missing.status_code, 404)


class TestDashboardExplainItemEndpoint(unittest.TestCase):
    def test_explain_item_service_and_query_param_endpoint_with_special_ids(self) -> None:
        from waltz.kernel.models import InboxItem, compute_snapshot_hash

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "waltz.db"
            _seed_sample_db(db_path)
            special_id = "org/repo#42?tab=1"
            with WaltzStore(db_path) as store:
                store.upsert_and_diff_events(
                    "personal",
                    [
                        InboxItem(
                            source="github",
                            item_id=special_id,
                            kind="issue",
                            snapshot_hash=compute_snapshot_hash({"id": special_id}),
                            metadata={"title": "Special ID issue"},
                        )
                    ],
                    "2026-12-14T12:01:00+00:00",
                )

            service = WaltzDashboardService(db_path=db_path)
            direct = service.explain_item("personal", source="github", item_id=special_id)
            self.assertTrue(direct["found"])
            self.assertEqual(direct["item"]["item_id"], special_id)

            with self.assertRaises(ValueError):
                service.explain_item("personal", source="", item_id=special_id)
            with self.assertRaises(ValueError):
                service.explain_item("personal", source="github", item_id="")
            with self.assertRaises(LookupError):
                service.explain_item("missing", source="github", item_id=special_id)

            if HAS_FASTAPI and FastAPI is not None and TestClient is not None:
                app = FastAPI()
                router = create_router(service)
                assert router is not None
                app.include_router(router, prefix="/api/plugins/hermes-waltz")
                client = TestClient(app)

                resp = client.get(
                    "/api/plugins/hermes-waltz/routes/personal/items/explain",
                    params={"source": "github", "item_id": special_id},
                )
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertTrue(body["found"])
                self.assertEqual(body["item"]["item_id"], special_id)

                bad_resp = client.get(
                    "/api/plugins/hermes-waltz/routes/personal/items/explain",
                    params={"source": "github"},
                )
                self.assertEqual(bad_resp.status_code, 400)

                missing_route = client.get(
                    "/api/plugins/hermes-waltz/routes/unknown/items/explain",
                    params={"source": "github", "item_id": special_id},
                )
                self.assertEqual(missing_route.status_code, 404)


class TestDashboardRouteConfigBackupEndpoints(unittest.TestCase):
    def test_export_preview_import_and_runtime_preservation(self) -> None:
        from waltz.kernel.models import InboxItem, compute_snapshot_hash
        from waltz.sources.validation import MAX_CONFIG_BACKUP_BYTES

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "waltz.db"
            _seed_sample_db(db_path)
            with WaltzStore(db_path) as store:
                store.upsert_and_diff_events(
                    "personal",
                    [
                        InboxItem(
                            source="googlecalendar",
                            item_id="evt-keep",
                            kind="calendar_event",
                            snapshot_hash=compute_snapshot_hash({"id": "evt-keep"}),
                            metadata={"title": "Keep event"},
                        )
                    ],
                    "2026-12-14T12:01:00+00:00",
                )
                store.enqueue_outbox(
                    "personal",
                    digest_hash="digest-keep",
                    summary="Pending summary",
                    payload_data={"summary": "Pending summary"},
                    expires_at="2026-12-14T18:02:00+00:00",
                    items=[],
                    timer_ids=[],
                    now_iso="2026-12-14T12:02:00+00:00",
                )
                store.set_health_alert_state(
                    "personal",
                    fingerprint="fp-keep",
                    alerted_at="2026-12-14T12:03:00+00:00",
                )

            fixed_now = datetime(2026, 12, 14, 13, 0, 0, tzinfo=UTC)
            service = WaltzDashboardService(db_path=db_path, now_fn=lambda: fixed_now)

            exported = service.export_route_config("personal")
            self.assertEqual(exported["schema_version"], 1)
            self.assertEqual(exported["source_route_id"], "personal")
            self.assertNotIn("session_key", exported)

            modified = dict(exported)
            modified["config"] = dict(exported["config"])
            modified["config"]["poll_interval_sec"] = 900
            modified["config"]["sources"] = ["googlecalendar", "gmail"]
            modified["config"]["settings"] = dict(exported["config"]["settings"])
            modified["config"]["settings"]["triage_model"] = "gpt-5.4"

            # Preview must NOT mutate SQLite
            preview = service.preview_route_import("personal", {"bundle": modified})
            self.assertTrue(preview["ok"])
            self.assertTrue(preview["has_changes"])
            self.assertEqual(preview["diff"]["sources"], {"added": ["gmail"], "removed": []})
            with WaltzStore(db_path) as store:
                before_route = store.get_route("personal")
                assert before_route is not None
                self.assertEqual(before_route.poll_interval_sec, 600)

            # Import persists updated config while preserving bindings and runtime state
            applied = service.import_route_config("personal", {"bundle": modified})
            self.assertTrue(applied["ok"])
            self.assertTrue(applied["has_changes"])
            self.assertEqual(applied["route"]["poll_interval_sec"], 900)
            self.assertEqual(applied["route"]["sources"], ["googlecalendar", "gmail"])
            self.assertEqual(applied["route"]["settings"]["triage_model"], "gpt-5.4")
            self.assertEqual(applied["route"]["session_key"], "telegram:dm:12345")
            self.assertEqual(applied["route"]["seeded_at"], "2026-12-14T00:01:00+00:00")
            self.assertEqual(applied["route"]["last_daily_brief_date"], "2026-12-14")

            with WaltzStore(db_path) as store:
                status = store.route_status("personal")
                self.assertEqual(status["tracked_events_count"], 1)
                self.assertIsNotNone(
                    store.get_inbox_event_state("personal", "googlecalendar", "evt-keep")
                )
                self.assertEqual(len(store.list_timers("personal")), 1)
                runs, total_runs = store.list_runs("personal")
                self.assertEqual(total_runs, 1)
                self.assertEqual(len(runs), 1)
                self.assertEqual(status["pending_outbox_count"], 1)
                fp, alerted_at = store.get_health_alert_state("personal")
                self.assertEqual(fp, "fp-keep")
                self.assertEqual(alerted_at, "2026-12-14T12:03:00+00:00")

            with self.assertRaises(LookupError):
                service.export_route_config("missing")
            with self.assertRaises(ValueError):
                service.preview_route_import("personal", {"bundle": {"schema_version": 2}})

            if HAS_FASTAPI and FastAPI is not None and TestClient is not None:
                app = FastAPI()
                router = create_router(service)
                assert router is not None
                app.include_router(router, prefix="/api/plugins/hermes-waltz")
                client = TestClient(app)

                exp_resp = client.get("/api/plugins/hermes-waltz/routes/personal/export")
                self.assertEqual(exp_resp.status_code, 200)
                self.assertEqual(exp_resp.json()["schema_version"], 1)

                missing_exp = client.get("/api/plugins/hermes-waltz/routes/unknown/export")
                self.assertEqual(missing_exp.status_code, 404)

                # Oversized raw body -> 413 before JSON parsing
                oversized_raw = b" " * (MAX_CONFIG_BACKUP_BYTES + 1)
                too_big_preview = client.post(
                    "/api/plugins/hermes-waltz/routes/personal/import/preview",
                    content=oversized_raw,
                    headers={"content-type": "application/json"},
                )
                self.assertEqual(too_big_preview.status_code, 413)

                too_big_import = client.post(
                    "/api/plugins/hermes-waltz/routes/personal/import",
                    content=oversized_raw,
                    headers={"content-type": "application/json"},
                )
                self.assertEqual(too_big_import.status_code, 413)

                # Invalid JSON -> 400
                bad_json = client.post(
                    "/api/plugins/hermes-waltz/routes/personal/import/preview",
                    content=b"{not-json",
                    headers={"content-type": "application/json"},
                )
                self.assertEqual(bad_json.status_code, 400)

                # Unknown route -> 404
                unknown_imp = client.post(
                    "/api/plugins/hermes-waltz/routes/unknown/import",
                    json={"bundle": exp_resp.json()},
                )
                self.assertEqual(unknown_imp.status_code, 404)

                # Valid preview & import via HTTP
                http_bundle = exp_resp.json()
                http_bundle["config"]["timezone"] = "America/New_York"
                prev_resp = client.post(
                    "/api/plugins/hermes-waltz/routes/personal/import/preview",
                    json={"bundle": http_bundle},
                )
                self.assertEqual(prev_resp.status_code, 200)
                self.assertTrue(prev_resp.json()["has_changes"])

                imp_resp = client.post(
                    "/api/plugins/hermes-waltz/routes/personal/import",
                    json={"bundle": http_bundle},
                )
                self.assertEqual(imp_resp.status_code, 200)
                self.assertEqual(imp_resp.json()["route"]["timezone"], "America/New_York")


if __name__ == "__main__":
    unittest.main()
