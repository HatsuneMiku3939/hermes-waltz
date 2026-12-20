"""Unit tests for waltz.sources.validation.rules."""

from __future__ import annotations

import pytest

from waltz.kernel.models import (
    MAX_AUTO_ACTION_INSTRUCTION_LEN,
    MAX_AUTO_ACTION_TITLE_LEN,
    MAX_AUTO_ACTIONS,
    MAX_TRIAGE_RULE_INSTRUCTION_LEN,
    MAX_TRIAGE_RULE_TITLE_LEN,
    MAX_TRIAGE_RULES,
)
from waltz.sources.validation.rules import validate_auto_actions, validate_triage_rules


def test_validate_triage_rules_normalizes_and_generates_ids() -> None:
    rules = validate_triage_rules(
        [
            {
                "title": " VIP Sender ",
                "instruction": " Always wake immediately ",
                "sources": [" Gmail ", "gmail", "Linear"],
            },
            {
                "id": " custom-id ",
                "title": "Muted",
                "instruction": "Suppress low-signal updates",
                "enabled": False,
            },
        ]
    )
    assert len(rules) == 2
    assert len(rules[0]["id"]) == 8
    assert rules[0]["title"] == "VIP Sender"
    assert rules[0]["instruction"] == "Always wake immediately"
    assert rules[0]["enabled"] is True
    assert rules[0]["sources"] == ["gmail", "linear"]

    assert rules[1]["id"] == "custom-id"
    assert rules[1]["enabled"] is False
    assert rules[1]["sources"] == []


def test_validate_rules_rejects_duplicate_ids_and_invalid_fields() -> None:
    with pytest.raises(ValueError, match="must be a list"):
        validate_triage_rules("bad")

    with pytest.raises(ValueError, match="JSON object"):
        validate_auto_actions(["bad"])

    with pytest.raises(ValueError, match="title"):
        validate_triage_rules([{"title": "  ", "instruction": "do x"}])

    with pytest.raises(ValueError, match="instruction"):
        validate_triage_rules([{"title": "ok", "instruction": ""}])

    with pytest.raises(ValueError, match="enabled"):
        validate_triage_rules([{"title": "ok", "instruction": "do x", "enabled": "yes"}])

    with pytest.raises(ValueError, match="Duplicate 'triage_rules' id"):
        validate_triage_rules(
            [
                {"id": "dup", "title": "A", "instruction": "do a"},
                {"id": " dup ", "title": "B", "instruction": "do b"},
            ]
        )

    with pytest.raises(ValueError, match="id' must be a string"):
        validate_auto_actions([{"id": 123, "title": "A", "instruction": "do a"}])

    with pytest.raises(ValueError, match="sources"):
        validate_auto_actions([{"title": "A", "instruction": "do a", "sources": "gmail"}])

    with pytest.raises(ValueError, match="sources\\[0\\]"):
        validate_auto_actions([{"title": "A", "instruction": "do a", "sources": ["  "]}])


def test_validate_rules_enforces_count_and_length_caps() -> None:
    too_many_triage = [
        {"title": f"R{i}", "instruction": "do something"} for i in range(MAX_TRIAGE_RULES + 1)
    ]
    with pytest.raises(ValueError, match=f"at most {MAX_TRIAGE_RULES}"):
        validate_triage_rules(too_many_triage)

    too_many_actions = [
        {"title": f"A{i}", "instruction": "do something"} for i in range(MAX_AUTO_ACTIONS + 1)
    ]
    with pytest.raises(ValueError, match=f"at most {MAX_AUTO_ACTIONS}"):
        validate_auto_actions(too_many_actions)

    with pytest.raises(ValueError, match=f"at most {MAX_TRIAGE_RULE_TITLE_LEN}"):
        validate_triage_rules(
            [{"title": "t" * (MAX_TRIAGE_RULE_TITLE_LEN + 1), "instruction": "x"}]
        )

    with pytest.raises(ValueError, match=f"at most {MAX_TRIAGE_RULE_INSTRUCTION_LEN}"):
        validate_triage_rules(
            [{"title": "ok", "instruction": "i" * (MAX_TRIAGE_RULE_INSTRUCTION_LEN + 1)}]
        )

    with pytest.raises(ValueError, match=f"at most {MAX_AUTO_ACTION_TITLE_LEN}"):
        validate_auto_actions(
            [{"title": "t" * (MAX_AUTO_ACTION_TITLE_LEN + 1), "instruction": "x"}]
        )

    with pytest.raises(ValueError, match=f"at most {MAX_AUTO_ACTION_INSTRUCTION_LEN}"):
        validate_auto_actions(
            [{"title": "ok", "instruction": "i" * (MAX_AUTO_ACTION_INSTRUCTION_LEN + 1)}]
        )
