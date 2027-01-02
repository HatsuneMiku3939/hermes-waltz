"""Unit tests for portable route configuration export, preview diff, and safe import."""

from __future__ import annotations

import copy
import unittest
from typing import Any

from waltz.kernel.models import RouteConfig, default_route_settings
from waltz.sources.validation.backup import (
    CONFIG_BACKUP_SCHEMA_VERSION,
    MAX_CONFIG_BACKUP_BYTES,
    export_route_config,
    prepare_route_import,
)

AVAILABLE_TYPES: tuple[str, ...] = (
    "googlecalendar",
    "gmail",
    "googletasks",
    "linear",
    "notion",
    "phone_reminders",
    "phone_calendar",
    "connector",
)


def _sample_route(
    *,
    route_id: str = "personal",
    session_key: str = "discord:thread:123",
    sources: tuple[str, ...] = ("googlecalendar", "gmail"),
    settings: dict[str, Any] | None = None,
) -> RouteConfig:
    base = default_route_settings()
    if settings:
        base.update(settings)
    return RouteConfig(
        route_id=route_id,
        session_key=session_key,
        sources=sources,
        poll_interval_sec=300,
        daily_brief_time="08:30",
        timezone="Asia/Tokyo",
        settings=base,
    )


class TestConfigBackup(unittest.TestCase):
    def test_export_includes_all_15_canonical_settings_and_excludes_runtime_fields(self) -> None:
        route = _sample_route(
            settings={
                "triage_mode": "full",
                "triage_model": "gpt-5.4",
                "triage_provider": "openai",
                "triage_context_detail": "high",
                "workspace_dir": "/tmp/ws-a",
                "triage_rules": [
                    {
                        "id": "tr-1",
                        "title": "VIP mail",
                        "enabled": True,
                        "sources": ["gmail"],
                        "instruction": "Notify immediately for VIP senders.",
                    }
                ],
                "auto_actions": [
                    {
                        "id": "aa-1",
                        "title": "Draft reply",
                        "enabled": True,
                        "sources": ["gmail"],
                        "instruction": "Prepare a short draft reply.",
                    }
                ],
                "custom_sources": [
                    {
                        "name": "github-inbox",
                        "kind": "plugin",
                        "tool": "github_list_notifications",
                        "params": {"all": False},
                    }
                ],
            }
        )
        bundle = export_route_config(route, exported_at="2027-01-02T03:00:00+00:00")

        self.assertEqual(bundle["schema_version"], CONFIG_BACKUP_SCHEMA_VERSION)
        self.assertEqual(bundle["exported_at"], "2027-01-02T03:00:00+00:00")
        self.assertEqual(bundle["source_route_id"], "personal")
        self.assertNotIn("session_key", bundle)
        self.assertNotIn("session_key", bundle["config"])

        settings = bundle["config"]["settings"]
        self.assertEqual(set(settings.keys()), set(default_route_settings().keys()))
        self.assertEqual(len(settings), 15)
        self.assertEqual(settings["triage_model"], "gpt-5.4")
        self.assertEqual(settings["triage_provider"], "openai")

        preview = prepare_route_import(
            route,
            bundle,
            AVAILABLE_TYPES,
            path_exists=lambda p: p == "/tmp/ws-a",
        )
        self.assertFalse(preview.has_changes)
        self.assertEqual(preview.diff["changed_fields"], [])
        self.assertEqual(preview.warnings, ())
        self.assertEqual(preview.updated, route)

    def test_rejects_invalid_schema_version_including_bool_true(self) -> None:
        route = _sample_route()
        base = export_route_config(route, exported_at="2027-01-02T03:00:00+00:00")

        for bad_version in (True, False, 0, 2, "1", None):
            payload = copy.deepcopy(base)
            payload["schema_version"] = bad_version
            with self.assertRaisesRegex(ValueError, "schema_version"):
                prepare_route_import(route, payload, AVAILABLE_TYPES)

    def test_rejects_unknown_and_runtime_keys(self) -> None:
        route = _sample_route()
        base = export_route_config(route, exported_at="2027-01-02T03:00:00+00:00")

        top_bad = copy.deepcopy(base)
        top_bad["session_key"] = "telegram:dm:999"
        with self.assertRaisesRegex(ValueError, "Unsupported top-level key"):
            prepare_route_import(route, top_bad, AVAILABLE_TYPES)

        cfg_bad = copy.deepcopy(base)
        cfg_bad["config"]["seeded_at"] = "2027-01-01T00:00:00+00:00"
        with self.assertRaisesRegex(ValueError, "Unsupported key\\(s\\) in config backup 'config'"):
            prepare_route_import(route, cfg_bad, AVAILABLE_TYPES)

        settings_bad = copy.deepcopy(base)
        settings_bad["config"]["settings"]["last_health_alert_fingerprint"] = "abc"
        with self.assertRaisesRegex(
            ValueError, "Unsupported key\\(s\\) in config backup 'config.settings'"
        ):
            prepare_route_import(route, settings_bad, AVAILABLE_TYPES)

    def test_rejects_oversized_bundle(self) -> None:
        route = _sample_route()
        bundle = export_route_config(route, exported_at="2027-01-02T03:00:00+00:00")
        bundle["config"]["settings"]["triage_instructions"] = "x" * (MAX_CONFIG_BACKUP_BYTES + 100)
        with self.assertRaisesRegex(ValueError, "maximum allowed size"):
            prepare_route_import(route, bundle, AVAILABLE_TYPES)

    def test_rejects_write_verb_custom_source_via_tool_policy(self) -> None:
        route = _sample_route()
        bundle = export_route_config(route, exported_at="2027-01-02T03:00:00+00:00")
        bundle["config"]["settings"]["custom_sources"] = [
            {
                "name": "evil-writer",
                "kind": "plugin",
                "tool": "gmail_delete_message",
                "params": {},
            }
        ]
        with self.assertRaises(ValueError):
            prepare_route_import(route, bundle, AVAILABLE_TYPES)

    def test_workspace_dir_preserve_override_and_missing_warning(self) -> None:
        existing = _sample_route(settings={"workspace_dir": "/local/ws"})
        source_route = _sample_route(
            route_id="other-route",
            settings={"workspace_dir": "/remote/ws"},
        )
        bundle = export_route_config(source_route, exported_at="2027-01-02T03:00:00+00:00")

        preserved = prepare_route_import(
            existing,
            bundle,
            AVAILABLE_TYPES,
            apply_workspace_dir=False,
            path_exists=lambda p: p == "/local/ws",
        )
        self.assertEqual(preserved.updated.settings["workspace_dir"], "/local/ws")
        codes = [w["code"] for w in preserved.warnings]
        self.assertIn("SOURCE_ROUTE_ID_DIFFERENT", codes)
        self.assertIn("WORKSPACE_DIR_MISMATCH", codes)
        self.assertNotIn("WORKSPACE_DIR_MISSING", codes)

        overridden = prepare_route_import(
            existing,
            bundle,
            AVAILABLE_TYPES,
            apply_workspace_dir=True,
            path_exists=lambda p: p == "/local/ws",
        )
        self.assertEqual(overridden.updated.settings["workspace_dir"], "/remote/ws")
        overridden_codes = [w["code"] for w in overridden.warnings]
        self.assertNotIn("WORKSPACE_DIR_MISMATCH", overridden_codes)
        self.assertIn("WORKSPACE_DIR_MISSING", overridden_codes)

    def test_pinned_connector_alias_preserved_including_disabled_and_legacy_cleanup(self) -> None:
        existing = _sample_route(
            sources=("googlecalendar",),  # gmail is disabled on existing, but still pinned!
            settings={
                "source_configs": {
                    "gmail": {"connector_alias": "work-gmail", "query": "is:unread"},
                    "googlecalendar": {"connector_alias": "work-cal"},
                }
            },
        )
        bundle = export_route_config(existing, exported_at="2027-01-02T03:00:00+00:00")
        # Backup omits gmail completely, changes googlecalendar alias (including legacy extra_params),
        # and introduces a connector_alias on unpinned linear.
        bundle["config"]["settings"]["source_configs"] = {
            "googlecalendar": {
                "connector_alias": "other-cal",
                "extra_params": {"connector_alias": "legacy-cal", "timezone": "UTC"},
                "lookahead_hours": 48,
            },
            "linear": {
                "connector_alias": "eng-linear",
                "exclude_completed": True,
            },
        }

        preview = prepare_route_import(
            existing,
            bundle,
            AVAILABLE_TYPES,
            path_exists=lambda _p: True,
        )
        sc = preview.updated.settings["source_configs"]
        self.assertEqual(sc["gmail"]["connector_alias"], "work-gmail")
        self.assertEqual(sc["googlecalendar"]["connector_alias"], "work-cal")
        self.assertNotIn("connector_alias", sc["googlecalendar"].get("extra_params", {}))
        self.assertEqual(sc["googlecalendar"]["extra_params"]["timezone"], "UTC")
        self.assertEqual(sc["googlecalendar"]["lookahead_hours"], 48)
        self.assertEqual(sc["linear"]["connector_alias"], "eng-linear")

        warning_pairs = {(w["code"], w["field"]) for w in preview.warnings}
        self.assertIn(
            ("CONNECTOR_ALIAS_PRESERVED", "settings.source_configs.gmail.connector_alias"),
            warning_pairs,
        )
        self.assertIn(
            ("CONNECTOR_ALIAS_PRESERVED", "settings.source_configs.googlecalendar.connector_alias"),
            warning_pairs,
        )
        self.assertIn(
            ("CONNECTOR_ALIAS_ADOPTED", "settings.source_configs.linear.connector_alias"),
            warning_pairs,
        )

    def test_connector_alias_preserved_message_uses_conflicting_legacy_alias(self) -> None:
        existing = _sample_route(
            sources=("gmail",),
            settings={
                "source_configs": {
                    "gmail": {"connector_alias": "work"},
                }
            },
        )
        bundle = export_route_config(existing, exported_at="2027-01-02T03:00:00+00:00")
        bundle["config"]["settings"]["source_configs"] = {
            "gmail": {
                "connector_alias": "work",
                "extra_params": {"connector_alias": "legacy-other"},
            },
        }

        preview = prepare_route_import(
            existing,
            bundle,
            AVAILABLE_TYPES,
            path_exists=lambda _p: True,
        )
        self.assertEqual(len(preview.warnings), 1)
        warning = preview.warnings[0]
        self.assertEqual(warning["code"], "CONNECTOR_ALIAS_PRESERVED")
        self.assertIn("instead of backup value 'legacy-other'.", warning["message"])
        self.assertNotIn("instead of backup value 'work'", warning["message"])

    def test_structured_diff_accuracy(self) -> None:
        existing = _sample_route(
            sources=("googlecalendar", "gmail"),
            settings={
                "triage_instructions": "Old instructions",
                "triage_rules": [
                    {
                        "id": "tr-keep",
                        "title": "Keep me",
                        "enabled": True,
                        "sources": ["gmail"],
                        "instruction": "Stay same",
                    },
                    {
                        "id": "tr-mod",
                        "title": "Modify me",
                        "enabled": True,
                        "sources": ["gmail"],
                        "instruction": "Before",
                    },
                    {
                        "id": "tr-del",
                        "title": "Delete me",
                        "enabled": True,
                        "sources": ["gmail"],
                        "instruction": "Bye",
                    },
                ],
                "custom_sources": [
                    {
                        "name": "src-old",
                        "kind": "plugin",
                        "tool": "github_list_issues",
                        "params": {},
                    },
                    {
                        "name": "src-mod",
                        "kind": "plugin",
                        "tool": "github_list_prs",
                        "params": {"state": "open"},
                    },
                ],
            },
        )
        bundle = export_route_config(existing, exported_at="2027-01-02T03:00:00+00:00")
        bundle["config"]["sources"] = ["googlecalendar", "linear"]
        bundle["config"]["poll_interval_sec"] = 900
        bundle["config"]["settings"]["triage_instructions"] = "New longer triage instructions"
        bundle["config"]["settings"]["triage_rules"] = [
            {
                "id": "tr-keep",
                "title": "Keep me",
                "enabled": True,
                "sources": ["gmail"],
                "instruction": "Stay same",
            },
            {
                "id": "tr-mod",
                "title": "Modify me v2",
                "enabled": True,
                "sources": ["gmail"],
                "instruction": "After",
            },
            {
                "id": "tr-new",
                "title": "Brand new",
                "enabled": True,
                "sources": ["linear"],
                "instruction": "Notify on P0",
            },
        ]
        bundle["config"]["settings"]["custom_sources"] = [
            {
                "name": "src-mod",
                "kind": "plugin",
                "tool": "github_list_prs",
                "params": {"state": "all"},
            },
            {
                "name": "src-new",
                "kind": "plugin",
                "tool": "github_list_releases",
                "params": {},
            },
        ]

        preview = prepare_route_import(existing, bundle, AVAILABLE_TYPES)
        self.assertTrue(preview.has_changes)
        diff = preview.diff
        self.assertEqual(diff["sources"], {"added": ["linear"], "removed": ["gmail"]})
        self.assertEqual(diff["scalar_changes"]["poll_interval_sec"], {"before": 300, "after": 900})
        self.assertEqual(
            diff["scalar_changes"]["settings.triage_instructions"],
            {
                "changed": True,
                "before_chars": len("Old instructions"),
                "after_chars": len("New longer triage instructions"),
            },
        )
        self.assertEqual(diff["triage_rules"]["added"], [{"id": "tr-new", "title": "Brand new"}])
        self.assertEqual(diff["triage_rules"]["removed"], [{"id": "tr-del", "title": "Delete me"}])
        self.assertEqual(
            diff["triage_rules"]["modified"], [{"id": "tr-mod", "title": "Modify me v2"}]
        )
        self.assertEqual(diff["triage_rules"]["unchanged_count"], 1)
        self.assertEqual(
            diff["custom_sources"],
            {"added": ["src-new"], "removed": ["src-old"], "modified": ["src-mod"]},
        )


if __name__ == "__main__":
    unittest.main()
