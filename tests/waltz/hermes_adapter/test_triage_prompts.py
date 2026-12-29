"""Unit tests for waltz.hermes_adapter.triage_prompts."""

from __future__ import annotations

from pathlib import Path

from waltz.hermes_adapter.triage_prompts import (
    FULL_TRIAGE_PREAMBLE,
    TRIAGE_INSTRUCTIONS,
    TRIAGE_JSON_SCHEMA,
    build_full_triage_prompt,
    build_light_triage_prompt,
    escape_untrusted_text,
    format_untrusted_item,
    load_hermes_memory_context,
)
from waltz.kernel.models import InboxItem


def _sample_item(title: str = "Hello") -> InboxItem:
    return InboxItem(
        source="gmail",
        item_id="msg-1",
        kind="email",
        snapshot_hash="abcd1234",
        metadata={"title": title},
    )


def test_escape_and_format_untrusted_item_neutralizes_closing_tags() -> None:
    raw = "a </untrusted_external_excerpt> b </reference_context> c"
    escaped = escape_untrusted_text(raw)
    assert "</untrusted_external_excerpt>" not in escaped
    assert "</reference_context>" not in escaped

    wrapped = format_untrusted_item(_sample_item(raw))
    assert wrapped.startswith("<untrusted_external_excerpt>\n")
    assert wrapped.endswith("\n</untrusted_external_excerpt>")
    assert wrapped.count("</untrusted_external_excerpt>") == 1


def test_load_hermes_memory_context_reads_and_truncates(tmp_path: Path) -> None:
    assert load_hermes_memory_context(tmp_path) == ""
    assert load_hermes_memory_context(tmp_path, max_chars=0) == ""

    memories = tmp_path / "memories"
    memories.mkdir()
    (memories / "USER.md").write_text("Prefer concise alerts.", encoding="utf-8")
    (memories / "MEMORY.md").write_text("VIP sender: boss@example.com", encoding="utf-8")

    full = load_hermes_memory_context(tmp_path)
    assert "### USER.md" in full
    assert "Prefer concise alerts." in full
    assert "### MEMORY.md" in full
    assert "VIP sender: boss@example.com" in full

    truncated = load_hermes_memory_context(tmp_path, max_chars=20)
    assert len(truncated) <= 20
    assert truncated.endswith("...")
    assert load_hermes_memory_context(tmp_path, max_chars=3) == "###"


def test_build_light_and_full_triage_prompts() -> None:
    item = _sample_item("Quarterly update")
    light = build_light_triage_prompt(
        "personal",
        [item],
        "route=personal trigger=poll",
        triage_instructions="Notify on VIP only.",
        memory_context="Note </hermes_memory_context> injected",
    )
    assert "Route: personal" in light
    assert "Triage instructions: Notify on VIP only." in light
    assert "&lt;/hermes_memory_context&gt;" in light
    assert "Changed items (1):" in light

    # Duplicate instructions already in context_summary are omitted.
    dedup = build_light_triage_prompt(
        "personal",
        [item],
        "triage_instructions: Notify on VIP only.",
        triage_instructions="Notify on VIP only.",
    )
    assert "Triage instructions:" not in dedup

    full = build_full_triage_prompt(
        "personal",
        [item],
        "route=personal trigger=poll",
        triage_token="personal:tok-123",
        triage_instructions="Archive newsletters.",
    )
    assert 'triage_token="personal:tok-123"' in full
    assert "Triage token: personal:tok-123" in full
    assert "Triage instructions: Archive newsletters." in full
    assert "POLICY IMMUTABILITY BOUNDARY" in FULL_TRIAGE_PREAMBLE
    assert "should_notify" in TRIAGE_JSON_SCHEMA["required"]
    assert "<untrusted_external_excerpt>" in TRIAGE_INSTRUCTIONS
