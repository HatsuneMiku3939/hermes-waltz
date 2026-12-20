"""Direct contract tests for waltz.sources.validation helpers and apply_route_update."""

from __future__ import annotations

import unittest

from waltz.kernel.models import RouteConfig
from waltz.sources.validation import (
    apply_route_update,
    deep_merge_source_configs,
    validate_auto_actions,
    validate_custom_sources,
    validate_triage_rules,
)


class TestValidationContracts(unittest.TestCase):
    def test_deep_merge_source_configs_merges_nested_dicts_and_overrides_scalars(self) -> None:
        base = {
            "gmail": {"query": "in:inbox", "extra_params": {"a": 1, "b": 2}},
            "googlecalendar": {"lookahead_hours": 24},
        }
        patch = {
            "gmail": {"extra_params": {"b": 99, "c": 3}},
        }
        merged = deep_merge_source_configs(base, patch)
        self.assertEqual(merged["gmail"]["query"], "in:inbox")
        self.assertEqual(merged["gmail"]["extra_params"], {"a": 1, "b": 99, "c": 3})
        self.assertEqual(merged["googlecalendar"]["lookahead_hours"], 24)

    def test_validate_auto_actions_and_triage_rules_reject_invalid_entries(self) -> None:
        actions = validate_auto_actions(
            [{"title": "Archive", "instruction": "Archive promo", "sources": ["Gmail"]}]
        )
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["sources"], ["gmail"])

        rules = validate_triage_rules(
            [{"title": "Urgent", "instruction": "Always notify", "enabled": True}]
        )
        self.assertEqual(len(rules), 1)

        with self.assertRaises(ValueError):
            validate_auto_actions([{"title": "", "instruction": "missing title"}])
        with self.assertRaises(ValueError):
            validate_triage_rules("not-a-list")  # type: ignore[arg-type]

    def test_validate_custom_sources_rejects_write_tools_and_unknown_kind(self) -> None:
        with self.assertRaisesRegex(ValueError, "read-only|not allowed|forbidden|write"):
            validate_custom_sources(
                [
                    {
                        "name": "bad_write",
                        "kind": "connector",
                        "connector": "gmail",
                        "tool": "SEND_EMAIL",
                    }
                ]
            )
        with self.assertRaisesRegex(ValueError, "kind"):
            validate_custom_sources([{"name": "bad_kind", "kind": "unknown", "tool": "LIST_ITEMS"}])

    def test_apply_route_update_validates_and_returns_updated_route(self) -> None:
        base = RouteConfig(
            route_id="personal",
            session_key="agent:main:dm:1",
            sources=("gmail",),
            poll_interval_sec=600,
            daily_brief_time="08:00",
            timezone="UTC",
        )
        updated = apply_route_update(
            base,
            {
                "poll_interval_sec": 300,
                "timezone": "Asia/Seoul",
                "triage_mode": "full",
                "source_configs": {"gmail": {"max_results": 25}},
            },
            available_types=("gmail", "googlecalendar"),
        )
        self.assertEqual(updated.poll_interval_sec, 300)
        self.assertEqual(updated.timezone, "Asia/Seoul")
        self.assertEqual(updated.settings["triage_mode"], "full")
        self.assertEqual(updated.settings["source_configs"]["gmail"]["max_results"], 25)

        with self.assertRaises(ValueError):
            apply_route_update(base, {"timezone": "Not/A_Zone"}, available_types=("gmail",))

    def test_apply_route_update_requires_notion_database_ids_when_enabled(self) -> None:
        base = RouteConfig(
            route_id="personal",
            session_key="agent:main:dm:1",
            sources=("gmail",),
            poll_interval_sec=600,
            daily_brief_time="08:00",
            timezone="UTC",
        )
        with self.assertRaisesRegex(ValueError, "database_ids"):
            apply_route_update(
                base,
                {"sources": ["gmail", "notion"]},
                available_types=("gmail", "notion"),
            )

        updated = apply_route_update(
            base,
            {
                "sources": ["gmail", "notion"],
                "source_configs": {
                    "notion": {"database_ids": ["260beeb057b480dfacc9c3620f730dee"]}
                },
            },
            available_types=("gmail", "notion"),
        )
        self.assertEqual(updated.sources, ("gmail", "notion"))
        self.assertEqual(
            updated.settings["source_configs"]["notion"]["database_ids"],
            ["260beeb0-57b4-80df-acc9-c3620f730dee"],
        )


if __name__ == "__main__":
    unittest.main()
