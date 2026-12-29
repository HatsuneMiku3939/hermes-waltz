"""SQLite single-source-of-truth store facade for the Waltz Kernel."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

from waltz.kernel.store.followup_links import (
    bound_followup_metadata,
    build_followup_inbox_item_snapshot,
    resolve_followup_item_link,
)
from waltz.kernel.store.inbox import _InboxStoreMixin
from waltz.kernel.store.outbox import _OutboxStoreMixin
from waltz.kernel.store.reference_context import (
    ReferenceContextMixin,
    ReferenceContextSnapshot,
)
from waltz.kernel.store.routes import _RoutesStoreMixin
from waltz.kernel.store.runs import _RunsStoreMixin
from waltz.kernel.store.schema import (
    _SchemaStoreMixin,
    format_utc_timestamp,
    parse_utc_timestamp,
)
from waltz.kernel.store.timers import _TimersStoreMixin


class WaltzStore(
    _SchemaStoreMixin,
    _RoutesStoreMixin,
    _InboxStoreMixin,
    ReferenceContextMixin,
    _TimersStoreMixin,
    _OutboxStoreMixin,
    _RunsStoreMixin,
):
    """Thread-safe SQLite store backing the Waltz Kernel."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._initialize()

    def __enter__(self) -> WaltzStore:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()


__all__ = [
    "ReferenceContextSnapshot",
    "WaltzStore",
    "bound_followup_metadata",
    "build_followup_inbox_item_snapshot",
    "format_utc_timestamp",
    "parse_utc_timestamp",
    "resolve_followup_item_link",
]
