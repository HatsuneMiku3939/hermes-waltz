"""Shared secret redaction and bounded error sanitization for Hermes adapters."""

from __future__ import annotations

import re
from typing import Any

SECRET_TOKEN_RE = re.compile(
    r"(?i)(?:bearer\s+[A-Za-z0-9._\-~+/]+=*|"
    r"\b(?:sk-[A-Za-z0-9_\-]{12,}|AIza[A-Za-z0-9_\-]{12,}|"
    r"gh[pous]_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{12,}|"
    r"xox[baprs]-[A-Za-z0-9\-]{10,}))"
)


def sanitize_error_detail(
    detail: Any,
    *,
    max_chars: int = 300,
    keep_tail: bool = False,
) -> str:
    """Collapse an error message to a single line, redact obvious tokens, and cap length."""
    if max_chars <= 0:
        return ""
    collapsed = " ".join(str(detail or "").split())
    redacted = SECRET_TOKEN_RE.sub("[REDACTED]", collapsed)
    if len(redacted) <= max_chars:
        return redacted
    if max_chars <= 3:
        return redacted[-max_chars:] if keep_tail else redacted[:max_chars]
    if keep_tail:
        return "..." + redacted[-(max_chars - 3) :].lstrip()
    return redacted[: max_chars - 3].rstrip() + "..."
