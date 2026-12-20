"""Unit tests for waltz.hermes_adapter.redaction."""

from __future__ import annotations

import pytest

from waltz.hermes_adapter.redaction import SECRET_TOKEN_RE, sanitize_error_detail


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig failed", "eyJhbGciOiJIUzI1NiJ9"),
        ("bearer abcdef123456== denied", "abcdef123456=="),
        ("key sk-proj_1234567890abcdef rejected", "sk-proj_1234567890abcdef"),
        ("google key AIzaSyD1234567890abcdef invalid", "AIzaSyD1234567890abcdef"),
        ("github token ghp_1234567890abcdef expired", "ghp_1234567890abcdef"),
        ("fine-grained github_pat_1234567890_abcdef revoked", "github_pat_1234567890_abcdef"),
        ("slack xoxb-1234567890-abcdef unauthorized", "xoxb-1234567890-abcdef"),
    ],
)
def test_sanitize_error_detail_redacts_secret_tokens(raw: str, secret: str) -> None:
    sanitized = sanitize_error_detail(raw)
    assert "[REDACTED]" in sanitized
    assert secret not in sanitized
    assert SECRET_TOKEN_RE.search(sanitized) is None


def test_sanitize_error_detail_preserves_benign_text_and_collapses_whitespace() -> None:
    raw = "  upstream timeout\n\twhile polling   gmail_inbox  (status 504)  "
    assert sanitize_error_detail(raw) == "upstream timeout while polling gmail_inbox (status 504)"


def test_sanitize_error_detail_handles_none_empty_and_non_string_inputs() -> None:
    assert sanitize_error_detail(None) == ""
    assert sanitize_error_detail("") == ""
    assert sanitize_error_detail(0) == ""
    assert sanitize_error_detail(RuntimeError("boom\nline2")) == "boom line2"


def test_sanitize_error_detail_truncation_and_keep_tail() -> None:
    text = "prefix middle suffix"
    assert sanitize_error_detail(text, max_chars=0) == ""
    assert sanitize_error_detail(text, max_chars=-5) == ""
    assert sanitize_error_detail(text, max_chars=3) == "pre"
    assert sanitize_error_detail(text, max_chars=3, keep_tail=True) == "fix"
    assert sanitize_error_detail(text, max_chars=10) == "prefix..."
    assert sanitize_error_detail(text, max_chars=10, keep_tail=True) == "...suffix"
