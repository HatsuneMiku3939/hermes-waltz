"""Hosted connector account selection (`connector_alias`) across all five built-in sources."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.waltz.hermes_adapter._fakes import StubPluginContext
from tests.waltz.sources._fakes import StubConnector
from waltz.hermes_adapter.plugin import WaltzPluginRuntime
from waltz.kernel.models import RouteConfig
from waltz.sources.gmail import GmailSource
from waltz.sources.googlecalendar import GoogleCalendarSource
from waltz.sources.googletasks import GoogleTasksSource
from waltz.sources.linear import (
    LINEAR_GET_CURRENT_USER_TOOL,
    LINEAR_LIST_ISSUES_TOOL,
    LinearSource,
)
from waltz.sources.notion import NOTION_QUERY_DATABASE_TOOL, NotionSource
from waltz.sources.validation import apply_route_update

_NOTION_DB_1 = "260beeb0-57b4-80df-acc9-c3620f730dee"
_NOTION_DB_2 = "371cffc1-68c5-91ef-bdd0-d47310841eff"


def _make_source(
    source_cls: type[Any],
    connector: StubConnector,
    *,
    connector_alias: str | None = None,
    extra_params: dict[str, Any] | None = None,
) -> Any:
    if source_cls is NotionSource:
        return NotionSource(
            connector,
            database_ids=[_NOTION_DB_1],
            connector_alias=connector_alias,
            extra_params=extra_params,
        )
    return source_cls(
        connector,
        connector_alias=connector_alias,
        extra_params=extra_params,
    )


def _bind_spec(source: str, **overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {"type": source}
    if source == "notion":
        spec["database_ids"] = [_NOTION_DB_1]
    spec.update(overrides)
    return spec


class _MultiResponseConnector:
    """Fake ConnectorPort returning tool-specific or sequential payloads."""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    def call_readonly(
        self, tool_name: str, arguments: dict[str, Any], call_id: str
    ) -> dict[str, Any]:
        self.calls.append((tool_name, dict(arguments), call_id))
        return dict(self._handler(tool_name, arguments, len(self.calls)))


@pytest.mark.parametrize(
    ("source_cls", "item_id"),
    [
        (GmailSource, "message"),
        (GoogleCalendarSource, "event"),
        (GoogleTasksSource, "list/task"),
        (LinearSource, "issue-1"),
        (NotionSource, "page-1"),
    ],
)
@pytest.mark.parametrize("alias", [None, "secondary"])
def test_refetch_forwards_only_top_level_connector_alias(
    source_cls: type[Any], item_id: str, alias: str | None
) -> None:
    connector = StubConnector()
    source = _make_source(
        source_cls,
        connector,
        connector_alias=alias,
        extra_params={"list_only": True, "connector_alias": "shadow"},
    )
    source.refetch_items([item_id])
    ((_, arguments, _),) = connector.calls
    assert "list_only" not in arguments
    expected = "secondary" if alias is not None else "shadow"
    assert arguments.get("connector_alias") == expected


@pytest.mark.parametrize(
    ("source_cls", "item_id"),
    [
        (GmailSource, "message"),
        (GoogleCalendarSource, "event"),
        (GoogleTasksSource, "list/task"),
        (LinearSource, "issue-1"),
        (NotionSource, "page-1"),
    ],
)
def test_refetch_omits_connector_alias_when_unset(source_cls: type[Any], item_id: str) -> None:
    connector = StubConnector()
    source = _make_source(source_cls, connector, extra_params={"list_only": True})
    source.refetch_items([item_id])
    ((_, arguments, _),) = connector.calls
    assert "list_only" not in arguments
    assert "connector_alias" not in arguments


def test_linear_get_current_user_forwards_only_connector_alias_and_caches() -> None:
    def _handler(tool_name: str, _args: dict[str, Any], _idx: int) -> dict[str, Any]:
        if tool_name == LINEAR_GET_CURRENT_USER_TOOL:
            return {"data": {"user": {"id": "user-uuid-1"}}}
        return {"data": {"issues": [], "pageInfo": {"hasNextPage": False}}}

    connector = _MultiResponseConnector(_handler)
    source = LinearSource(
        connector,
        assignee_id="me",
        connector_alias="  work-linear ",
        extra_params={"list_only": True, "connector_alias": "shadow"},
    )
    items1, err1 = source.poll()
    items2, err2 = source.poll()
    assert err1 is None and err2 is None
    assert items1 == [] and items2 == []

    user_calls = [args for tool, args, _ in connector.calls if tool == LINEAR_GET_CURRENT_USER_TOOL]
    issue_calls = [args for tool, args, _ in connector.calls if tool == LINEAR_LIST_ISSUES_TOOL]
    assert user_calls == [{"connector_alias": "work-linear"}]
    assert len(issue_calls) == 2
    assert all(call["connector_alias"] == "work-linear" for call in issue_calls)
    assert all(call["list_only"] is True for call in issue_calls)


@pytest.mark.parametrize("assignee_id", ["", "explicit-user-uuid"])
def test_linear_non_me_skips_get_current_user_and_forwards_alias(assignee_id: str) -> None:
    connector = StubConnector({"data": {"issues": [], "pageInfo": {"hasNextPage": False}}})
    source = LinearSource(connector, assignee_id=assignee_id, connector_alias="work-linear")
    items, err = source.poll()
    assert err is None
    assert items == []
    assert [tool for tool, _, _ in connector.calls] == [LINEAR_LIST_ISSUES_TOOL]
    assert connector.calls[0][1]["connector_alias"] == "work-linear"


def test_notion_multi_db_and_multi_page_poll_forwards_connector_alias() -> None:
    def _handler(_tool: str, args: dict[str, Any], _idx: int) -> dict[str, Any]:
        if args["database_id"] == _NOTION_DB_1 and "start_cursor" not in args:
            return {
                "data": {
                    "results": [{"id": "p1", "properties": {}}],
                    "has_more": True,
                    "next_cursor": "cur-2",
                }
            }
        return {"data": {"results": [], "has_more": False}}

    connector = _MultiResponseConnector(_handler)
    source = NotionSource(
        connector,
        database_ids=[_NOTION_DB_1, _NOTION_DB_2],
        connector_alias="work-notion",
        extra_params={"connector_alias": "shadow"},
    )
    items, err = source.poll()
    assert err is None
    assert len(items) == 1
    assert [tool for tool, _, _ in connector.calls] == [NOTION_QUERY_DATABASE_TOOL] * 3
    assert [args["connector_alias"] for _, args, _ in connector.calls] == ["work-notion"] * 3


@pytest.mark.parametrize("source", ["gmail", "googlecalendar", "googletasks", "linear", "notion"])
@pytest.mark.parametrize("alias", ["secondary", "  secondary\t"])
def test_top_level_alias_survives_reopen_and_partial_rebind(
    tmp_path: Path, source: str, alias: str
) -> None:
    ctx = StubPluginContext(tmp_path)
    connector = StubConnector(
        {
            "data": {
                "messages": [],
                "items": [],
                "tasks": [],
                "issues": [],
                "results": [],
                "user": {"id": "u-1"},
                "pageInfo": {"hasNextPage": False},
                "has_more": False,
            }
        }
    )
    runtime = WaltzPluginRuntime(ctx, connector=connector)
    route = {"route_id": "inbox", "session_key": "local:test"}
    spec = _bind_spec(source, connector_alias=alias, track_vanished=False)
    try:
        assert json.loads(runtime.handle_bind({**route, "sources": [spec]}))["ok"]
    finally:
        runtime.close()

    runtime = WaltzPluginRuntime(ctx, connector=connector)
    try:
        assert json.loads(runtime.handle_wake_now({"route_id": "inbox"}))["ok"]
        partial = {"type": source, "max_results": 5}
        assert json.loads(runtime.handle_bind({**route, "sources": [partial], "seed": True}))["ok"]
        assert connector.calls
        assert all(args.get("connector_alias") == "secondary" for _, args, _ in connector.calls)
        stored = runtime.store.get_route("inbox")
        assert stored is not None
        saved = stored.settings["source_configs"][source]
        assert saved["track_vanished"] is False
        assert saved["connector_alias"] == "secondary"
        assert "connector_alias" not in (saved.get("extra_params") or {})
    finally:
        runtime.close()


def test_legacy_extra_params_alias_is_promoted_and_conflicts_rejected(tmp_path: Path) -> None:
    connector = StubConnector({"data": {"messages": []}})
    runtime = WaltzPluginRuntime(StubPluginContext(tmp_path), connector=connector)
    route = {"route_id": "inbox", "session_key": "local:test", "seed": False}
    try:
        conflict_spec = {
            "type": "gmail",
            "connector_alias": "work",
            "extra_params": {"connector_alias": "other"},
        }
        res_conflict = json.loads(runtime.handle_bind({**route, "sources": [conflict_spec]}))
        assert not res_conflict["ok"]
        assert "conflicting connector_alias" in res_conflict["message"]

        matching_spec = {
            "type": "gmail",
            "connector_alias": "work",
            "extra_params": {"connector_alias": " work ", "includeSpamTrash": True},
        }
        assert json.loads(runtime.handle_bind({**route, "sources": [matching_spec]}))["ok"]
        stored_matching = runtime.store.get_route("inbox")
        assert stored_matching is not None
        saved_matching = stored_matching.settings["source_configs"]["gmail"]
        assert saved_matching["connector_alias"] == "work"
        assert saved_matching["extra_params"] == {"includeSpamTrash": True}

        legacy_spec = {
            "type": "googlecalendar",
            "extra_params": {"connector_alias": " work ", "q": "standup"},
        }
        assert json.loads(runtime.handle_bind({**route, "sources": [legacy_spec]}))["ok"]
        stored = runtime.store.get_route("inbox")
        assert stored is not None
        saved = stored.settings["source_configs"]["googlecalendar"]
        assert saved["connector_alias"] == "work"
        assert saved["extra_params"] == {"q": "standup"}
    finally:
        runtime.close()


def test_legacy_persisted_sqlite_route_restores_and_blocks_cross_format_mutation(
    tmp_path: Path,
) -> None:
    ctx = StubPluginContext(tmp_path)
    connector = StubConnector({"data": {"messages": []}})
    runtime = WaltzPluginRuntime(ctx, connector=connector)
    try:
        legacy_route = RouteConfig(
            route_id="legacy",
            session_key="local:test",
            sources=("gmail",),
            settings={"source_configs": {"gmail": {"extra_params": {"connector_alias": "work"}}}},
        )
        runtime.store.upsert_route(legacy_route, "2026-12-30T00:00:00Z")
    finally:
        runtime.close()

    runtime = WaltzPluginRuntime(ctx, connector=connector)
    try:
        assert json.loads(runtime.handle_wake_now({"route_id": "legacy"}))["ok"]
        assert [args.get("connector_alias") for _, args, _ in connector.calls] == ["work"]

        # Cross-format mutation via waltz_configure should fail with "use a new route",
        # not a single-payload conflict error.
        cfg_res = json.loads(
            runtime.handle_configure(
                {
                    "route_id": "legacy",
                    "source_configs": {"gmail": {"connector_alias": "other"}},
                }
            )
        )
        assert not cfg_res["ok"]
        assert "use a new route" in cfg_res["message"]

        # Clearing extra_params on an un-migrated legacy route attempts to drop the pinned alias.
        clear_res = json.loads(
            runtime.handle_bind(
                {
                    "route_id": "legacy",
                    "session_key": "local:test",
                    "sources": [{"type": "gmail", "extra_params": None}],
                    "seed": False,
                }
            )
        )
        assert not clear_res["ok"]
        assert "use a new route" in clear_res["message"]
    finally:
        runtime.close()


@pytest.mark.parametrize("alias", [None, "", "  ", 42])
@pytest.mark.parametrize("as_legacy", [False, True])
def test_invalid_explicit_alias_is_rejected_before_seed(
    tmp_path: Path, alias: object, as_legacy: bool
) -> None:
    connector = StubConnector()
    runtime = WaltzPluginRuntime(StubPluginContext(tmp_path), connector=connector)
    try:
        spec: dict[str, Any] = (
            {"type": "gmail", "extra_params": {"connector_alias": alias}}
            if as_legacy
            else {"type": "gmail", "connector_alias": alias}
        )
        args = {"route_id": "inbox", "session_key": "local:test", "sources": [spec]}
        assert "INVALID_SOURCE_CONFIG" in runtime.handle_bind(args)
        assert not connector.calls
        assert runtime.store.get_route("inbox") is None
    finally:
        runtime.close()


def test_top_level_pinned_route_blocks_clearing_alias_but_allows_clearing_extra_params(
    tmp_path: Path,
) -> None:
    connector = StubConnector({"data": {"messages": []}})
    runtime = WaltzPluginRuntime(StubPluginContext(tmp_path), connector=connector)
    route = {"route_id": "inbox", "session_key": "local:test", "seed": False}
    spec = {
        "type": "gmail",
        "connector_alias": "work",
        "extra_params": {"includeSpamTrash": True},
    }
    try:
        assert json.loads(runtime.handle_bind({**route, "sources": [spec]}))["ok"]
        before = runtime.store.get_route("inbox")

        for bad_override in [
            {"name": "second"},
            {"connector_alias": None},
            {"connector_alias": ""},
        ]:
            bad_args = {**route, "sources": [{"type": "gmail", **bad_override}], "seed": True}
            assert "INVALID_SOURCE_CONFIG" in runtime.handle_bind(bad_args)
        assert not connector.calls
        assert runtime.store.get_route("inbox") == before

        clear_extra = {**route, "sources": [{"type": "gmail", "extra_params": None}]}
        assert json.loads(runtime.handle_bind(clear_extra))["ok"]
        after = runtime.store.get_route("inbox")
        assert after is not None
        assert after.settings["source_configs"]["gmail"]["connector_alias"] == "work"
        assert after.settings["source_configs"]["gmail"]["extra_params"] == {}
    finally:
        runtime.close()


def test_waltz_configure_pins_first_time_and_rejects_changes(tmp_path: Path) -> None:
    connector = StubConnector({"data": {"issues": [], "pageInfo": {"hasNextPage": False}}})
    runtime = WaltzPluginRuntime(StubPluginContext(tmp_path), connector=connector)
    try:
        bind_res = json.loads(
            runtime.handle_bind(
                {
                    "route_id": "eng",
                    "session_key": "local:test",
                    "sources": ["linear"],
                    "seed": False,
                }
            )
        )
        assert bind_res["ok"]

        pin_res = json.loads(
            runtime.handle_configure(
                {
                    "route_id": "eng",
                    "source_configs": {"linear": {"connector_alias": " work-linear "}},
                }
            )
        )
        assert pin_res["ok"]
        stored = runtime.store.get_route("eng")
        assert stored is not None
        assert stored.settings["source_configs"]["linear"]["connector_alias"] == "work-linear"

        for bad_cfg, expected_msg in [
            ({"linear": {"connector_alias": "other"}}, "use a new route"),
            ({"linear": {"extra_params": {"connector_alias": "other"}}}, "use a new route"),
            ({"linear": {"connector_alias": None}}, "non-empty string"),
        ]:
            res = json.loads(
                runtime.handle_configure({"route_id": "eng", "source_configs": bad_cfg})
            )
            assert not res["ok"]
            assert expected_msg in res["message"]
    finally:
        runtime.close()


@pytest.mark.parametrize("source", ["gmail", "googlecalendar", "googletasks", "linear", "notion"])
@pytest.mark.parametrize(
    "replacement_kind",
    ["empty", "other_top", "other_legacy"],
)
def test_apply_route_update_cannot_retarget_pinned_alias(
    tmp_path: Path, source: str, replacement_kind: str
) -> None:
    runtime = WaltzPluginRuntime(StubPluginContext(tmp_path), connector=StubConnector())
    try:
        spec = _bind_spec(source, connector_alias="primary")
        args = {"route_id": "inbox", "session_key": "local:test", "sources": [spec], "seed": False}
        assert json.loads(runtime.handle_bind(args))["ok"]
        route = runtime.store.get_route("inbox")
        assert route is not None

        if replacement_kind == "empty":
            replacement: dict[str, Any] = {}
        elif replacement_kind == "other_top":
            cfg = {"connector_alias": "other"}
            if source == "notion":
                cfg["database_ids"] = [_NOTION_DB_1]  # type: ignore[assignment]
            replacement = {source: cfg}
        else:
            cfg = {"extra_params": {"connector_alias": "other"}}  # type: ignore[dict-item]
            if source == "notion":
                cfg["database_ids"] = [_NOTION_DB_1]  # type: ignore[assignment]
            replacement = {source: cfg}

        with pytest.raises(ValueError, match="connector_alias"):
            apply_route_update(route, {"source_configs": replacement}, (source,))
    finally:
        runtime.close()


@pytest.mark.parametrize(
    "other",
    [{"type": "linear", "connector_alias": "one"}, {"type": "linear"}, "linear"],
)
def test_ambiguous_aliases_do_not_seed_the_last_account(tmp_path: Path, other: object) -> None:
    connector = StubConnector()
    runtime = WaltzPluginRuntime(StubPluginContext(tmp_path), connector=connector)
    try:
        sources = [other, {"type": "linear", "connector_alias": "two"}]
        args = {"route_id": "inbox", "session_key": "local:test", "sources": sources}
        assert "INVALID_SOURCE_CONFIG" in runtime.handle_bind(args)
        assert not connector.calls
    finally:
        runtime.close()
