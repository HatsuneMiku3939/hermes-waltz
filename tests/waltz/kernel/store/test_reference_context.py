"""Unit and characterization tests for waltz.kernel.store.reference_context."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from waltz.kernel.models import InboxItem, RouteConfig, compute_snapshot_hash
from waltz.kernel.store import WaltzStore, format_utc_timestamp
from waltz.kernel.store.reference_context import (
    compact_reference_item,
    extract_participant_tokens,
    normalize_participant_token,
)


def _make_item(source: str, item_id: str, kind: str, metadata: dict[str, object]) -> InboxItem:
    return InboxItem(
        source=source,
        item_id=item_id,
        kind=kind,
        snapshot_hash=compute_snapshot_hash({"id": item_id, **metadata}),
        metadata=dict(metadata),
    )


def _seed_route(store: WaltzStore, now_iso: str) -> None:
    store.upsert_route(
        RouteConfig(
            route_id="personal",
            session_key="discord:chan-1",
            timezone="Asia/Tokyo",
            sources=("googlecalendar", "gmail", "googletasks"),
        ),
        now_iso,
    )


def test_participant_normalization_and_extraction() -> None:
    assert normalize_participant_token(None) == ""
    assert normalize_participant_token("   ") == ""
    assert normalize_participant_token("Alice <Alice@Example.COM>") == "alice@example.com"
    assert normalize_participant_token("  Bob@Example.COM ") == "bob@example.com"

    tokens = extract_participant_tokens(
        {
            "participants": ["Alice <alice@example.com>", "carol@example.com", ""],
            "sender": "Dave <dave@example.com>",
            "organizer": "eve@example.com",
        }
    )
    assert tokens == {
        "alice@example.com",
        "carol@example.com",
        "dave@example.com",
        "eve@example.com",
    }


def test_compact_reference_item_formats_fields_and_caps_participants() -> None:
    compact = compact_reference_item(
        "googlecalendar",
        "cal-allday",
        "calendar_event",
        {
            "summary": "  Company Offsite  ",
            "start": "2026-12-20",
            "status": "confirmed",
            "lifecycle": "active",
            "location": "Tokyo HQ",
            "participants": [f"u{i}@example.com" for i in range(20)],
            "snippet": "All hands",
        },
    )
    assert compact["title"] == "Company Offsite"
    assert compact["all_day"] is True
    assert compact["status"] == "confirmed"
    assert compact["lifecycle"] == "active"
    assert compact["location"] == "Tokyo HQ"
    assert len(compact["participants"]) == 15
    assert compact["snippet"] == "All hands"

    fallback = compact_reference_item("gmail", "msg-fallback", "email", {})
    assert fallback["title"] == "msg-fallback"


def test_reference_context_matches_real_participant_keys_and_skips_malformed_json() -> None:
    now = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    now_iso = format_utc_timestamp(now)
    with WaltzStore(":memory:") as store:
        _seed_route(store, now_iso)
        items = [
            _make_item(
                "gmail",
                "mail-alice",
                "email",
                {
                    "subject": "Contract draft",
                    "sender": "Alice <alice@example.com>",
                    "participants": ["alice@example.com", "me@example.com"],
                },
            ),
            _make_item(
                "googlecalendar",
                "cal-org",
                "calendar_event",
                {
                    "summary": "Past meeting with Alice",
                    "start": format_utc_timestamp(now - timedelta(hours=3)),
                    "organizer": "alice@example.com",
                },
            ),
            _make_item(
                "gmail",
                "mail-unrelated",
                "email",
                {
                    "subject": "Newsletter",
                    "sender": "news@example.com",
                },
            ),
            _make_item(
                "gmail",
                "mail-changed",
                "email",
                {
                    "subject": "Follow-up from Alice",
                    "sender": "Alice <alice@example.com>",
                },
            ),
        ]
        store.upsert_and_diff_events("personal", items, now_iso)

        # Inject a malformed metadata_json row directly to verify resilient skipping.
        bad_item = _make_item("gmail", "bad-json", "email", {"subject": "Corrupt"})
        store.upsert_and_diff_events("personal", [bad_item], now_iso)
        store._conn.execute(
            "UPDATE inbox_events SET metadata_json = ? WHERE route_id = ? AND item_id = ?",
            ("{not-json", "personal", "bad-json"),
        )
        store._conn.commit()

        ctx = store.build_reference_context(
            "personal",
            changed_items=[items[3]],
            now_utc=now,
            lookahead_hours=12,
        )
        related_ids = {entry["item_id"] for entry in ctx["related_items"]}
        assert related_ids == {"mail-alice", "cal-org"}


def test_reference_context_empty_sources_preserves_pending_timers() -> None:
    now = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    now_iso = format_utc_timestamp(now)
    with WaltzStore(":memory:") as store:
        _seed_route(store, now_iso)
        cal_item = _make_item(
            "googlecalendar",
            "cal-1",
            "calendar_event",
            {"summary": "Standup", "start": format_utc_timestamp(now + timedelta(hours=1))},
        )
        store.upsert_and_diff_events("personal", [cal_item], now_iso)
        store.add_timer(
            "personal",
            "followup",
            due_at=format_utc_timestamp(now + timedelta(hours=2)),
            title="Ping vendor",
            created_at=now_iso,
        )

        ctx = store.build_reference_context(
            "personal",
            changed_items=[],
            now_utc=now,
            sources=set(),
        )
        assert ctx["upcoming_items"] == []
        assert ctx["related_items"] == []
        assert len(ctx["pending_timers"]) == 1
        assert ctx["pending_timers"][0]["title"] == "Ping vendor"


def test_snapshot_assemble_excludes_changed_keys_before_slicing_and_isolates_mutations() -> None:
    now = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    now_iso = format_utc_timestamp(now)
    with WaltzStore(":memory:") as store:
        _seed_route(store, now_iso)
        # Seed 11 upcoming events sharing a participant so we can verify cap=10 and no leak into related.
        cal_items = [
            _make_item(
                "googlecalendar",
                f"cal-{idx:02d}",
                "calendar_event",
                {
                    "summary": f"Meeting {idx:02d}",
                    "start": format_utc_timestamp(now + timedelta(minutes=15 * (idx + 1))),
                    "participants": ["alice@example.com"],
                },
            )
            for idx in range(11)
        ]
        store.upsert_and_diff_events("personal", cal_items, now_iso)

        snapshot = store.load_reference_context_snapshot(
            "personal",
            now_utc=now,
            lookahead_hours=12,
            route_timezone="Asia/Tokyo",
        )
        ctx_first = snapshot.assemble(changed_items=[cal_items[0]], max_upcoming=10, max_related=5)
        upcoming_ids = [entry["item_id"] for entry in ctx_first["upcoming_items"]]
        assert len(upcoming_ids) == 10
        assert "cal-00" not in upcoming_ids
        assert "cal-10" in upcoming_ids
        assert ctx_first["related_items"] == []

        # Mutating returned participants list must not pollute subsequent assemblies.
        ctx_first["upcoming_items"][0]["participants"].append("mutated@example.com")
        ctx_second = snapshot.assemble(changed_items=[cal_items[1]], max_upcoming=10, max_related=5)
        assert "mutated@example.com" not in ctx_second["upcoming_items"][0]["participants"]


def test_high_volume_emails_do_not_evict_older_upcoming_events_or_tasks() -> None:
    now = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
    old_seen_iso = format_utc_timestamp(now - timedelta(days=5))
    recent_seen_iso = format_utc_timestamp(now)
    with WaltzStore(":memory:") as store:
        _seed_route(store, old_seen_iso)
        old_cal = _make_item(
            "googlecalendar",
            "cal-old-seen",
            "calendar_event",
            {
                "summary": "Board Review",
                "start": format_utc_timestamp(now + timedelta(hours=2)),
            },
        )
        old_task = _make_item(
            "googletasks",
            "task-old-seen",
            "google_task",
            {
                "title": "Submit quarterly report",
                "due_at": format_utc_timestamp(now + timedelta(hours=4)),
            },
        )
        store.upsert_and_diff_events("personal", [old_cal, old_task], old_seen_iso)

        # Flood inbox_events with >500 newer emails so a naive last_seen_at LIMIT 500 would evict.
        emails = [
            _make_item(
                "gmail",
                f"mail-{idx:04d}",
                "email",
                {"subject": f"Bulk notice {idx}", "sender": "bulk@example.com"},
            )
            for idx in range(520)
        ]
        store.upsert_and_diff_events("personal", emails, recent_seen_iso)

        ctx = store.build_reference_context(
            "personal",
            changed_items=[emails[-1]],
            now_utc=now,
            lookahead_hours=12,
            route_timezone="Asia/Tokyo",
        )
        upcoming_ids = [entry["item_id"] for entry in ctx["upcoming_items"]]
        assert upcoming_ids == ["cal-old-seen", "task-old-seen"]


def test_legacy_db_without_in_latest_poll_migrates_and_creates_reference_indexes(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE inbox_events (
            route_id TEXT NOT NULL,
            source TEXT NOT NULL,
            item_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            snapshot_hash TEXT NOT NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            revision INTEGER NOT NULL DEFAULT 1,
            processed_revision INTEGER NOT NULL DEFAULT 0,
            notified_revision INTEGER NOT NULL DEFAULT 0,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            reported_hash TEXT,
            PRIMARY KEY (route_id, source, item_id)
        )
        """
    )
    conn.commit()
    conn.close()

    with WaltzStore(db_path) as store:
        indexes = {
            row["name"] for row in store._conn.execute("PRAGMA index_list(inbox_events)").fetchall()
        }
        assert "idx_inbox_events_route_last_seen" in indexes
        assert "idx_inbox_events_route_scheduled" in indexes
