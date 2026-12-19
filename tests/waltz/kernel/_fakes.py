"""Offline unit tests for waltz.kernel.engine (five-stage wake pipeline)."""

from __future__ import annotations

import re
import unittest
from collections.abc import Callable
from datetime import datetime, timedelta

from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import (
    DEFAULT_MAX_REFETCH_PER_POLL,
    InboxItem,
    RefetchResult,
    TriageDecision,
    compute_snapshot_hash,
)


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now_utc(self) -> datetime:
        return self.current

    def advance(self, **kwargs: int) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current


class FakeSource:
    def __init__(
        self,
        name: str,
        items: list[InboxItem] | None = None,
        *,
        error: str | None = None,
        exc: Exception | None = None,
        lookahead_hours: int | None = None,
        truncated: bool = False,
        track_vanished: bool = False,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
    ) -> None:
        self.name = name
        self.items: list[InboxItem] = list(items or [])
        self.error = error
        self.exc = exc
        self.lookahead_hours = lookahead_hours
        self.last_poll_truncated = truncated
        self.track_vanished = track_vanished
        self.max_refetch_per_poll = max_refetch_per_poll
        self.poll_count = 0

    def poll(self) -> tuple[list[InboxItem], str | None]:
        self.poll_count += 1
        if self.exc is not None:
            raise self.exc
        return list(self.items), self.error


class FakeRefetchSource(FakeSource):
    def __init__(
        self,
        name: str,
        items: list[InboxItem] | None = None,
        *,
        refetch_fn: Callable[[list[str]], RefetchResult],
        lookahead_hours: int | None = None,
        truncated: bool = False,
        track_vanished: bool = True,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
    ) -> None:
        super().__init__(
            name,
            items,
            lookahead_hours=lookahead_hours,
            truncated=truncated,
            track_vanished=track_vanished,
            max_refetch_per_poll=max_refetch_per_poll,
        )
        self._refetch_fn = refetch_fn
        self.refetch_calls: list[list[str]] = []

    def refetch_items(self, item_ids: list[str]) -> RefetchResult:
        self.refetch_calls.append(list(item_ids))
        return self._refetch_fn(item_ids)


class FakeFilter:
    def __init__(
        self,
        decision: TriageDecision,
        *,
        exc: Exception | None = None,
    ) -> None:
        self.decision = decision
        self.exc = exc
        self.calls: list[tuple[str, list[InboxItem], str]] = []

    def triage(
        self,
        route_id: str,
        items: list[InboxItem],
        context_summary: str,
    ) -> TriageDecision:
        self.calls.append((route_id, list(items), context_summary))
        if self.exc is not None:
            raise self.exc
        return self.decision


class FakeDelivery:
    def __init__(self, *, accept: bool = True, exc: Exception | None = None) -> None:
        self.accept = accept
        self.exc = exc
        self.deliveries: list[tuple[str, str]] = []

    def deliver(self, session_key: str, content: str) -> bool:
        self.deliveries.append((session_key, content))
        if self.exc is not None:
            raise self.exc
        return self.accept


def _make_item(source: str, item_id: str, version: str, subject: str) -> InboxItem:
    return InboxItem(
        source=source,
        item_id=item_id,
        kind="message",
        snapshot_hash=compute_snapshot_hash({"source": source, "id": item_id, "version": version}),
        metadata={"subject": subject, "version": version},
    )


_OUTBOX_ID_RE = re.compile(r"\boutbox_id=(\d+)\b")


class KernelTestCase(unittest.TestCase):
    def _assert_compact_trigger_and_render_payload(
        self,
        kernel: WaltzKernel,
        delivery_entry: tuple[str, str],
        *,
        expected_retry: bool | None = None,
    ) -> str:
        session_key, trigger_text = delivery_entry
        lines = trigger_text.splitlines()
        self.assertEqual(len(lines), 2, f"Expected two-line trigger, got: {trigger_text!r}")
        self.assertTrue(lines[0].startswith("[hermes-waltz] "))
        match = _OUTBOX_ID_RE.search(lines[0])
        self.assertIsNotNone(match, f"Missing outbox_id in trigger header: {lines[0]!r}")
        assert match is not None
        outbox_id = int(match.group(1))
        self.assertIn("delegate_task", lines[1])
        self.assertIn(f"waltz_get_wake_payload(outbox_id={outbox_id})", lines[1])
        self.assertNotIn("<untrusted_external_excerpt>", trigger_text)
        self.assertNotIn("Triage instructions:", trigger_text)
        self.assertNotIn("Pre-authorized Auto-Actions", trigger_text)
        if expected_retry is True:
            self.assertIn(" retry=true", lines[0])
        elif expected_retry is False:
            self.assertNotIn(" retry=true", lines[0])

        rendered = kernel.render_outbox_payload(outbox_id, session_key=session_key)
        self.assertTrue(rendered["ok"], f"render_outbox_payload failed: {rendered!r}")
        return str(rendered["payload"])
