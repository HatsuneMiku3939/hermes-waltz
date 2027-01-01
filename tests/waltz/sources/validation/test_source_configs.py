"""Offline unit tests for waltz.sources."""

from __future__ import annotations

import re
import unittest
from datetime import UTC, datetime
from pathlib import Path

from tests.waltz.sources._fakes import FakeClock, StubConnector
from waltz.kernel.models import (
    DEFAULT_MAX_REFETCH_PER_POLL,
)
from waltz.sources import (
    READONLY_CONNECTOR_ALLOWLIST,
    GmailSource,
    GoogleCalendarSource,
    SourceRegistry,
    enforce_readonly_allowlist,
)
from waltz.sources.connector_port import is_not_found_connector_error
from waltz.sources.gmail import GMAIL_FETCH_MESSAGE_TOOL
from waltz.sources.googlecalendar import GOOGLECALENDAR_EVENTS_GET_TOOL
from waltz.sources.validation import (
    HOSTED_CONNECTOR_SOURCES,
    deep_merge_source_configs,
    validate_source_configs,
)


class TestVanishedRefetchSourcesAndValidation(unittest.TestCase):
    def test_allowlist_and_not_found_detection(self) -> None:
        self.assertIn("connectors__googlecalendar__EVENTS_GET", READONLY_CONNECTOR_ALLOWLIST)
        self.assertIn(
            "connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID",
            READONLY_CONNECTOR_ALLOWLIST,
        )
        self.assertIsNone(enforce_readonly_allowlist(GOOGLECALENDAR_EVENTS_GET_TOOL))
        self.assertIsNone(enforce_readonly_allowlist(GMAIL_FETCH_MESSAGE_TOOL))

        self.assertTrue(
            is_not_found_connector_error({"error": {"code": "NOT_FOUND", "message": "missing"}})
        )
        self.assertTrue(
            is_not_found_connector_error(
                {"response": {"successful": False, "error": "HTTP 410 Gone"}}
            )
        )
        self.assertTrue(is_not_found_connector_error({"status_code": 404}))
        self.assertTrue(
            is_not_found_connector_error(RuntimeError("Requested entity was not found"))
        )
        self.assertFalse(
            is_not_found_connector_error(
                {"error": {"code": "RATE_LIMITED", "message": "HTTP 429 Too Many Requests"}}
            )
        )
        self.assertFalse(
            is_not_found_connector_error(
                {"response": {"successful": True, "data": {"snippet": "gone fishing 404"}}}
            )
        )

    def test_gmail_refetch_items_metadata_deleted_and_transient_errors(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "messageId": "m-read",
                            "threadId": "th-1",
                            "labelIds": ["INBOX"],
                            "messageTimestamp": "2026-12-16T09:00:00Z",
                            "subject": "Quarterly Update",
                            "sender": "boss@example.com",
                            "snippet": "Read email snippet",
                        },
                    }
                },
                {
                    "error": {
                        "code": "NOT_FOUND",
                        "message": "404 Requested entity was not found",
                    }
                },
                {
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "429 Too Many Requests",
                    }
                },
                {"response": {"successful": True, "data": {}}},
            ]
        )
        source = GmailSource(connector=conn, clock=clock, user_id="me")
        self.assertFalse(source.track_vanished)
        self.assertEqual(source.max_refetch_per_poll, DEFAULT_MAX_REFETCH_PER_POLL)

        result = source.refetch_items(["m-read", "m-del", "m-429", "m-bad"])
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].item_id, "m-read")
        self.assertFalse(result.items[0].metadata["unread"])
        self.assertEqual(result.items[0].metadata["labels"], ["INBOX"])
        self.assertEqual(result.deleted_ids, ["m-del"])
        self.assertEqual(result.failed_ids, ["m-429", "m-bad"])
        self.assertIsNotNone(result.error)

        self.assertEqual(len(conn.calls), 4)
        self.assertEqual(conn.calls[0][0], GMAIL_FETCH_MESSAGE_TOOL)
        self.assertEqual(
            conn.calls[0][1],
            {"user_id": "me", "message_id": "m-read", "format": "metadata"},
        )

    def test_googlecalendar_refetch_items_cancelled_rescheduled_gone_and_transient(self) -> None:
        clock = FakeClock(datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC))
        conn = StubConnector(
            responses=[
                {
                    "response": {
                        "successful": True,
                        "data": {
                            "id": "evt-cancelled",
                            "status": "cancelled",
                            "summary": "Standup",
                            "updated": "2026-12-16T09:55:00Z",
                            "start": {"dateTime": "2026-12-16T14:00:00Z"},
                            "end": {"dateTime": "2026-12-16T14:30:00Z"},
                        },
                    }
                },
                {
                    "data": {
                        "id": "evt-moved",
                        "status": "confirmed",
                        "summary": "Design Review",
                        "updated": "2026-12-16T09:56:00Z",
                        "start": {"dateTime": "2026-12-20T15:00:00Z"},
                        "end": {"dateTime": "2026-12-20T16:00:00Z"},
                    }
                },
                {"response": {"successful": False, "error": "410 Gone"}},
                RuntimeError("503 Service Unavailable"),
            ]
        )
        source = GoogleCalendarSource(connector=conn, clock=clock, calendar_id="work")
        self.assertTrue(source.track_vanished)
        self.assertEqual(source.max_refetch_per_poll, DEFAULT_MAX_REFETCH_PER_POLL)

        result = source.refetch_items(["evt-cancelled", "evt-moved", "evt-gone", "evt-503"])
        self.assertEqual([item.item_id for item in result.items], ["evt-cancelled", "evt-moved"])
        self.assertEqual(result.items[0].metadata["status"], "cancelled")
        self.assertEqual(result.items[1].metadata["start"], "2026-12-20T15:00:00Z")
        self.assertEqual(result.deleted_ids, ["evt-gone"])
        self.assertEqual(result.failed_ids, ["evt-503"])
        self.assertIn("503", result.error or "")

        self.assertEqual(conn.calls[0][0], GOOGLECALENDAR_EVENTS_GET_TOOL)
        self.assertEqual(
            conn.calls[0][1],
            {"calendar_id": "work", "event_id": "evt-cancelled"},
        )

    def test_registry_and_validation_for_track_vanished_and_max_refetch(self) -> None:
        conn = StubConnector()
        registry = SourceRegistry()

        gmail_default = registry.build({"type": "gmail"}, connector=conn)
        self.assertIsInstance(gmail_default, GmailSource)
        assert isinstance(gmail_default, GmailSource)
        self.assertFalse(gmail_default.track_vanished)
        self.assertEqual(gmail_default.max_refetch_per_poll, 10)

        gmail_custom = registry.build(
            {"type": "gmail", "track_vanished": True, "max_refetch_per_poll": 25},
            connector=conn,
        )
        assert isinstance(gmail_custom, GmailSource)
        self.assertTrue(gmail_custom.track_vanished)
        self.assertEqual(gmail_custom.max_refetch_per_poll, 25)

        cal_default = registry.build({"type": "googlecalendar"}, connector=conn)
        assert isinstance(cal_default, GoogleCalendarSource)
        self.assertTrue(cal_default.track_vanished)
        self.assertEqual(cal_default.max_refetch_per_poll, 10)

        cal_off = registry.build(
            {"type": "googlecalendar", "track_vanished": False, "max_refetch_per_poll": 5},
            connector=conn,
        )
        assert isinstance(cal_off, GoogleCalendarSource)
        self.assertFalse(cal_off.track_vanished)
        self.assertEqual(cal_off.max_refetch_per_poll, 5)

        available = registry.available_types()
        valid = validate_source_configs(
            {
                "gmail": {"track_vanished": True, "max_refetch_per_poll": 15},
                "googlecalendar": {"track_vanished": False, "max_refetch_per_poll": 50},
            },
            available,
        )
        self.assertTrue(valid["gmail"]["track_vanished"])
        self.assertEqual(valid["gmail"]["max_refetch_per_poll"], 15)
        self.assertFalse(valid["googlecalendar"]["track_vanished"])
        self.assertEqual(valid["googlecalendar"]["max_refetch_per_poll"], 50)

        with self.assertRaises(ValueError):
            validate_source_configs({"gmail": {"track_vanished": "yes"}}, available)
        with self.assertRaises(ValueError):
            validate_source_configs({"googlecalendar": {"track_vanished": 1}}, available)
        with self.assertRaises(ValueError):
            validate_source_configs({"gmail": {"max_refetch_per_poll": 0}}, available)
        with self.assertRaises(ValueError):
            validate_source_configs({"googlecalendar": {"max_refetch_per_poll": 51}}, available)
        with self.assertRaises(ValueError):
            validate_source_configs({"gmail": {"max_refetch_per_poll": True}}, available)

    def test_validate_googletasks_source_config(self) -> None:
        available = SourceRegistry().available_types()
        valid = validate_source_configs(
            {
                "googletasks": {
                    "show_completed": True,
                    "show_assigned": False,
                    "due_lookahead_days": 14,
                    "tasklist_filter": [" Work ", "work", "Personal"],
                    "max_results": 25,
                    "track_vanished": False,
                    "max_refetch_per_poll": 12,
                    "extra_params": {"showHidden": False},
                }
            },
            available,
        )
        gt = valid["googletasks"]
        self.assertTrue(gt["show_completed"])
        self.assertEqual(gt["due_lookahead_days"], 14)
        self.assertEqual(gt["tasklist_filter"], ["Work", "Personal"])
        self.assertEqual(gt["max_results"], 25)
        self.assertFalse(gt["track_vanished"])
        self.assertEqual(gt["max_refetch_per_poll"], 12)

        null_due = validate_source_configs({"googletasks": {"due_lookahead_days": None}}, available)
        self.assertIsNone(null_due["googletasks"]["due_lookahead_days"])

        for bad_cfg in (
            {"show_completed": "yes"},
            {"show_assigned": 1},
            {"due_lookahead_days": 0},
            {"due_lookahead_days": 366},
            {"due_lookahead_days": True},
            {"tasklist_filter": "Work"},
            {"tasklist_filter": [""]},
            {"tasklist_filter": [f"list-{i}" for i in range(51)]},
            {"max_results": 0},
            {"max_results": 101},
            {"track_vanished": "true"},
            {"max_refetch_per_poll": 51},
        ):
            with self.assertRaises(ValueError):
                validate_source_configs({"googletasks": bad_cfg}, available)

    def test_validate_linear_source_config(self) -> None:
        available = SourceRegistry().available_types()
        valid = validate_source_configs(
            {
                "linear": {
                    "assignee_id": " me ",
                    "project_id": " proj-123 ",
                    "exclude_completed": False,
                    "max_results": 40,
                    "track_vanished": True,
                    "max_refetch_per_poll": 8,
                    "extra_params": {"team_id": "team-1"},
                }
            },
            available,
        )
        lin = valid["linear"]
        self.assertEqual(lin["assignee_id"], "me")
        self.assertEqual(lin["project_id"], "proj-123")
        self.assertFalse(lin["exclude_completed"])
        self.assertEqual(lin["max_results"], 40)
        self.assertEqual(lin["max_refetch_per_poll"], 8)

        for bad_cfg in (
            {"assignee_id": 123},
            {"assignee_id": "a" * 129},
            {"project_id": ["p"]},
            {"project_id": "p" * 129},
            {"exclude_completed": "no"},
            {"max_results": 0},
            {"max_results": 101},
            {"track_vanished": 1},
            {"max_refetch_per_poll": 0},
        ):
            with self.assertRaises(ValueError):
                validate_source_configs({"linear": bad_cfg}, available)

    def test_validate_notion_source_config(self) -> None:
        available = SourceRegistry().available_types()
        db_compact = "260beeb057b480dfacc9c3620f730dee"
        db_uuid = "260beeb0-57b4-80df-acc9-c3620f730dee"
        valid = validate_source_configs(
            {
                "notion": {
                    "database_ids": [
                        f"https://www.notion.so/team/Board-{db_compact}?v=1",
                        db_uuid.upper(),
                    ],
                    "filter": {"property": "Status", "status": {"equals": "Open"}},
                    "sort_timestamp": "created_time",
                    "title_property": " Name ",
                    "status_property": " Status ",
                    "due_property": " Due Date ",
                    "max_results": 30,
                    "track_vanished": True,
                    "max_refetch_per_poll": 5,
                    "extra_params": {},
                }
            },
            available,
        )
        nt = valid["notion"]
        self.assertEqual(nt["database_ids"], [db_uuid])
        self.assertEqual(nt["sort_timestamp"], "created_time")
        self.assertEqual(nt["title_property"], "Name")
        self.assertEqual(nt["status_property"], "Status")
        self.assertEqual(nt["due_property"], "Due Date")
        self.assertTrue(nt["track_vanished"])

        for bad_cfg in (
            {"database_ids": "not-a-list"},
            {"database_ids": []},
            {"database_ids": ["invalid-id"]},
            {"database_ids": [f"00000000-0000-0000-0000-0000000000{i:02d}" for i in range(11)]},
            {"filter": "not-a-dict"},
            {"sort_timestamp": "invalid"},
            {"title_property": 123},
            {"status_property": "s" * 129},
            {"due_property": ["Due"]},
            {"max_results": 0},
            {"track_vanished": "false"},
            {"max_refetch_per_poll": 51},
        ):
            with self.assertRaises(ValueError):
                validate_source_configs({"notion": bad_cfg}, available)

    def test_validate_shared_connector_fields_across_all_five_sources(self) -> None:
        available = SourceRegistry().available_types()
        hosted_sources = ("gmail", "googlecalendar", "googletasks", "linear", "notion")
        for source_name in hosted_sources:
            with self.subTest(source=source_name, case="valid"):
                valid = validate_source_configs(
                    {
                        source_name: {
                            "max_results": 1,
                            "extra_params": None,
                            "track_vanished": False,
                            "max_refetch_per_poll": 1,
                        }
                    },
                    available,
                )
                cfg = valid[source_name]
                self.assertEqual(cfg["max_results"], 1)
                self.assertEqual(cfg["extra_params"], {})
                self.assertFalse(cfg["track_vanished"])
                self.assertEqual(cfg["max_refetch_per_poll"], 1)

                upper = validate_source_configs(
                    {
                        source_name: {
                            "max_results": 100,
                            "extra_params": {"k": "v"},
                            "track_vanished": True,
                            "max_refetch_per_poll": 50,
                        }
                    },
                    available,
                )
                self.assertEqual(upper[source_name]["max_results"], 100)
                self.assertEqual(upper[source_name]["extra_params"], {"k": "v"})
                self.assertTrue(upper[source_name]["track_vanished"])
                self.assertEqual(upper[source_name]["max_refetch_per_poll"], 50)

            for field, bad_value in (
                ("max_results", 0),
                ("max_results", 101),
                ("max_results", True),
                ("extra_params", "not-a-dict"),
                ("extra_params", ["list"]),
                ("track_vanished", "yes"),
                ("track_vanished", 1),
                ("max_refetch_per_poll", 0),
                ("max_refetch_per_poll", 51),
                ("max_refetch_per_poll", False),
            ):
                with self.subTest(source=source_name, field=field, bad_value=bad_value):
                    with self.assertRaises(ValueError) as ctx:
                        validate_source_configs({source_name: {field: bad_value}}, available)
                    self.assertIn(f"source_configs.{source_name}.{field}", str(ctx.exception))

    def test_validate_source_configs_rejects_max_snippet_length(self) -> None:
        available = SourceRegistry().available_types()
        for source_name, bad_val in (
            ("gmail", 5000),
            ("gmail", None),
            ("notion", 800),
            ("phone_reminders", 200),
        ):
            with self.subTest(source=source_name, bad_val=bad_val):
                with self.assertRaises(ValueError) as ctx:
                    validate_source_configs(
                        {source_name: {"max_snippet_length": bad_val}},
                        available,
                    )
                msg = str(ctx.exception)
                self.assertIn(f"source_configs.{source_name}.max_snippet_length", msg)
                self.assertIn("triage_context_detail", msg)


class TestDeepMergeSourceConfigs(unittest.TestCase):
    def test_promotes_legacy_connector_alias_without_mutating_existing(self) -> None:
        for source_name in sorted(HOSTED_CONNECTOR_SOURCES):
            with self.subTest(source=source_name):
                existing_extra = {"connector_alias": "work", "region": "us"}
                existing = {source_name: {"extra_params": existing_extra, "max_results": 10}}

                merged = deep_merge_source_configs(existing, {source_name: {"max_results": 25}})

                self.assertEqual(merged[source_name]["connector_alias"], "work")
                self.assertEqual(merged[source_name]["extra_params"], {"region": "us"})
                self.assertEqual(merged[source_name]["max_results"], 25)
                # Caller's existing dict and nested extra_params must not be mutated.
                self.assertEqual(
                    existing,
                    {
                        source_name: {
                            "extra_params": {"connector_alias": "work", "region": "us"},
                            "max_results": 10,
                        }
                    },
                )
                self.assertIs(existing[source_name]["extra_params"], existing_extra)
                self.assertEqual(existing_extra, {"connector_alias": "work", "region": "us"})

    def test_does_not_promote_legacy_alias_when_clearing_legacy_only_extra_params(self) -> None:
        for source_name in sorted(HOSTED_CONNECTOR_SOURCES):
            with self.subTest(source=source_name):
                existing = {
                    source_name: {
                        "extra_params": {"connector_alias": "work", "foo": "bar"},
                        "max_results": 10,
                    }
                }

                merged = deep_merge_source_configs(existing, {source_name: {"extra_params": None}})

                self.assertNotIn("connector_alias", merged[source_name])
                self.assertIsNone(merged[source_name]["extra_params"])
                self.assertEqual(merged[source_name]["max_results"], 10)
                self.assertEqual(
                    existing[source_name]["extra_params"],
                    {"connector_alias": "work", "foo": "bar"},
                )

    def test_clears_existing_top_level_alias_when_incoming_uses_legacy_extra_params(self) -> None:
        existing = {
            "gmail": {
                "connector_alias": "old-top",
                "extra_params": {"existing_key": "keep"},
            }
        }

        merged = deep_merge_source_configs(
            existing,
            {"gmail": {"extra_params": {"connector_alias": "new-legacy", "new_key": "added"}}},
        )

        self.assertNotIn("connector_alias", merged["gmail"])
        self.assertEqual(
            merged["gmail"]["extra_params"],
            {
                "existing_key": "keep",
                "connector_alias": "new-legacy",
                "new_key": "added",
            },
        )
        self.assertEqual(existing["gmail"]["connector_alias"], "old-top")

    def test_preserves_top_level_alias_over_stale_legacy_and_shallow_merges_extra_params(
        self,
    ) -> None:
        existing_extra = {"connector_alias": "stale-legacy", "a": 1, "b": 2}
        existing = {
            "notion": {
                "connector_alias": "primary",
                "extra_params": existing_extra,
            }
        }

        merged = deep_merge_source_configs(
            existing,
            {"notion": {"extra_params": {"b": 20, "c": 30}}},
        )

        self.assertEqual(merged["notion"]["connector_alias"], "primary")
        self.assertEqual(merged["notion"]["extra_params"], {"a": 1, "b": 20, "c": 30})
        self.assertEqual(existing_extra, {"connector_alias": "stale-legacy", "a": 1, "b": 2})

    def test_skips_hosted_alias_normalization_for_non_hosted_sources_and_validates_inputs(
        self,
    ) -> None:
        existing = {
            "phone_reminders": {
                "extra_params": {"connector_alias": "ignored", "keep": True},
            }
        }

        merged = deep_merge_source_configs(
            existing,
            {"phone_reminders": {"extra_params": {"added": 1}}},
        )

        self.assertNotIn("connector_alias", merged["phone_reminders"])
        self.assertEqual(
            merged["phone_reminders"]["extra_params"],
            {"connector_alias": "ignored", "keep": True, "added": 1},
        )

        with self.assertRaisesRegex(ValueError, "JSON object"):
            deep_merge_source_configs({}, ["not-a-dict"])
        with self.assertRaisesRegex(ValueError, "non-empty source name"):
            deep_merge_source_configs({}, {"   ": {"max_results": 5}})
        with self.assertRaisesRegex(ValueError, "source_configs.gmail"):
            deep_merge_source_configs({}, {" Gmail ": "not-a-dict"})

    def test_desktop_hosted_connector_sources_match_backend_single_definition(self) -> None:
        repo_root = Path(__file__).resolve().parents[4]
        validation_path = (
            repo_root / "desktop" / "src" / "components" / "route-card" / "settingsValidation.mjs"
        )
        source = validation_path.read_text(encoding="utf-8")

        validators_match = re.search(
            r"const\s+HOSTED_SOURCE_VALIDATORS\s*=\s*\{(?P<body>[^}]+)\}",
            source,
            re.DOTALL,
        )
        self.assertIsNotNone(
            validators_match,
            "settingsValidation.mjs must define HOSTED_SOURCE_VALIDATORS",
        )
        assert validators_match is not None
        validator_keys = re.findall(
            r"^\s*['\"]?([a-zA-Z0-9_]+)['\"]?\s*:",
            validators_match.group("body"),
            re.MULTILINE,
        )
        self.assertEqual(set(validator_keys), set(HOSTED_CONNECTOR_SOURCES))
        self.assertEqual(len(validator_keys), len(HOSTED_CONNECTOR_SOURCES))

        self.assertRegex(
            source,
            r"export\s+const\s+HOSTED_CONNECTOR_SOURCES\s*=\s*Object\.keys\(HOSTED_SOURCE_VALIDATORS\)",
        )

        # Guard against duplicate inline hardcoded hosted-source array literals.
        array_literals = re.findall(r"\[([^\]]+)\]", source)
        for literal in array_literals:
            quoted_items = set(re.findall(r"['\"]([a-zA-Z0-9_]+)['\"]", literal))
            self.assertNotEqual(
                quoted_items,
                set(HOSTED_CONNECTOR_SOURCES),
                "Duplicate inline hardcoded hosted source list found in settingsValidation.mjs",
            )


if __name__ == "__main__":
    unittest.main()
