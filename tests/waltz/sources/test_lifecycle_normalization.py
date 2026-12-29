"""Tests for M3 source lifecycle emission, lifecycle_map validation, and end-to-end filtering."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import RouteConfig, compute_snapshot_hash
from waltz.kernel.store import WaltzStore
from waltz.sources.generic_mcp import GenericMcpSource
from waltz.sources.googlecalendar import GoogleCalendarSource
from waltz.sources.googletasks import GoogleTasksSource
from waltz.sources.item_mapping import FieldMapping, normalize_mapped_items
from waltz.sources.linear import LinearSource
from waltz.sources.notion import NotionSource
from waltz.sources.phone import PhoneCalendarSource, PhoneRemindersSource
from waltz.sources.registry import SourceRegistry
from waltz.sources.validation.custom_sources import validate_custom_sources
from waltz.sources.validation.rules import validate_lifecycle_map
from waltz.sources.validation.source_configs import validate_source_configs


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now_utc(self) -> datetime:
        return self._now


class _StubConnector:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        return self._payload


class _StubPluginPort:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def call_readonly(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        return self._payload


class _StubMcpPort:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def call_readonly(
        self,
        server: str,
        tool_name: str,
        arguments: dict[str, Any],
        call_id: str,
    ) -> dict[str, Any]:
        return self._payload


def test_validate_lifecycle_map_rules_and_error_cases() -> None:
    assert validate_lifecycle_map(None) == {}
    assert validate_lifecycle_map(
        {" Done ": "completed", "완료": "COMPLETED", "Won't Do": "canceled"}
    ) == {"done": "completed", "완료": "completed", "won't do": "cancelled"}

    with pytest.raises(ValueError, match="must be a JSON object"):
        validate_lifecycle_map(["completed"])

    with pytest.raises(ValueError, match="cannot exceed 50 entries"):
        validate_lifecycle_map({f"s{i}": "completed" for i in range(51)})

    with pytest.raises(ValueError, match="non-empty string"):
        validate_lifecycle_map({"   ": "completed"})

    with pytest.raises(ValueError, match="cannot exceed 64 characters"):
        validate_lifecycle_map({"x" * 65: "completed"})

    with pytest.raises(ValueError, match="Duplicate case-insensitive key"):
        validate_lifecycle_map({"Done": "completed", "done": "cancelled"})

    with pytest.raises(ValueError, match="Invalid lifecycle value"):
        validate_lifecycle_map({"Done": "vanished"})


def test_validation_and_route_config_sqlite_round_trip_preserve_lifecycle_map(
    tmp_path: Path,
) -> None:
    validated_sc = validate_source_configs(
        {
            "notion": {
                "database_ids": ["12345678-1234-1234-1234-1234567890ab"],
                "status_property": "Status",
                "lifecycle_map": {"Done": "completed", "완료": "completed"},
            }
        },
        available_types={"notion"},
    )
    assert validated_sc["notion"]["lifecycle_map"] == {"done": "completed", "완료": "completed"}

    validated_custom = validate_custom_sources(
        [
            {
                "name": "gh_issues",
                "kind": "mcp",
                "server": "github",
                "tool": "list_issues",
                "status_field": "issue_state",
                "lifecycle_map": {"Closed": "completed", "Won't Fix": "canceled"},
            }
        ]
    )
    assert validated_custom[0]["status_field"] == "issue_state"
    assert validated_custom[0]["lifecycle_map"] == {
        "closed": "completed",
        "won't fix": "cancelled",
    }

    # RouteConfig normalization and SQLite save/load preserve status_field & lifecycle_map.
    store = WaltzStore(tmp_path / "waltz.db")
    route = RouteConfig(
        route_id="work",
        session_key="discord:work",
        timezone="Asia/Tokyo",
        sources=("notion", "gh_issues"),
        settings={
            "source_configs": validated_sc,
            "custom_sources": validated_custom,
        },
    )
    store.upsert_route(route, "2026-12-21T09:00:00+00:00")
    loaded = store.get_route("work")
    assert loaded is not None
    assert loaded.settings["source_configs"]["notion"]["lifecycle_map"] == {
        "done": "completed",
        "완료": "completed",
    }
    assert loaded.settings["custom_sources"][0]["status_field"] == "issue_state"
    assert loaded.settings["custom_sources"][0]["lifecycle_map"] == {
        "closed": "completed",
        "won't fix": "cancelled",
    }

    with pytest.raises(ValueError, match="Invalid lifecycle value"):
        validate_source_configs(
            {
                "notion": {
                    "database_ids": ["12345678-1234-1234-1234-1234567890ab"],
                    "lifecycle_map": {"Done": "invalid_state"},
                }
            },
            available_types={"notion"},
        )

    with pytest.raises(ValueError, match="Invalid lifecycle value"):
        validate_custom_sources(
            [
                {
                    "name": "gh_issues",
                    "kind": "mcp",
                    "server": "github",
                    "tool": "list_issues",
                    "lifecycle_map": {"Closed": "invalid_state"},
                }
            ]
        )


def test_built_in_sources_emit_lifecycle_and_preserve_active_hashes() -> None:
    """[SRC-AC-007] Built-in sources normalize canonical lifecycle while preserving active hashes."""
    clock = _FixedClock(datetime(2026, 12, 21, 0, 0, tzinfo=UTC))

    # Google Calendar: confirmed -> active, cancelled -> cancelled.
    gcal = GoogleCalendarSource(
        connector=_StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "items": [
                            {
                                "id": "gc-1",
                                "updated": "2026-12-20T00:00:00Z",
                                "status": "tentative",
                                "summary": "Sync",
                                "start": {"dateTime": "2026-12-21T10:00:00+09:00"},
                                "end": {"dateTime": "2026-12-21T11:00:00+09:00"},
                            },
                            {
                                "id": "gc-2",
                                "updated": "2026-12-20T00:00:00Z",
                                "status": "cancelled",
                                "summary": "Canceled Sync",
                                "start": {"dateTime": "2026-12-21T12:00:00+09:00"},
                                "end": {"dateTime": "2026-12-21T13:00:00+09:00"},
                            },
                        ]
                    },
                }
            }
        ),
        clock=clock,
    )
    gcal_items, err = gcal.poll()
    assert err is None
    assert gcal_items[0].metadata["lifecycle"] == "active"
    assert gcal_items[0].metadata["status"] == "tentative"
    assert gcal_items[1].metadata["lifecycle"] == "cancelled"
    assert gcal_items[1].metadata["status"] == "cancelled"

    # Google Tasks: needsAction -> active, completed -> completed.
    gtasks = GoogleTasksSource(
        connector=_StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "tasks": [
                            {
                                "id": "t1",
                                "tasklist_id": "l1",
                                "title": "Active",
                                "status": "needsAction",
                                "updated": "2026-12-20T00:00:00Z",
                                "due": "2026-12-21T00:00:00.000Z",
                            },
                            {
                                "id": "t2",
                                "tasklist_id": "l1",
                                "title": "Done",
                                "status": "completed",
                                "updated": "2026-12-20T00:00:00Z",
                                "due": "2026-12-21T00:00:00.000Z",
                            },
                        ]
                    },
                }
            }
        ),
        clock=clock,
    )
    gt_items, err = gtasks.poll()
    assert err is None
    assert gt_items[0].metadata["lifecycle"] == "active"
    assert gt_items[1].metadata["lifecycle"] == "completed"
    assert gt_items[1].metadata["status"] == "completed"

    # Linear: mixed-case state_type and archived precedence.
    linear = LinearSource(
        connector=_StubConnector(
            {
                "response": {
                    "successful": True,
                    "data": {
                        "issues": {
                            "nodes": [
                                {
                                    "id": "lin-1",
                                    "identifier": "ENG-1",
                                    "title": "Done",
                                    "updatedAt": "2026-12-20T00:00:00Z",
                                    "state": {"name": "Done", "type": "Completed"},
                                },
                                {
                                    "id": "lin-2",
                                    "identifier": "ENG-2",
                                    "title": "Archived",
                                    "updatedAt": "2026-12-20T00:00:00Z",
                                    "archivedAt": "2026-12-20T01:00:00Z",
                                    "state": {"name": "In Progress", "type": "started"},
                                },
                                {
                                    "id": "lin-3",
                                    "identifier": "ENG-3",
                                    "title": "Canceled",
                                    "updatedAt": "2026-12-20T00:00:00Z",
                                    "state": {"name": "Won't Fix", "type": "Canceled"},
                                },
                            ],
                            "pageInfo": {"hasNextPage": False},
                        }
                    },
                }
            }
        ),
        assignee_id="",
        exclude_completed=False,
        clock=clock,
    )
    lin_items, err = linear.poll()
    assert err is None
    assert [i.metadata["lifecycle"] for i in lin_items] == ["completed", "archived", "cancelled"]
    assert lin_items[0].metadata["state"] == "Done"

    # Phone reminders & calendar: active hash unchanged, inactive transition changes hash.
    active_rem_raw = {
        "id": "r1",
        "title": "Buy milk",
        "due_date": "2026-12-21",
        "all_day": True,
        "list": "Home",
        "list_id": "l1",
        "priority": 1,
        "completed": False,
    }
    completed_rem_raw = {**active_rem_raw, "completed": True}
    rem_active = PhoneRemindersSource(
        plugin_port=_StubPluginPort(
            {"status": "succeeded", "result": {"reminders": [active_rem_raw]}}
        ),
        clock=clock,
    ).poll()[0][0]
    rem_done = PhoneRemindersSource(
        plugin_port=_StubPluginPort(
            {"status": "succeeded", "result": {"reminders": [completed_rem_raw]}}
        ),
        clock=clock,
    ).poll()[0][0]
    expected_pre_m3_rem_hash = compute_snapshot_hash(
        {
            "id": "r1",
            "title": "Buy milk",
            "timestamp": "2026-12-21",
            "list": "Home",
            "list_id": "l1",
            "priority": "1",
            "all_day": True,
        }
    )
    assert rem_active.metadata["lifecycle"] == "active"
    assert rem_active.snapshot_hash == expected_pre_m3_rem_hash
    assert rem_done.metadata["lifecycle"] == "completed"
    assert rem_done.snapshot_hash != expected_pre_m3_rem_hash

    cal_active = PhoneCalendarSource(
        plugin_port=_StubPluginPort(
            {
                "status": "succeeded",
                "result": {
                    "events": [
                        {
                            "id": "c1",
                            "title": "Lunch",
                            "start": "2026-12-21T12:00:00+09:00",
                            "end": "2026-12-21T13:00:00+09:00",
                            "location": "Cafe",
                        }
                    ]
                },
            }
        ),
        clock=clock,
    ).poll()[0][0]
    cal_cancelled = PhoneCalendarSource(
        plugin_port=_StubPluginPort(
            {
                "status": "succeeded",
                "result": {
                    "events": [
                        {
                            "id": "c1",
                            "title": "Lunch",
                            "start": "2026-12-21T12:00:00+09:00",
                            "end": "2026-12-21T13:00:00+09:00",
                            "location": "Cafe",
                            "status": "cancelled",
                        }
                    ]
                },
            }
        ),
        clock=clock,
    ).poll()[0][0]
    expected_pre_m3_cal_hash = compute_snapshot_hash(
        {
            "id": "c1",
            "summary": "Lunch",
            "start": "2026-12-21T12:00:00+09:00",
            "end": "2026-12-21T13:00:00+09:00",
            "location": "Cafe",
        }
    )
    assert cal_active.metadata["lifecycle"] == "active"
    assert cal_active.snapshot_hash == expected_pre_m3_cal_hash
    assert cal_cancelled.metadata["lifecycle"] == "cancelled"
    assert cal_cancelled.snapshot_hash != expected_pre_m3_cal_hash


def test_field_mapping_status_field_and_lifecycle_map_semantics() -> None:
    # Explicit status_field does NOT fall back to unrelated 'state' when empty.
    mapping = FieldMapping.from_raw(
        status_field="workflow_status",
        lifecycle_map={"Closed": "completed"},
    )
    items = normalize_mapped_items(
        [
            {"id": "1", "title": "California office", "workflow_status": "", "state": "CA"},
            {"id": "2", "title": "Closed ticket", "workflow_status": "closed", "state": "open"},
        ],
        source_name="custom",
        item_kind="custom_item",
        mapping=mapping,
    )
    assert "status" not in items[0].metadata
    assert "lifecycle" not in items[0].metadata
    assert items[1].metadata["status"] == "closed"
    assert items[1].metadata["lifecycle"] == "completed"


def test_notion_and_custom_mcp_lifecycle_map_end_to_end_filtering(tmp_path: Path) -> None:
    now = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)  # 09:00 JST
    clock = _FixedClock(now)

    notion_connector = _StubConnector(
        {
            "response": {
                "successful": True,
                "data": {
                    "results": [
                        {
                            "id": "n-done",
                            "last_edited_time": "2026-12-20T10:00:00Z",
                            "created_time": "2026-12-19T10:00:00Z",
                            "properties": {
                                "Name": {"type": "title", "title": [{"plain_text": "Done KR"}]},
                                "Status": {"type": "status", "status": {"name": "완료"}},
                                "Due": {"type": "date", "date": {"start": "2026-12-21"}},
                            },
                        },
                        {
                            "id": "n-archived",
                            "archived": True,
                            "last_edited_time": "2026-12-20T10:00:00Z",
                            "created_time": "2026-12-19T10:00:00Z",
                            "properties": {
                                "Name": {"type": "title", "title": [{"plain_text": "Archived"}]},
                                "Status": {"type": "status", "status": {"name": "In Progress"}},
                                "Due": {"type": "date", "date": {"start": "2026-12-21"}},
                            },
                        },
                        {
                            "id": "n-active",
                            "last_edited_time": "2026-12-20T10:00:00Z",
                            "created_time": "2026-12-19T10:00:00Z",
                            "properties": {
                                "Name": {"type": "title", "title": [{"plain_text": "Active KR"}]},
                                "Status": {"type": "status", "status": {"name": "진행 중"}},
                                "Due": {"type": "date", "date": {"start": "2026-12-21"}},
                            },
                        },
                    ],
                    "has_more": False,
                },
            }
        }
    )
    mcp_port = _StubMcpPort(
        {
            "items": [
                {
                    "id": "gh-1",
                    "title": "Fixed bug",
                    "issue_state": "Closed",
                    "due": "2026-12-21",
                },
                {
                    "id": "gh-2",
                    "title": "Open bug",
                    "issue_state": "Open",
                    "due": "2026-12-21",
                },
            ]
        }
    )

    registry = SourceRegistry()
    notion_src = registry.build(
        {
            "type": "notion",
            "database_ids": ["12345678-1234-1234-1234-1234567890ab"],
            "status_property": "Status",
            "due_property": "Due",
            "lifecycle_map": {"완료": "completed", "in progress": "active"},
        },
        connector=notion_connector,
        clock=clock,
    )
    mcp_src = registry.build(
        {
            "type": "mcp",
            "name": "gh_issues",
            "server": "github",
            "tool": "list_issues",
            "items_path": "items",
            "due_field": "due",
            "status_field": "issue_state",
            "lifecycle_map": {"closed": "completed"},
        },
        mcp_port=mcp_port,
        clock=clock,
    )
    assert isinstance(notion_src, NotionSource)
    assert isinstance(mcp_src, GenericMcpSource)

    notion_items, err1 = notion_src.poll()
    mcp_items, err2 = mcp_src.poll()
    assert err1 is None and err2 is None
    n_by_id = {i.item_id: i for i in notion_items}
    assert n_by_id["n-done"].metadata["status"] == "완료"
    assert n_by_id["n-done"].metadata["lifecycle"] == "completed"
    # Archived takes precedence over lifecycle_map ("in progress": "active").
    assert n_by_id["n-archived"].metadata["lifecycle"] == "archived"
    # Unmapped non-archived Notion row omits lifecycle.
    assert "lifecycle" not in n_by_id["n-active"].metadata

    store = WaltzStore(tmp_path / "waltz.db")
    route = RouteConfig(
        route_id="work",
        session_key="discord:work",
        timezone="Asia/Tokyo",
        sources=("notion", "gh_issues"),
        settings={"triage_enabled": False},
    )
    kernel = WaltzKernel(
        store,
        sources_by_route={"work": [notion_src, mcp_src]},
        clock=clock,
    )
    kernel.bind_route(route, seed=True)

    ref_ctx = store.build_reference_context(
        "work",
        changed_items=[],
        now_utc=now,
        lookahead_hours=24,
        route_timezone="Asia/Tokyo",
    )
    assert {e["item_id"] for e in ref_ctx["upcoming_items"]} == {"n-active", "gh-2"}

    from waltz.kernel.briefing import build_daily_brief_context

    brief = build_daily_brief_context(
        store,
        route,
        now,
        polled_items=[*notion_items, *mcp_items],
        source_errors=[],
    )
    assert {e["item_id"] for e in brief["upcoming_events"]} == {"n-active", "gh-2"}
    assert brief["upcoming_events"][0]["status"] in {"진행 중", "Open"}
