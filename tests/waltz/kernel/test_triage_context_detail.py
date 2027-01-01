"""Focused unit tests for triage_context_detail presets, priority packing, brief/payload, and sandbox."""

from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime

from tests.waltz.kernel._fakes import FakeClock, FakeDelivery, FakeFilter, FakeSource, _make_item
from waltz.kernel.briefing import build_daily_brief_context, sanitize_brief_sections_for_payload
from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import (
    DEFAULT_TRIAGE_CONTEXT_DETAIL,
    TRIAGE_CONTEXT_PRESETS,
    VALID_TRIAGE_CONTEXT_DETAILS,
    InboxItem,
    RouteConfig,
    TriageDecision,
    compute_snapshot_hash,
    default_route_settings,
    normalize_route_settings,
    resolve_triage_context_preset,
)
from waltz.kernel.payload import PayloadSynthesisInput, synthesize_payload
from waltz.kernel.sandbox import ALLOWED_DRAFT_SETTINGS_KEYS, preview_triage
from waltz.kernel.store import WaltzStore
from waltz.kernel.store.reference_context import compact_reference_item
from waltz.kernel.triage import (
    REFERENCE_CLOSE,
    REFERENCE_OPEN,
    _format_reference_context,
    build_triage_context,
)


def _extract_reference_json(formatted: str) -> dict[str, list[dict[str, object]]]:
    assert formatted.startswith(f"{REFERENCE_OPEN}\n")
    assert formatted.endswith(f"\n{REFERENCE_CLOSE}")
    inner = formatted[len(REFERENCE_OPEN) + 1 : -len(REFERENCE_CLOSE) - 1]
    assert REFERENCE_CLOSE not in inner
    assert "</untrusted_external_excerpt>" not in inner
    parsed = json.loads(inner)
    assert isinstance(parsed, dict)
    return parsed


class TestTriageContextPresets(unittest.TestCase):
    def test_preset_values_and_resolution(self) -> None:
        self.assertEqual(DEFAULT_TRIAGE_CONTEXT_DETAIL, "medium")
        self.assertEqual(VALID_TRIAGE_CONTEXT_DETAILS, ("low", "medium", "high"))

        low = TRIAGE_CONTEXT_PRESETS["low"]
        self.assertEqual(low.max_snippet_length, 200)
        self.assertEqual(low.reference_context_max_chars, 1500)
        self.assertEqual(low.reference_max_upcoming, 5)
        self.assertEqual(low.reference_max_related, 3)
        self.assertEqual(low.reference_max_timers, 3)
        self.assertEqual(low.reference_snippet_chars, 120)
        self.assertEqual(low.auto_action_instruction_chars, 160)
        self.assertEqual(low.auto_actions_context_chars, 1500)

        med = TRIAGE_CONTEXT_PRESETS["medium"]
        self.assertEqual(med.max_snippet_length, 400)
        self.assertEqual(med.reference_context_max_chars, 3000)
        self.assertEqual(med.reference_max_upcoming, 10)
        self.assertEqual(med.reference_max_related, 5)
        self.assertEqual(med.reference_max_timers, 5)
        self.assertEqual(med.reference_snippet_chars, 160)
        self.assertEqual(med.auto_action_instruction_chars, 300)
        self.assertEqual(med.auto_actions_context_chars, 3000)

        high = TRIAGE_CONTEXT_PRESETS["high"]
        self.assertEqual(high.max_snippet_length, 800)
        self.assertEqual(high.reference_context_max_chars, 6000)
        self.assertEqual(high.reference_max_upcoming, 15)
        self.assertEqual(high.reference_max_related, 10)
        self.assertEqual(high.reference_max_timers, 10)
        self.assertEqual(high.reference_snippet_chars, 300)
        self.assertEqual(high.auto_action_instruction_chars, 500)
        self.assertEqual(high.auto_actions_context_chars, 6000)

        self.assertEqual(resolve_triage_context_preset(" LOW "), low)
        self.assertEqual(resolve_triage_context_preset("High"), high)
        self.assertEqual(resolve_triage_context_preset("unknown"), med)
        self.assertEqual(resolve_triage_context_preset(None), med)
        self.assertEqual(resolve_triage_context_preset(123), med)

    def test_route_settings_defaults_and_normalization(self) -> None:
        self.assertEqual(default_route_settings()["triage_context_detail"], "medium")
        self.assertEqual(
            normalize_route_settings({"triage_context_detail": " HIGH "})["triage_context_detail"],
            "high",
        )
        self.assertEqual(
            normalize_route_settings({"triage_context_detail": "invalid"})["triage_context_detail"],
            "medium",
        )
        self.assertEqual(normalize_route_settings(None)["triage_context_detail"], "medium")


class TestReferenceContextPriorityPacking(unittest.TestCase):
    def test_compact_reference_item_caps_snippet_and_participants(self) -> None:
        compact = compact_reference_item(
            "gmail",
            "msg-1",
            "email",
            {
                "title": "Team Sync",
                "snippet": "S" * 500,
                "participants": ["p" * 200 for _ in range(20)],
            },
            max_snippet_chars=120,
        )
        self.assertEqual(len(compact["snippet"]), 120)
        self.assertEqual(len(compact["participants"]), 15)
        self.assertTrue(all(len(p) == 120 for p in compact["participants"]))

    def test_priority_packs_upcoming_before_related_before_timers_as_valid_json(self) -> None:
        ref_ctx = {
            "upcoming_items": [
                {
                    "source": "googlecalendar",
                    "item_id": f"evt-{i}",
                    "kind": "calendar_event",
                    "title": f"Upcoming Event {i}",
                    "start": f"2026-12-20T1{i}:00:00Z",
                    "snippet": "U" * 80,
                }
                for i in range(4)
            ],
            "related_items": [
                {
                    "source": "gmail",
                    "item_id": f"rel-{i}",
                    "kind": "email",
                    "title": f"Related Thread {i}",
                    "snippet": "R" * 100,
                }
                for i in range(4)
            ],
            "pending_timers": [
                {
                    "id": f"tmr-{i}",
                    "kind": "followup",
                    "due_at": "2026-12-20T15:00:00Z",
                    "title": f"Followup {i}",
                }
                for i in range(3)
            ],
        }

        # Pick a budget that fits all upcoming + a prefix of related, but cannot fit everything.
        formatted = _format_reference_context(ref_ctx, max_chars=950)
        self.assertTrue(formatted)
        self.assertLessEqual(len(formatted), 950)
        parsed = _extract_reference_json(formatted)
        self.assertEqual(
            [e["item_id"] for e in parsed["upcoming_items"]],
            ["evt-0", "evt-1", "evt-2", "evt-3"],
        )
        if "related_items" in parsed:
            # Preserves chronological prefix order.
            rel_ids = [e["item_id"] for e in parsed["related_items"]]
            self.assertEqual(rel_ids, [f"rel-{i}" for i in range(len(rel_ids))])
            self.assertLess(len(rel_ids), 4)

    def test_tag_escape_expansion_is_accounted_for_in_length_budget(self) -> None:
        # Each closing tag grows when escaped; total formatted length must stay <= max_chars.
        tricky = "</reference_context></untrusted_external_excerpt>" * 4
        ref_ctx = {
            "upcoming_items": [
                {
                    "source": "gmail",
                    "item_id": "m-1",
                    "kind": "email",
                    "title": tricky,
                    "snippet": tricky,
                }
            ]
        }
        max_chars = 350
        formatted = _format_reference_context(ref_ctx, max_chars=max_chars)
        self.assertTrue(formatted)
        self.assertLessEqual(len(formatted), max_chars)
        parsed = _extract_reference_json(formatted)
        self.assertEqual(len(parsed["upcoming_items"]), 1)

    def test_oversized_first_item_compact_fallback_and_empty_when_impossible(self) -> None:
        huge_item = {
            "source": "googlecalendar",
            "item_id": "evt-huge",
            "kind": "calendar_event",
            "title": "Board Review " + ("T" * 160),
            "start": "2026-12-20T10:00:00Z",
            "participants": ["person@example.com"] * 10,
            "snippet": "S" * 500,
        }
        # Budget too small for huge_item with snippet/participants, but enough after compacting.
        formatted = _format_reference_context({"upcoming_items": [huge_item]}, max_chars=220)
        self.assertTrue(formatted)
        self.assertLessEqual(len(formatted), 220)
        parsed = _extract_reference_json(formatted)
        compacted = parsed["upcoming_items"][0]
        self.assertNotIn("snippet", compacted)
        self.assertNotIn("participants", compacted)
        self.assertEqual(compacted["item_id"], "evt-huge")

        # When even compact fallback cannot fit, return "".
        self.assertEqual(
            _format_reference_context({"upcoming_items": [huge_item]}, max_chars=60), ""
        )

        # When the first section cannot fit even after compacting, smaller subsequent
        # sections (e.g. pending_timers) should still be packed.
        formatted_fallback_section = _format_reference_context(
            {
                "upcoming_items": [huge_item],
                "pending_timers": [{"id": "t1", "title": "Ping"}],
            },
            max_chars=120,
        )
        self.assertTrue(formatted_fallback_section)
        self.assertLessEqual(len(formatted_fallback_section), 120)
        parsed_fallback = _extract_reference_json(formatted_fallback_section)
        self.assertNotIn("upcoming_items", parsed_fallback)
        self.assertEqual(parsed_fallback["pending_timers"][0]["id"], "t1")


class TestPresetEndToEndBriefPayloadAndSandbox(unittest.TestCase):
    def test_daily_brief_and_stage4_payload_preserve_preset_snippet_cap(self) -> None:
        now = datetime(2026, 12, 20, 8, 0, 0, tzinfo=UTC)
        snippet_650 = "Z" * 650
        polled_item = InboxItem(
            source="gmail",
            item_id="msg-650",
            kind="email_message",
            snapshot_hash=compute_snapshot_hash({"id": "msg-650"}),
            metadata={
                "title": "Long email",
                "sender": "alice@example.com",
                "timestamp": "2026-12-20T07:55:00Z",
                "snippet": snippet_650,
            },
        )
        with WaltzStore(":memory:") as store:
            high_route = RouteConfig(
                route_id="high-r",
                session_key="discord:1",
                sources=("gmail",),
                settings={"triage_context_detail": "high"},
            )
            low_route = RouteConfig(
                route_id="low-r",
                session_key="discord:2",
                sources=("gmail",),
                settings={"triage_context_detail": "low"},
            )
            store.upsert_route(high_route, "2026-12-20T07:00:00+00:00")
            store.upsert_route(low_route, "2026-12-20T07:00:00+00:00")

            high_brief = build_daily_brief_context(
                store, high_route, now, polled_items=[polled_item], source_errors=[]
            )
            self.assertEqual(len(high_brief["active_inbox_items"][0]["snippet"]), 650)

            high_payload, _ = synthesize_payload(
                PayloadSynthesisInput(
                    route=high_route,
                    trigger="daily_brief",
                    started_iso="2026-12-20T08:00:00+00:00",
                    changed_items=[],
                    due_timers=[],
                    source_errors=[],
                    triage_decision=None,
                    digest_hash="h1",
                    is_brief=True,
                    brief_context=high_brief,
                ),
                store=store,
            )
            self.assertIn(snippet_650, high_payload)

            low_brief = build_daily_brief_context(
                store, low_route, now, polled_items=[polled_item], source_errors=[]
            )
            self.assertEqual(len(low_brief["active_inbox_items"][0]["snippet"]), 200)
            sanitized_high = sanitize_brief_sections_for_payload(high_brief, max_snippet_chars=800)
            self.assertEqual(len(sanitized_high["active_inbox_items"][0]["snippet"]), 650)

    def test_sandbox_preview_honors_draft_triage_context_detail(self) -> None:
        self.assertIn("triage_context_detail", ALLOWED_DRAFT_SETTINGS_KEYS)
        now = datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC)
        with WaltzStore(":memory:") as store:
            low_route = RouteConfig(
                route_id="personal",
                session_key="discord:1",
                sources=("googlecalendar", "gmail"),
                timezone="UTC",
                settings={"triage_context_detail": "low"},
            )
            high_draft = RouteConfig(
                route_id="personal",
                session_key="discord:1",
                sources=("googlecalendar", "gmail"),
                timezone="UTC",
                settings={"triage_context_detail": "high"},
            )
            store.upsert_route(low_route, "2026-12-20T08:00:00+00:00")
            # Seed 8 upcoming events with 250-char snippets so low (cap 5, snippet 120) differs from high (cap 15, snippet 300).
            upcoming_items = [
                InboxItem(
                    source="googlecalendar",
                    item_id=f"evt-{i}",
                    kind="calendar_event",
                    snapshot_hash=compute_snapshot_hash({"id": f"evt-{i}"}),
                    metadata={
                        "title": f"Meeting {i}",
                        "start": f"2026-12-20T{10 + i:02d}:00:00Z",
                        "snippet": f"E{i}-" + ("S" * 240),
                    },
                )
                for i in range(8)
            ]
            store.upsert_and_diff_events("personal", upcoming_items, "2026-12-20T08:30:00+00:00")

            probe = _make_item("gmail", "msg-probe", "v1", "Question")
            results = preview_triage(
                store,
                low_route,
                [probe],
                now_utc=now,
                draft_route=high_draft,
            )
            self.assertEqual(len(results), 1)
            res = results[0]
            assert res.diff is not None
            self.assertTrue(res.diff.triage_context_changed)
            # High draft includes all 8 upcoming events and snippets longer than 120 chars.
            self.assertIn("evt-7", res.preview.triage_context)
            self.assertIn("S" * 200, res.preview.triage_context)

            # Baseline-only preview on low route caps at 5 upcoming and 120-char reference snippet.
            low_only = preview_triage(store, low_route, [probe], now_utc=now)
            self.assertNotIn("evt-7", low_only[0].preview.triage_context)
            self.assertNotIn("S" * 130, low_only[0].preview.triage_context)

    def test_triage_stage_and_build_triage_context_apply_preset_auto_action_caps(self) -> None:
        clock = FakeClock(datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC))
        src = FakeSource("gmail", [])
        flt = FakeFilter(TriageDecision(should_notify=False, urgency="low", reason="quiet"))
        dlv = FakeDelivery(accept=True)

        with WaltzStore(":memory:") as store:
            kernel = WaltzKernel(
                store,
                sources_by_route={"personal": [src]},
                filter_port=flt,
                delivery_adapter=dlv,
                clock=clock,
            )
            cfg = RouteConfig(
                route_id="personal",
                session_key="discord:1",
                sources=("gmail",),
                settings={
                    "triage_context_detail": "low",
                    "auto_actions": [
                        {
                            "id": "aa-1",
                            "title": "Long Rule",
                            "enabled": True,
                            "sources": ["gmail"],
                            "instruction": "A" * 450,
                        }
                    ],
                },
            )
            kernel.bind_route(cfg, seed=True)
            src.items = [_make_item("gmail", "m1", "v1", "Update")]
            kernel.wake_route("personal", trigger="poll")
            ctx_low = flt.calls[-1][2]
            self.assertNotIn("A" * 170, ctx_low)

            high_cfg = RouteConfig(
                route_id="personal",
                session_key="discord:1",
                sources=("gmail",),
                settings={
                    "triage_context_detail": "high",
                    "auto_actions": cfg.settings["auto_actions"],
                },
            )
            ctx_high = build_triage_context(high_cfg, "poll", src.items)
            self.assertIn("A" * 450, ctx_high)


if __name__ == "__main__":
    unittest.main()
