"""Source-scoped triage_rules and auto_actions validation."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from waltz.kernel.models import (
    MAX_AUTO_ACTION_INSTRUCTION_LEN,
    MAX_AUTO_ACTION_TITLE_LEN,
    MAX_AUTO_ACTIONS,
    MAX_TRIAGE_RULE_INSTRUCTION_LEN,
    MAX_TRIAGE_RULE_TITLE_LEN,
    MAX_TRIAGE_RULES,
)


def _validate_source_scoped_rules(
    raw: Any,
    *,
    field_name: str,
    item_label: str,
    max_items: int,
    max_title_len: int,
    max_instruction_len: int,
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ValueError(f"'{field_name}' must be a list of {item_label} objects.")
    if len(raw) > max_items:
        raise ValueError(f"'{field_name}' must contain at most {max_items} entries.")

    validated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ValueError(f"'{field_name}[{idx}]' must be a JSON object.")

        raw_title = entry.get("title")
        if not isinstance(raw_title, str) or not raw_title.strip():
            raise ValueError(f"'{field_name}[{idx}].title' must be a non-empty string.")
        title = raw_title.strip()
        if len(title) > max_title_len:
            raise ValueError(
                f"'{field_name}[{idx}].title' must be at most {max_title_len} characters."
            )

        raw_instruction = entry.get("instruction")
        if not isinstance(raw_instruction, str) or not raw_instruction.strip():
            raise ValueError(f"'{field_name}[{idx}].instruction' must be a non-empty string.")
        instruction = raw_instruction.strip()
        if len(instruction) > max_instruction_len:
            raise ValueError(
                f"'{field_name}[{idx}].instruction' must be at most "
                f"{max_instruction_len} characters."
            )

        if "enabled" in entry:
            raw_enabled = entry["enabled"]
            if not isinstance(raw_enabled, bool):
                raise ValueError(f"'{field_name}[{idx}].enabled' must be a boolean.")
            enabled = raw_enabled
        else:
            enabled = True

        raw_id = entry.get("id")
        if raw_id is None:
            rule_id = uuid4().hex[:8]
            while rule_id in seen_ids:
                rule_id = uuid4().hex[:8]
        elif isinstance(raw_id, str):
            stripped_id = raw_id.strip()
            if stripped_id:
                if stripped_id in seen_ids:
                    raise ValueError(f"Duplicate '{field_name}' id: {stripped_id!r}.")
                rule_id = stripped_id
            else:
                rule_id = uuid4().hex[:8]
                while rule_id in seen_ids:
                    rule_id = uuid4().hex[:8]
        else:
            raise ValueError(f"'{field_name}[{idx}].id' must be a string.")
        seen_ids.add(rule_id)

        raw_sources = entry.get("sources")
        rule_sources: list[str] = []
        if raw_sources is not None:
            if not isinstance(raw_sources, list):
                raise ValueError(
                    f"'{field_name}[{idx}].sources' must be a list of non-empty source names."
                )
            seen_sources: set[str] = set()
            for src_idx, src in enumerate(raw_sources):
                if not isinstance(src, str) or not src.strip():
                    raise ValueError(
                        f"'{field_name}[{idx}].sources[{src_idx}]' must be a non-empty string."
                    )
                src_norm = src.strip().lower()
                if src_norm not in seen_sources:
                    seen_sources.add(src_norm)
                    rule_sources.append(src_norm)

        validated.append(
            {
                "id": rule_id,
                "title": title,
                "enabled": enabled,
                "sources": rule_sources,
                "instruction": instruction,
            }
        )

    return validated


def validate_auto_actions(raw: Any) -> list[dict[str, Any]]:
    """Validate per-route auto_actions list (up to MAX_AUTO_ACTIONS rules)."""
    return _validate_source_scoped_rules(
        raw,
        field_name="auto_actions",
        item_label="auto-action",
        max_items=MAX_AUTO_ACTIONS,
        max_title_len=MAX_AUTO_ACTION_TITLE_LEN,
        max_instruction_len=MAX_AUTO_ACTION_INSTRUCTION_LEN,
    )


def validate_triage_rules(raw: Any) -> list[dict[str, Any]]:
    """Validate per-route triage_rules list (up to MAX_TRIAGE_RULES rules)."""
    return _validate_source_scoped_rules(
        raw,
        field_name="triage_rules",
        item_label="triage-rule",
        max_items=MAX_TRIAGE_RULES,
        max_title_len=MAX_TRIAGE_RULE_TITLE_LEN,
        max_instruction_len=MAX_TRIAGE_RULE_INSTRUCTION_LEN,
    )
