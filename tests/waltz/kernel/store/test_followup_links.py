"""Offline unit tests for waltz.kernel.store and waltz.kernel.models."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime

from waltz.kernel.models import (
    InboxItem,
    RouteConfig,
    compute_snapshot_hash,
)
from waltz.kernel.store import (
    WaltzStore,
    bound_followup_metadata,
    build_followup_inbox_item_snapshot,
    format_utc_timestamp,
    resolve_followup_item_link,
)


class TestFollowupLinks(unittest.TestCase):
    def test_bound_followup_metadata_handles_empty_and_non_dict(self) -> None:
        self.assertEqual(bound_followup_metadata(None), {})
        self.assertEqual(bound_followup_metadata({}), {})

    def test_build_followup_inbox_item_snapshot_missing_and_found(self) -> None:
        captured_at = "2026-12-19T12:00:00+00:00"
        missing = build_followup_inbox_item_snapshot(
            None,
            source="gmail",
            item_id="msg-missing",
            captured_at=captured_at,
        )
        self.assertEqual(
            missing,
            {
                "source": "gmail",
                "item_id": "msg-missing",
                "captured_at": captured_at,
                "found": False,
            },
        )

        meta = {"title": "Invoice #101", "from": "billing@example.com"}
        item = InboxItem(
            source="gmail",
            item_id="msg-101",
            kind="email",
            snapshot_hash=compute_snapshot_hash(meta),
            metadata=meta,
        )
        found = build_followup_inbox_item_snapshot(
            item,
            source="gmail",
            item_id="msg-101",
            captured_at=captured_at,
        )
        self.assertTrue(found["found"])
        self.assertEqual(found["source"], "gmail")
        self.assertEqual(found["item_id"], "msg-101")
        self.assertEqual(found["kind"], "email")
        self.assertEqual(found["snapshot_hash"], item.snapshot_hash)
        self.assertEqual(found["metadata"]["title"], "Invoice #101")

    def test_resolve_followup_item_link_validation_and_hydration(self) -> None:
        now_iso = format_utc_timestamp(datetime(2026, 12, 19, 12, 0, tzinfo=UTC))
        with WaltzStore(":memory:") as store:
            store.upsert_route(
                RouteConfig(route_id="personal", session_key="agent:main:dm:1", sources=("gmail",)),
                now_iso,
            )
            self.assertEqual(
                resolve_followup_item_link(
                    store,
                    "personal",
                    source=None,
                    item_id=None,
                    captured_at=now_iso,
                ),
                (None, None, None, None),
            )
            with self.assertRaises(ValueError):
                resolve_followup_item_link(
                    store,
                    "personal",
                    source="gmail",
                    item_id="",
                    captured_at=now_iso,
                )
            with self.assertRaises(ValueError):
                resolve_followup_item_link(
                    store,
                    "personal",
                    source=123,  # type: ignore[arg-type]
                    item_id="msg-1",
                    captured_at=now_iso,
                )

            # Missing item -> reference-only snapshot + warning
            src, iid, snap, warn = resolve_followup_item_link(
                store,
                "personal",
                source="  Gmail ",
                item_id=" msg-404 ",
                captured_at=now_iso,
            )
            self.assertEqual((src, iid), ("gmail", "msg-404"))
            self.assertIsNotNone(snap)
            assert snap is not None
            self.assertFalse(snap["found"])
            self.assertIsNotNone(warn)

            # Existing item -> hydrated snapshot + no warning
            meta = {"title": "Contract review"}
            item = InboxItem(
                source="gmail",
                item_id="msg-200",
                kind="email",
                snapshot_hash=compute_snapshot_hash(meta),
                metadata=meta,
            )
            store.upsert_and_diff_events("personal", [item], now_iso)
            src2, iid2, snap2, warn2 = resolve_followup_item_link(
                store,
                "personal",
                source="GMAIL",
                item_id="msg-200",
                captured_at=now_iso,
            )
            self.assertEqual((src2, iid2), ("gmail", "msg-200"))
            self.assertIsNone(warn2)
            assert snap2 is not None
            self.assertTrue(snap2["found"])
            self.assertEqual(snap2["metadata"]["title"], "Contract review")


class TestFollowupLinksLegacy(unittest.TestCase):
    def test_bound_followup_metadata_enforces_size_and_structure_limits(self) -> None:
        huge = {
            "subject": "A" * 1000,
            "items": list(range(50)),
            "nested": {"a": {"b": {"c": {"d": {"e": "deep"}}}}},
            **{f"extra_{idx:02d}": "x" * 400 for idx in range(50)},
        }
        bounded = bound_followup_metadata(huge)
        self.assertTrue(bounded.get("_truncated"))
        import json as _json

        encoded = _json.dumps(bounded, sort_keys=True, default=str).encode("utf-8")
        self.assertLessEqual(len(encoded), 8192)
        self.assertLessEqual(len(bounded["items"]), 20)

        # An alphabetically-early oversized key (>8KB alone) must not drop smaller later keys.
        oversized_early = {
            "aaa_blob": [{"k1": "y" * 160, "k2": "y" * 160, "k3": "y" * 160} for _ in range(20)],
            "sender": "alice@example.com",
            "subject": "Quarterly review",
        }
        bounded_early = bound_followup_metadata(oversized_early)
        self.assertTrue(bounded_early.get("_truncated"))
        self.assertNotIn("aaa_blob", bounded_early)
        self.assertEqual(bounded_early.get("sender"), "alice@example.com")
        self.assertEqual(bounded_early.get("subject"), "Quarterly review")
        self.assertLessEqual(
            len(_json.dumps(bounded_early, sort_keys=True, default=str).encode("utf-8")),
            8192,
        )


if __name__ == "__main__":
    unittest.main()
