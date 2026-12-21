"""Unit tests for waltz.sources.connector_helpers."""

from __future__ import annotations

from tests.waltz.sources._fakes import StubConnector
from waltz.kernel.models import InboxItem
from waltz.sources.connector_helpers import (
    extract_data_envelope,
    poll_paginated_connector,
    refetch_connector_items,
    unwrap_single_item_envelope,
)
from waltz.sources.gmail import GMAIL_FETCH_EMAILS_TOOL, GMAIL_FETCH_MESSAGE_TOOL


def _make_item(raw: dict[str, object]) -> InboxItem | None:
    item_id = str(raw.get("id") or raw.get("messageId") or "").strip()
    if not item_id:
        return None
    return InboxItem(source="test", item_id=item_id, kind="item", snapshot_hash=item_id)


def test_extract_data_envelope_unwraps_precedence_falsy_and_fallback() -> None:
    assert extract_data_envelope(None) is None
    assert extract_data_envelope("not-a-dict") is None
    assert extract_data_envelope(["list"]) is None
    assert extract_data_envelope({"response": {"data": {"inner": 1}}, "data": {"outer": 2}}) == {
        "inner": 1
    }
    assert extract_data_envelope({"data": None}) is None
    assert extract_data_envelope({"response": {"data": []}, "data": {"outer": 2}}) == []
    assert extract_data_envelope({"response": {"data": None}, "data": {"outer": 2}}) is None
    assert extract_data_envelope({"response": {"other": 1}, "data": {"outer": 2}}) == {"outer": 2}
    assert extract_data_envelope({"results": [1, 2]}) == {"results": [1, 2]}


def test_unwrap_single_item_envelope_handles_nested_and_missing_ids() -> None:
    assert unwrap_single_item_envelope("not-a-dict", envelope_key="message") is None
    assert unwrap_single_item_envelope({"response": {"data": {}}}, envelope_key="message") is None
    assert unwrap_single_item_envelope(
        {"response": {"data": {"message": {"id": "m1"}}}},
        envelope_key="message",
        id_keys=("messageId", "id"),
    ) == {"id": "m1"}
    assert unwrap_single_item_envelope(
        {"data": {"event": {"id": "e1"}}},
        envelope_key="event",
        id_keys=("id",),
    ) == {"id": "e1"}


def test_poll_paginated_connector_rejects_disallowed_tool_and_detects_cycles() -> None:
    conn = StubConnector()
    items, err, truncated = poll_paginated_connector(
        connector=conn,
        tool="connectors__gmail__SEND_EMAIL",
        base_arguments={},
        call_id_prefix="test",
        page_token_param="page_token",
        items_key="messages",
        extract_raw_id=lambda raw: str(raw.get("id") or ""),
        normalize_raw=_make_item,
        max_pages=3,
        effective_cap=10,
        now_ts=100,
    )
    assert items == []
    assert err is not None and "POLICY_DENIED" in err
    assert truncated is False
    assert conn.calls == []

    cycle_conn = StubConnector(
        responses=[
            {"response": {"data": {"messages": [{"id": "1"}], "nextPageToken": "t1"}}},
            {"response": {"data": {"messages": [{"id": "2"}], "nextPageToken": "t1"}}},
        ]
    )
    items, err, truncated = poll_paginated_connector(
        connector=cycle_conn,
        tool=GMAIL_FETCH_EMAILS_TOOL,
        base_arguments={},
        call_id_prefix="test",
        page_token_param="page_token",
        items_key="messages",
        extract_raw_id=lambda raw: str(raw.get("id") or ""),
        normalize_raw=_make_item,
        max_pages=5,
        effective_cap=10,
        now_ts=100,
    )
    assert err is None
    assert [i.item_id for i in items] == ["1", "2"]
    assert truncated is False


def test_refetch_connector_items_enforces_allowlist_and_classifies_errors() -> None:
    conn = StubConnector()
    denied = refetch_connector_items(
        connector=conn,
        tool="connectors__gmail__DELETE_MESSAGE",
        item_ids=["a", "a"],
        call_id_prefix="test",
        build_arguments=lambda iid: {"id": iid},
        extract_single=lambda resp: unwrap_single_item_envelope(resp, envelope_key="message"),
        normalize_raw=_make_item,
        missing_payload_error="MISSING",
        now_ts=100,
    )
    assert denied.failed_ids == ["a"]
    assert denied.error is not None
    assert conn.calls == []

    mixed_conn = StubConnector(
        responses=[
            {"response": {"data": {"message": {"id": "ok-1"}}}},
            RuntimeError("404 not found"),
            RuntimeError("503 timeout"),
            {"response": {"data": {"empty": True}}},
        ]
    )
    res = refetch_connector_items(
        connector=mixed_conn,
        tool=GMAIL_FETCH_MESSAGE_TOOL,
        item_ids=[" ok-1 ", "ok-1", "del-1", "err-1", "bad-1"],
        call_id_prefix="test",
        build_arguments=lambda iid: {"id": iid},
        extract_single=lambda resp: unwrap_single_item_envelope(
            resp, envelope_key="message", id_keys=("messageId", "id")
        ),
        normalize_raw=_make_item,
        missing_payload_error="MISSING_PAYLOAD",
        now_ts=100,
    )
    assert [i.item_id for i in res.items] == ["ok-1"]
    assert res.deleted_ids == ["del-1"]
    assert res.failed_ids == ["err-1", "bad-1"]
    assert res.error == "MISSING_PAYLOAD"


def test_refetch_connector_items_supports_deleted_response_and_item_hooks() -> None:
    conn = StubConnector(
        responses=[
            {"response": {"data": {"issue": None}}},
            {"response": {"data": {"message": {"id": "m-del", "deleted": True}}}},
            {"response": {"data": {"message": {"id": "m-live"}}}},
        ]
    )
    res = refetch_connector_items(
        connector=conn,
        tool=GMAIL_FETCH_MESSAGE_TOOL,
        item_ids=["null-resp", "tombstone", "live"],
        call_id_prefix="test",
        build_arguments=lambda iid: {"id": iid},
        extract_single=lambda resp: unwrap_single_item_envelope(resp, envelope_key="message"),
        normalize_raw=_make_item,
        missing_payload_error="MISSING",
        now_ts=100,
        is_deleted_response=lambda resp: (
            isinstance(resp, dict)
            and isinstance(resp.get("response"), dict)
            and isinstance(resp["response"].get("data"), dict)
            and "issue" in resp["response"]["data"]
            and resp["response"]["data"]["issue"] is None
        ),
        is_deleted_item=lambda raw: raw.get("deleted") is True,
    )
    assert res.deleted_ids == ["null-resp", "tombstone"]
    assert [i.item_id for i in res.items] == ["m-live"]
    assert res.failed_ids == []
    assert res.error is None
