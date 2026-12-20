"""Unit tests for waltz.sources.item_mapping."""

from __future__ import annotations

from typing import Any

from waltz.sources.item_mapping import (
    MAX_ID_LENGTH,
    MAX_PARTICIPANTS,
    MAX_SNIPPET_LENGTH,
    MAX_TITLE_LENGTH,
    FieldMapping,
    discover_items,
    extract_field_str,
    extract_field_value,
    extract_participants,
    lookup_dotted,
    normalize_mapped_items,
)


def test_field_mapping_from_raw_trims_and_applies_defaults() -> None:
    mapping = FieldMapping.from_raw(
        items_path="  data.issues  ",
        id_field="   ",
        title_field="",
        timestamp_field=" updated_at ",
        snippet_field=" body.text ",
        thread_field=" thread.id ",
        participants_field=" authors ",
        due_field=" due ",
    )
    assert mapping == FieldMapping(
        items_path="data.issues",
        id_field="id",
        title_field="title",
        timestamp_field="updated_at",
        snippet_field="body.text",
        thread_field="thread.id",
        participants_field="authors",
        due_field="due",
    )


def test_lookup_dotted_and_extract_field_helpers() -> None:
    record = {"a": {"b": {"c": 42}}, "nested": {"k": "v"}, "items": [1, 2], "none_val": None}
    assert lookup_dotted(record, "a.b.c") == (True, 42)
    assert lookup_dotted(record, "a.b.missing") == (False, None)
    assert extract_field_value(record, "") == (False, None)
    assert extract_field_value(record, "a.b.c") == (True, 42)
    assert extract_field_str(record, "a.b.c") == "42"
    assert extract_field_str(record, "nested") == ""
    assert extract_field_str(record, "items") == ""
    assert extract_field_str(record, "none_val") == ""


def test_extract_participants_deduplicates_and_caps() -> None:
    raw = {
        "people": [
            "Alice@Example.com",
            {"email": "alice@example.com"},
            {"name": "Bob"},
            {"login": "carol"},
            {"displayName": "Dave"},
            {"unknown": "skip"},
            123,
        ]
    }
    assert extract_participants(raw, "people") == ["Alice@Example.com", "Bob", "carol", "Dave"]
    assert extract_participants({"author": "solo@example.com"}, "author") == ["solo@example.com"]
    assert extract_participants({"author": {"name": "Solo"}}, "author") == ["Solo"]
    assert extract_participants({"author": 999}, "author") == []

    many = {"people": [f"user{i}@example.com" for i in range(MAX_PARTICIPANTS + 10)]}
    assert len(extract_participants(many, "people")) == MAX_PARTICIPANTS


def test_discover_items_explicit_path_and_auto_discovery() -> None:
    assert discover_items({"data": {"issues": [{"id": "1"}]}}, "data.issues") == (
        [{"id": "1"}],
        None,
    )
    items, err = discover_items({"data": {}}, "data.issues")
    assert items is None and err is not None and "not found" in err
    items, err = discover_items({"data": {"issues": "not-a-list"}}, "data.issues")
    assert items is None and err is not None and "not a list" in err

    assert discover_items([{"id": "1"}], "") == ([{"id": "1"}], None)
    assert discover_items({"data": [{"id": "2"}]}, "") == ([{"id": "2"}], None)
    assert discover_items({"data": {"messages": [{"id": "3"}]}}, "") == ([{"id": "3"}], None)
    assert discover_items({"results": [{"id": "4"}]}, "") == ([{"id": "4"}], None)

    items, err = discover_items({"other": 123}, "", source_label="custom_src")
    assert items is None and err is not None and "custom_src" in err


def test_normalize_mapped_items_fallbacks_bounds_and_stability() -> None:
    mapping = FieldMapping(
        id_field="meta.id",
        title_field="meta.title",
        snippet_field="body",
        thread_field="thread_id",
        participants_field="actors",
        due_field="due_at",
    )
    valid_record: dict[str, Any] = {
        "meta": {"id": "x" * (MAX_ID_LENGTH + 20)},
        "subject": "T" * (MAX_TITLE_LENGTH + 20),
        "updatedAt": "2026-12-20T00:00:00Z",
        "state": "open",
        "body": "S" * (MAX_SNIPPET_LENGTH + 20),
        "thread_id": "thr-1",
        "due_at": "2026-12-21T00:00:00Z",
        "actors": [{"name": "Alice"}],
    }
    raw_items: list[Any] = [
        "not-a-dict",
        {"meta": {"id": ""}},
        valid_record,
        {
            "meta": {"id": "id-only"},
        },
        {
            "meta": {"id": "truncated-third"},
        },
    ]

    result = normalize_mapped_items(
        raw_items,
        source_name="linear",
        item_kind="issue",
        mapping=mapping,
        max_items=2,
    )
    assert len(result) == 2

    first = result[0]
    assert first.source == "linear"
    assert first.kind == "issue"
    assert len(first.item_id) == MAX_ID_LENGTH
    assert len(first.metadata["title"]) == MAX_TITLE_LENGTH
    assert first.metadata["timestamp"] == "2026-12-20T00:00:00Z"
    assert first.metadata["status"] == "open"
    assert len(first.metadata["snippet"]) == MAX_SNIPPET_LENGTH
    assert first.metadata["thread_id"] == "thr-1"
    assert first.metadata["due_at"] == "2026-12-21T00:00:00Z"
    assert first.metadata["participants"] == ["Alice"]

    second = result[1]
    assert second.item_id == "id-only"
    assert second.metadata["title"] == "id-only"
    assert second.metadata["timestamp"] == ""
    assert "status" not in second.metadata

    # Changing non-stable fields (snippet/participants) preserves snapshot_hash.
    variant_raw: list[Any] = [
        {**valid_record, "body": "different snippet", "actors": [{"name": "Bob"}]}
    ]
    variant = normalize_mapped_items(
        variant_raw,
        source_name="linear",
        item_kind="issue",
        mapping=mapping,
    )[0]
    assert variant.snapshot_hash == first.snapshot_hash
