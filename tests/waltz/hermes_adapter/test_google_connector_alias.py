"""Google account selection at the connector boundary, without live accounts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.waltz.hermes_adapter._fakes import StubPluginContext
from tests.waltz.sources._fakes import StubConnector
from waltz.hermes_adapter.plugin import WaltzPluginRuntime
from waltz.sources.gmail import GmailSource
from waltz.sources.googlecalendar import GoogleCalendarSource
from waltz.sources.googletasks import GoogleTasksSource
from waltz.sources.validation import apply_route_update


@pytest.mark.parametrize(
    ("source_cls", "item_id"),
    [(GmailSource, "message"), (GoogleCalendarSource, "event"), (GoogleTasksSource, "list/task")],
)
@pytest.mark.parametrize("alias", [None, "secondary"])
def test_refetch_uses_only_account_selector_from_list_params(source_cls, item_id, alias):
    connector = StubConnector()
    params = {} if alias is None else {"connector_alias": alias}
    source = source_cls(connector, extra_params={**params, "list_only": True})
    source.refetch_items([item_id])
    ((_, arguments, _),) = connector.calls
    assert "list_only" not in arguments
    assert {k: v for k, v in arguments.items() if k == "connector_alias"} == params


@pytest.mark.parametrize("source", ["gmail", "googlecalendar", "googletasks"])
@pytest.mark.parametrize("alias", ["secondary", "  secondary\t"])
def test_inline_account_survives_reopen_and_partial_rebind(
    tmp_path: Path, source: str, alias: str
) -> None:
    ctx = StubPluginContext(tmp_path)
    connector = StubConnector({"data": {"messages": [], "items": [], "tasks": []}})
    runtime = WaltzPluginRuntime(ctx, connector=connector)
    route = {"route_id": "inbox", "session_key": "local:test"}
    spec = {
        "type": source,
        "extra_params": {"connector_alias": alias},
        "track_vanished": False,
    }
    try:
        assert json.loads(runtime.handle_bind({**route, "sources": [spec]}))["ok"]
    finally:
        runtime.close()

    runtime = WaltzPluginRuntime(ctx, connector=connector)
    try:
        assert json.loads(runtime.handle_wake_now({"route_id": "inbox"}))["ok"]
        partial = {"type": source, "max_results": 5}
        assert json.loads(runtime.handle_bind({**route, "sources": [partial], "seed": True}))["ok"]
        assert [args.get("connector_alias") for _, args, _ in connector.calls] == ["secondary"] * 3
        stored = runtime.store.get_route("inbox")
        assert stored is not None
        saved = stored.settings["source_configs"][source]
        assert saved["track_vanished"] is False
        assert saved["extra_params"]["connector_alias"] == "secondary"
    finally:
        runtime.close()


@pytest.mark.parametrize("alias", [None, "", "  ", 42])
def test_invalid_explicit_alias_is_rejected_before_seed(tmp_path: Path, alias: object) -> None:
    connector = StubConnector()
    runtime = WaltzPluginRuntime(StubPluginContext(tmp_path), connector=connector)
    try:
        args = {
            "route_id": "inbox",
            "session_key": "local:test",
            "sources": [{"type": "gmail", "extra_params": {"connector_alias": alias}}],
        }
        assert "INVALID_SOURCE_CONFIG" in runtime.handle_bind(args)
        assert not connector.calls
        assert runtime.store.get_route("inbox") is None
    finally:
        runtime.close()


@pytest.mark.parametrize("override", [{"name": "second"}, {"extra_params": None}])
def test_rebind_cannot_drop_account(tmp_path: Path, override: dict) -> None:
    connector = StubConnector()
    runtime = WaltzPluginRuntime(StubPluginContext(tmp_path), connector=connector)
    route = {"route_id": "inbox", "session_key": "local:test", "seed": False}
    spec = {"type": "gmail", "extra_params": {"connector_alias": "work"}}
    try:
        assert json.loads(runtime.handle_bind({**route, "sources": [spec]}))["ok"]
        before = runtime.store.get_route("inbox")
        args = {**route, "sources": [{"type": "gmail", **override}], "seed": True}
        assert "INVALID_SOURCE_CONFIG" in runtime.handle_bind(args)
        assert not connector.calls
        assert runtime.store.get_route("inbox") == before
    finally:
        runtime.close()


@pytest.mark.parametrize(
    "replacement", [{}, {"gmail": {"extra_params": {"connector_alias": "other"}}}]
)
def test_route_update_cannot_retarget_previous_items(tmp_path: Path, replacement: dict) -> None:
    runtime = WaltzPluginRuntime(StubPluginContext(tmp_path), connector=StubConnector())
    try:
        spec = {"type": "gmail", "extra_params": {"connector_alias": "primary"}}
        args = {"route_id": "inbox", "session_key": "local:test", "sources": [spec], "seed": False}
        assert json.loads(runtime.handle_bind(args))["ok"]
        route = runtime.store.get_route("inbox")
        assert route is not None
        with pytest.raises(ValueError, match="connector_alias"):
            apply_route_update(route, {"source_configs": replacement}, ("gmail",))
        args["sources"] = [replacement.get("gmail", {"extra_params": None}) | {"type": "gmail"}]
        assert "INVALID_SOURCE_CONFIG" in runtime.handle_bind(args)
    finally:
        runtime.close()


@pytest.mark.parametrize(
    "other",
    [{"type": "gmail", "extra_params": {"connector_alias": "one"}}, {"type": "gmail"}, "gmail"],
)
def test_ambiguous_aliases_do_not_seed_the_last_account(tmp_path: Path, other: object) -> None:
    connector = StubConnector()
    runtime = WaltzPluginRuntime(StubPluginContext(tmp_path), connector=connector)
    try:
        sources = [other, {"type": "gmail", "extra_params": {"connector_alias": "two"}}]
        args = {"route_id": "inbox", "session_key": "local:test", "sources": sources}
        assert "INVALID_SOURCE_CONFIG" in runtime.handle_bind(args)
        assert not connector.calls
    finally:
        runtime.close()
