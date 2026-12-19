"""Offline unit tests for waltz.sources."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from typing import Any

from tests.waltz.sources._fakes import FakeClock, StubDevice
from waltz.sources import (
    PHONE_CALENDAR_TOOL,
    PHONE_REMINDERS_TOOL,
    READONLY_PHONE_TOOLS,
    PhoneCalendarSource,
    PhoneRemindersSource,
    SourceRegistry,
    validate_plugin_tool_policy,
)
from waltz.sources.validation import validate_source_configs, validate_sources


class TestPhoneSources(unittest.TestCase):
    def test_phone_policy_blocks_writes_and_allows_builtin_phone_tools(self) -> None:
        self.assertIsNone(
            validate_plugin_tool_policy(
                PHONE_REMINDERS_TOOL, builtin_allowlist=READONLY_PHONE_TOOLS
            )
        )
        self.assertIsNone(
            validate_plugin_tool_policy(PHONE_CALENDAR_TOOL, builtin_allowlist=READONLY_PHONE_TOOLS)
        )
        for blocked in (
            "mobile_reminder_create",
            "mobile_reminder_update",
            "mobile_reminder_complete",
            "mobile_calendar_create",
            "mobile_alarm_set",
        ):
            denied = validate_plugin_tool_policy(blocked, builtin_allowlist=READONLY_PHONE_TOOLS)
            self.assertIsNotNone(denied)
            assert denied is not None
            self.assertIn(denied["error"]["code"], {"POLICY_DENIED", "WRITE_TOOL_BLOCKED"})

    def test_reminders_poll_maps_timed_allday_and_undated(self) -> None:
        device = StubDevice(
            {
                "status": "succeeded",
                "reminders": [
                    {
                        "id": "r1",
                        "title": "Pay rent",
                        "due": "2026-12-16T09:00:00Z",
                        "notes": "n" * 250,
                        "list": "Home",
                        "list_id": "l1",
                        "priority": 1,
                    },
                    {
                        "id": "r2",
                        "title": "Birthday",
                        "due_date": "2026-12-20",
                        "all_day": True,
                        "list": "Family",
                    },
                    {"id": "r3", "title": "Undated", "list": "Inbox"},
                    {"id": "r3", "title": "Duplicate"},
                    {"title": "No id"},
                    "not-a-dict",
                ],
            }
        )
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        source = PhoneRemindersSource(device, clock=clock, max_results=10, wait_seconds=5)
        items, err = source.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["r1", "r2", "r3"])
        self.assertEqual(device.calls[0][0], PHONE_REMINDERS_TOOL)
        self.assertEqual(
            device.calls[0][1],
            {
                "status": "incomplete",
                "include_undated": True,
                "limit": 10,
                "offset": 0,
                "wait_seconds": 5,
                "notify_when_ready": False,
            },
        )
        first = items[0]
        self.assertEqual(first.kind, "reminder")
        self.assertEqual(first.metadata["timestamp"], "2026-12-16T09:00:00Z")
        self.assertEqual(len(first.metadata["snippet"]), 200)
        self.assertEqual(first.metadata["priority"], "1")
        self.assertEqual(items[1].metadata["timestamp"], "2026-12-20")
        self.assertTrue(items[1].metadata["all_day"])
        self.assertEqual(items[1].metadata["snippet"], "Family")
        self.assertEqual(items[2].metadata["timestamp"], "")

    def test_reminders_max_results_cap_and_nested_result(self) -> None:
        device = StubDevice(
            {
                "status": "succeeded",
                "result": {
                    "status": "succeeded",
                    "reminders": [{"id": f"r{i}", "title": f"T{i}"} for i in range(5)],
                },
            }
        )
        source = PhoneRemindersSource(device, max_results=2)
        items, err = source.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["r0", "r1"])
        self.assertEqual(device.calls[0][1]["limit"], 2)

    def test_reminders_pending_failed_exception_and_invalid_responses(self) -> None:
        for status in ("pending", "running", "expired"):
            items, err = PhoneRemindersSource(StubDevice({"status": status})).poll()
            self.assertEqual(items, [])
            self.assertTrue(err and err.startswith("DEVICE_PENDING:"))

        items, err = PhoneRemindersSource(
            StubDevice({"status": "failed", "error": "device locked"})
        ).poll()
        self.assertEqual(items, [])
        self.assertEqual(err, "DEVICE_FAILED: device locked")

        items, err = PhoneRemindersSource(StubDevice(error=RuntimeError("boom"))).poll()
        self.assertEqual(items, [])
        self.assertIn("RuntimeError: boom", err or "")

        items, err = PhoneRemindersSource(
            StubDevice({"status": "succeeded", "reminders": "nope"})
        ).poll()
        self.assertEqual(items, [])
        self.assertEqual(err, "INVALID_RESPONSE: reminders is not a list")

        class BadDevice:
            def call_readonly(self, *_args: Any) -> Any:
                return "not-a-dict"

        items, err = PhoneRemindersSource(BadDevice()).poll()
        self.assertEqual(items, [])
        self.assertIn("INVALID_RESPONSE", err or "")

    def test_calendar_poll_maps_events_and_builds_iso_range(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        device = StubDevice(
            {
                "status": "succeeded",
                "events": [
                    {
                        "id": "e1",
                        "title": "Standup",
                        "start": {"dateTime": "2026-12-16T09:00:00Z"},
                        "end": "2026-12-16T09:15:00Z",
                        "location": "Room 4",
                        "calendar": "Work",
                    },
                    {
                        "id": "e2",
                        "summary": "Deep work",
                        "start": "2026-12-16T10:00:00Z",
                        "end": "2026-12-16T11:00:00Z",
                        "notes": "Focus",
                    },
                    {
                        "id": "e3",
                        "summary": "Holiday",
                        "start": "2026-12-17",
                        "calendar_title": "Home",
                    },
                    {"id": "e1", "summary": "Dup"},
                    {"id": "", "summary": "No id"},
                ],
            }
        )
        source = PhoneCalendarSource(device, clock=clock, lookahead_hours=24, max_results=2)
        items, err = source.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["e1", "e2"])
        tool, args, _call_id = device.calls[0]
        self.assertEqual(tool, PHONE_CALENDAR_TOOL)
        self.assertEqual(args["start"], "2026-12-16T08:00:00+00:00")
        self.assertEqual(args["end"], "2026-12-17T08:00:00+00:00")
        self.assertEqual(args["wait_seconds"], 10)
        self.assertFalse(args["notify_when_ready"])
        first = items[0]
        self.assertEqual(first.kind, "calendar_event")
        self.assertEqual(first.metadata["title"], "Standup")
        self.assertEqual(first.metadata["timestamp"], "2026-12-16T09:00:00Z")
        self.assertEqual(first.metadata["snippet"], "Room 4")
        self.assertEqual(items[1].metadata["snippet"], "Focus")

        capped_device = StubDevice({"status": "succeeded", "events": []})
        capped = PhoneCalendarSource(capped_device, clock=clock, lookahead_hours=9999)
        capped.poll()
        args = capped_device.calls[0][1]
        self.assertEqual(args["end"], "2027-01-16T08:00:00+00:00")

    def test_calendar_lookahead_property_and_truncation_flag(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        capped = PhoneCalendarSource(
            StubDevice({"status": "succeeded", "events": []}),
            clock=clock,
            lookahead_hours=9999,
        )
        self.assertEqual(capped.lookahead_hours, 744)

        device = StubDevice(
            {
                "status": "succeeded",
                "events": [{"id": f"e{i}", "summary": f"E{i}"} for i in range(4)],
            }
        )
        truncated = PhoneCalendarSource(device, clock=clock, max_results=3)
        items, err = truncated.poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 3)
        self.assertTrue(truncated.last_poll_truncated)

        exact = PhoneCalendarSource(
            StubDevice({"status": "succeeded", "events": [{"id": "e1"}]}),
            clock=clock,
            max_results=1,
        )
        exact_items, err = exact.poll()
        self.assertIsNone(err)
        self.assertEqual(len(exact_items), 1)
        self.assertFalse(exact.last_poll_truncated)

    def test_phone_sources_accept_nested_result_data_envelope(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        reminders = PhoneRemindersSource(
            StubDevice(
                {
                    "status": "succeeded",
                    "result": {
                        "status": "succeeded",
                        "data": {"reminders": [{"id": "r1", "title": "Pay rent"}]},
                    },
                }
            ),
            clock=clock,
        )
        items, err = reminders.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["r1"])

        calendar = PhoneCalendarSource(
            StubDevice(
                {
                    "status": "succeeded",
                    "result": {
                        "status": "succeeded",
                        "data": {"events": [{"id": "e1", "summary": "Standup"}]},
                    },
                }
            ),
            clock=clock,
        )
        items, err = calendar.poll()
        self.assertIsNone(err)
        self.assertEqual([i.item_id for i in items], ["e1"])

    def test_calendar_pending_and_max_results_cap(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        items, err = PhoneCalendarSource(StubDevice({"status": "pending"}), clock=clock).poll()
        self.assertEqual(items, [])
        self.assertTrue(err and err.startswith("DEVICE_PENDING:"))

        device = StubDevice(
            {
                "status": "succeeded",
                "events": [{"id": f"e{i}", "summary": f"E{i}"} for i in range(4)],
            }
        )
        items, err = PhoneCalendarSource(device, clock=clock, max_results=3).poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 3)

    def test_registry_builds_phone_sources_and_requires_plugin_port(self) -> None:
        registry = SourceRegistry()
        device = StubDevice()
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        reminders, calendar = registry.build_many(
            [
                {"type": "phone_reminders", "max_results": 5, "status": "all"},
                {"type": "phone_calendar", "lookahead_hours": 48, "name": "cal"},
            ],
            clock=clock,
            plugin_port=device,
        )
        self.assertIsInstance(reminders, PhoneRemindersSource)
        self.assertIsInstance(calendar, PhoneCalendarSource)
        self.assertEqual(calendar.name, "cal")
        reminders.poll()
        self.assertEqual(device.calls[0][1]["limit"], 5)
        self.assertEqual(device.calls[0][1]["status"], "all")
        calendar.poll()
        self.assertEqual(device.calls[1][1]["end"], "2026-12-18T08:00:00+00:00")

        with self.assertRaises(ValueError) as ctx:
            registry.build("phone_reminders")
        self.assertIn("PluginToolPort", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx2:
            registry.build("phone_calendar")
        self.assertIn("PluginToolPort", str(ctx2.exception))

    def test_validation_accepts_and_rejects_phone_configs(self) -> None:
        available = SourceRegistry().available_types()
        self.assertEqual(
            validate_sources(["phone_reminders", "phone_calendar"], available),
            ("phone_reminders", "phone_calendar"),
        )
        valid = validate_source_configs(
            {
                "phone_reminders": {
                    "max_results": 50,
                    "include_undated": False,
                    "wait_seconds": 0,
                    "status": "all",
                },
                "phone_calendar": {
                    "lookahead_hours": 744,
                    "max_results": 1,
                    "wait_seconds": 20,
                },
            },
            available,
        )
        self.assertEqual(valid["phone_reminders"]["status"], "all")
        self.assertEqual(valid["phone_calendar"]["lookahead_hours"], 744)

        bad_cases = [
            ({"phone_reminders": {"max_results": 0}}, "phone_reminders.max_results"),
            ({"phone_reminders": {"max_results": 101}}, "phone_reminders.max_results"),
            ({"phone_reminders": {"wait_seconds": 21}}, "phone_reminders.wait_seconds"),
            ({"phone_reminders": {"status": "bogus"}}, "phone_reminders.status"),
            ({"phone_reminders": {"include_undated": "yes"}}, "include_undated"),
            ({"phone_calendar": {"lookahead_hours": 745}}, "phone_calendar.lookahead_hours"),
            ({"phone_calendar": {"lookahead_hours": 0}}, "phone_calendar.lookahead_hours"),
            ({"phone_calendar": {"max_results": "5"}}, "phone_calendar.max_results"),
            ({"phone_calendar": {"wait_seconds": -1}}, "phone_calendar.wait_seconds"),
        ]
        for configs, needle in bad_cases:
            with self.assertRaises(ValueError) as ctx:
                validate_source_configs(configs, available)
            self.assertIn(needle, str(ctx.exception))

    def test_calendar_summary_title_and_calendar_snippet_fallback(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        device = StubDevice(
            {
                "status": "succeeded",
                "events": [
                    {
                        "id": "e1",
                        "summary": "Deep work",
                        "start": "2026-12-16T10:00:00Z",
                        "calendar": "Work",
                    }
                ],
            }
        )
        items, err = PhoneCalendarSource(device, clock=clock).poll()
        self.assertIsNone(err)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].metadata["title"], "Deep work")
        self.assertEqual(items[0].metadata["summary"], "Deep work")
        self.assertEqual(items[0].metadata["snippet"], "Work")
        self.assertEqual(items[0].metadata["timestamp"], "2026-12-16T10:00:00Z")

    def test_calendar_failed_and_exception_return_error(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 8, 0, tzinfo=UTC))
        items, err = PhoneCalendarSource(
            StubDevice({"status": "failed", "error": "device locked"}), clock=clock
        ).poll()
        self.assertEqual(items, [])
        self.assertEqual(err, "DEVICE_FAILED: device locked")

        items, err = PhoneCalendarSource(StubDevice(error=RuntimeError("boom")), clock=clock).poll()
        self.assertEqual(items, [])
        self.assertIn("RuntimeError: boom", err or "")


if __name__ == "__main__":
    unittest.main()
