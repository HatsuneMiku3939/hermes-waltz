"""Deterministic, read-only Triage Sandbox preview and historical replay."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from waltz.kernel.formatting import UNTRUSTED_CLOSE, UNTRUSTED_OPEN
from waltz.kernel.models import (
    InboxItem,
    RouteConfig,
    TriageDecision,
    compute_snapshot_hash,
    resolve_triage_context_preset,
)
from waltz.kernel.payload import (
    PayloadSynthesisInput,
    compute_digest_hash,
    synthesize_payload,
    unpack_outbox_payload_data,
)
from waltz.kernel.store import WaltzStore, format_utc_timestamp
from waltz.kernel.triage import (
    REFERENCE_CLOSE,
    build_triage_context,
    filter_source_scoped_rules,
)

MAX_PREVIEW_ITEMS = 10
MAX_LIST_INBOX_LIMIT = 50
MAX_QUERY_CHARS = 200
ALLOWED_DRAFT_SETTINGS_KEYS: frozenset[str] = frozenset(
    {"triage_instructions", "triage_rules", "auto_actions", "triage_context_detail"}
)

_REPLAY_ITEM_STATUSES: frozenset[str] = frozenset({"changed", "remind_due"})
_TRANSIENT_REMINDER_KEYS: tuple[str, ...] = (
    "remind_before_triggered",
    "minutes_until_start",
)


@dataclass(frozen=True)
class TriagePreviewSnapshot:
    """Deterministic Stage 3 triage context and Stage 4 wake payload preview."""

    triage_context: str
    matched_triage_rules: list[dict[str, str]]
    matched_auto_actions: list[dict[str, str]]
    wake_payload_preview: str


@dataclass(frozen=True)
class TriagePreviewDiff:
    """Compact comparison between saved route settings and draft_settings."""

    triage_context_changed: bool
    wake_payload_changed: bool
    added_triage_rules: list[str]
    removed_triage_rules: list[str]
    added_auto_actions: list[str]
    removed_auto_actions: list[str]


@dataclass(frozen=True)
class ItemPreviewResult:
    """Per-item preview output with optional diff against saved settings."""

    item: InboxItem
    preview: TriagePreviewSnapshot
    diff: TriagePreviewDiff | None


def wrap_untrusted_text(text: str) -> str:
    """Wrap untrusted external text in <untrusted_external_excerpt> with tag escaping."""
    escaped = text.replace(UNTRUSTED_CLOSE, "&lt;/untrusted_external_excerpt&gt;").replace(
        REFERENCE_CLOSE, "&lt;/reference_context&gt;"
    )
    return f"{UNTRUSTED_OPEN}{escaped}{UNTRUSTED_CLOSE}"


def _extract_rule_summaries(rules: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Normalize matched rules into deterministic {id, title} summaries."""
    summaries: list[dict[str, str]] = []
    for rule in rules:
        rule_id = str(rule.get("id", "") or "").strip()
        title = str(rule.get("title", "") or "").strip()
        summaries.append({"id": rule_id, "title": title})
    return summaries


def _overlay_transient_reminder_fields(
    item: InboxItem,
    source_meta: Mapping[str, Any],
) -> InboxItem:
    """Overlay transient reminder keys from a trace or outbox snapshot onto an InboxItem."""
    overlay = {
        key: source_meta[key]
        for key in _TRANSIENT_REMINDER_KEYS
        if key in source_meta and source_meta[key] is not None
    }
    if not overlay:
        return item
    merged_metadata = dict(item.metadata)
    merged_metadata.update(overlay)
    return InboxItem(
        source=item.source,
        item_id=item.item_id,
        snapshot_hash=item.snapshot_hash,
        kind=item.kind,
        metadata=merged_metadata,
        revision=item.revision,
    )


def _item_from_trace_entry(
    store: WaltzStore,
    route_id: str,
    entry: Mapping[str, Any],
) -> InboxItem | None:
    """Resolve one trace['items'] entry into an InboxItem, preferring fresh DB metadata."""
    source = str(entry.get("source", "") or "").strip()
    item_id = str(entry.get("item_id", "") or "").strip()
    if not source or not item_id:
        return None
    stored = store.get_inbox_event(route_id, source, item_id)
    if stored is not None:
        return _overlay_transient_reminder_fields(stored, entry)

    metadata: dict[str, Any] = {}
    for key in (
        "title",
        "timestamp",
        "snippet",
        "remind_before_triggered",
        "minutes_until_start",
    ):
        val = entry.get(key)
        if val is not None and val != "":
            metadata[key] = val
    kind = str(entry.get("kind", "") or "item").strip() or "item"
    snapshot_hash = compute_snapshot_hash(
        {"source": source, "item_id": item_id, "kind": kind, "metadata": metadata}
    )
    return InboxItem(
        source=source,
        item_id=item_id,
        snapshot_hash=snapshot_hash,
        kind=kind,
        metadata=metadata,
    )


def resolve_run_replay_items(
    store: WaltzStore,
    route_id: str,
    run_id: int,
) -> list[InboxItem]:
    """Load changed or reminder-due InboxItems captured in a prior run.

    Raises KeyError if (route_id, run_id) does not exist.
    """
    detail = store.get_run_detail(route_id, run_id)
    if detail is None:
        raise KeyError(f"Run {run_id} not found for route '{route_id}'.")

    trace = detail.get("trace")
    if not isinstance(trace, dict):
        return []

    raw_items = trace.get("items")
    resolved: list[InboxItem] = []
    if isinstance(raw_items, list) and raw_items:
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            status = str(entry.get("status", "") or "").strip().lower()
            if status not in _REPLAY_ITEM_STATUSES:
                continue
            item = _item_from_trace_entry(store, route_id, entry)
            if item is not None:
                resolved.append(item)
        if resolved:
            return resolved

    delivery = trace.get("delivery")
    if isinstance(delivery, dict):
        outbox_id = delivery.get("outbox_id")
        if isinstance(outbox_id, int) and not isinstance(outbox_id, bool):
            outbox_row = store.get_outbox_by_id(outbox_id)
            if outbox_row is not None and outbox_row.route_id == route_id:
                changed_items, _, _, _, _ = unpack_outbox_payload_data(outbox_row.payload_data)
                for outbox_item in changed_items:
                    stored = store.get_inbox_event(
                        route_id, outbox_item.source, outbox_item.item_id
                    )
                    if stored is not None:
                        resolved.append(
                            _overlay_transient_reminder_fields(stored, outbox_item.metadata)
                        )
                    else:
                        resolved.append(outbox_item)
    return resolved


def build_synthetic_item(raw: Mapping[str, Any], index: int) -> InboxItem:
    """Validate and construct a synthetic InboxItem for sandbox preview."""
    if not isinstance(raw, Mapping):
        raise ValueError(f"synthetic_items[{index - 1}] must be an object.")
    raw_source = raw.get("source")
    if not isinstance(raw_source, str) or not raw_source.strip():
        raise ValueError(f"synthetic_items[{index - 1}].source must be a non-empty string.")
    source = raw_source.strip()

    raw_item_id = raw.get("item_id")
    if raw_item_id is None or (isinstance(raw_item_id, str) and not raw_item_id.strip()):
        item_id = f"sandbox-{index}"
    elif isinstance(raw_item_id, str):
        item_id = raw_item_id.strip()
    else:
        raise ValueError(f"synthetic_items[{index - 1}].item_id must be a string.")

    raw_kind = raw.get("kind")
    if raw_kind is None or (isinstance(raw_kind, str) and not raw_kind.strip()):
        kind = "item"
    elif isinstance(raw_kind, str):
        kind = raw_kind.strip()
    else:
        raise ValueError(f"synthetic_items[{index - 1}].kind must be a string.")

    raw_meta = raw.get("metadata")
    if raw_meta is None:
        metadata: dict[str, Any] = {}
    elif isinstance(raw_meta, Mapping):
        metadata = dict(raw_meta)
    else:
        raise ValueError(f"synthetic_items[{index - 1}].metadata must be an object.")

    for key in ("title", "snippet", "timestamp", "status"):
        val = raw.get(key)
        if val is not None:
            if not isinstance(val, str):
                raise ValueError(f"synthetic_items[{index - 1}].{key} must be a string.")
            metadata[key] = val

    snapshot_hash = compute_snapshot_hash(
        {"source": source, "item_id": item_id, "kind": kind, "metadata": metadata}
    )
    return InboxItem(
        source=source,
        item_id=item_id,
        snapshot_hash=snapshot_hash,
        kind=kind,
        metadata=metadata,
    )


def _build_item_snapshot(
    store: WaltzStore,
    route: RouteConfig,
    item: InboxItem,
    *,
    reference_context: dict[str, Any] | None,
    started_iso: str,
    digest_hash: str,
) -> TriagePreviewSnapshot:
    """Build deterministic Stage 3 triage_context and Stage 4 wake_payload_preview for one item."""
    changed_items = [item]
    present_sources = {item.source.strip().lower()} if item.source.strip() else set()
    matched_triage = filter_source_scoped_rules(
        route.settings.get("triage_rules", []),
        present_sources,
    )
    matched_actions = filter_source_scoped_rules(
        route.settings.get("auto_actions", []),
        present_sources,
    )
    triage_context = build_triage_context(
        route,
        "poll",
        changed_items,
        reference_context=reference_context,
    )
    hypothetical_decision = TriageDecision(
        should_notify=True,
        urgency="normal",
        reason="sandbox preview",
        brief_hint="",
        selected_item_ids=(item.item_id,),
    )
    spec = PayloadSynthesisInput(
        route=route,
        trigger="poll",
        started_iso=started_iso,
        changed_items=changed_items,
        due_timers=[],
        source_errors=[],
        triage_decision=hypothetical_decision,
        digest_hash=digest_hash,
        is_brief=False,
    )
    wake_payload, _summary = synthesize_payload(spec, store=store)
    return TriagePreviewSnapshot(
        triage_context=triage_context,
        matched_triage_rules=_extract_rule_summaries(matched_triage),
        matched_auto_actions=_extract_rule_summaries(matched_actions),
        wake_payload_preview=wake_payload,
    )


def _diff_rule_titles(
    before: Sequence[Mapping[str, str]],
    after: Sequence[Mapping[str, str]],
) -> tuple[list[str], list[str]]:
    """Return (added_titles, removed_titles) preserving order without duplicates."""
    before_set = {entry["title"] for entry in before if entry.get("title")}
    after_set = {entry["title"] for entry in after if entry.get("title")}
    added: list[str] = []
    for entry in after:
        title = entry.get("title", "")
        if title and title not in before_set and title not in added:
            added.append(title)
    removed: list[str] = []
    for entry in before:
        title = entry.get("title", "")
        if title and title not in after_set and title not in removed:
            removed.append(title)
    return added, removed


def preview_triage(
    store: WaltzStore,
    route: RouteConfig,
    items: Sequence[InboxItem],
    *,
    now_utc: datetime,
    draft_route: RouteConfig | None = None,
) -> list[ItemPreviewResult]:
    """Deterministically preview per-item triage context and wake payload with zero side effects."""
    if not items:
        raise ValueError("At least one item is required for triage preview.")
    if len(items) > MAX_PREVIEW_ITEMS:
        raise ValueError(
            f"Too many items for triage preview ({len(items)}); maximum is {MAX_PREVIEW_ITEMS}."
        )

    started_iso = format_utc_timestamp(now_utc)
    baseline_preset = resolve_triage_context_preset(route.settings.get("triage_context_detail"))
    baseline_snapshot = store.load_reference_context_snapshot(
        route.route_id,
        now_utc=now_utc,
        max_timers=baseline_preset.reference_max_timers,
        route_timezone=route.timezone,
        max_snippet_chars=baseline_preset.reference_snippet_chars,
    )
    draft_preset = (
        resolve_triage_context_preset(draft_route.settings.get("triage_context_detail"))
        if draft_route is not None
        else None
    )
    draft_ref_snapshot = (
        baseline_snapshot
        if draft_preset is None or draft_preset == baseline_preset
        else store.load_reference_context_snapshot(
            route.route_id,
            now_utc=now_utc,
            max_timers=draft_preset.reference_max_timers,
            route_timezone=route.timezone,
            max_snippet_chars=draft_preset.reference_snippet_chars,
        )
    )
    results: list[ItemPreviewResult] = []
    for item in items:
        reference_context = baseline_snapshot.assemble(
            changed_items=[item],
            max_upcoming=baseline_preset.reference_max_upcoming,
            max_related=baseline_preset.reference_max_related,
            max_timers=baseline_preset.reference_max_timers,
        )
        digest_hash = compute_digest_hash(
            route_id=route.route_id,
            changed_items=[item],
            due_timers=[],
            trigger="poll",
            effective_force_brief=False,
            local_date="",
        )
        baseline = _build_item_snapshot(
            store,
            route,
            item,
            reference_context=reference_context,
            started_iso=started_iso,
            digest_hash=digest_hash,
        )
        if draft_route is None or draft_preset is None:
            results.append(ItemPreviewResult(item=item, preview=baseline, diff=None))
            continue

        draft_reference_context = (
            reference_context
            if draft_preset == baseline_preset
            else draft_ref_snapshot.assemble(
                changed_items=[item],
                max_upcoming=draft_preset.reference_max_upcoming,
                max_related=draft_preset.reference_max_related,
                max_timers=draft_preset.reference_max_timers,
            )
        )
        draft_snapshot = _build_item_snapshot(
            store,
            draft_route,
            item,
            reference_context=draft_reference_context,
            started_iso=started_iso,
            digest_hash=digest_hash,
        )
        added_rules, removed_rules = _diff_rule_titles(
            baseline.matched_triage_rules,
            draft_snapshot.matched_triage_rules,
        )
        added_actions, removed_actions = _diff_rule_titles(
            baseline.matched_auto_actions,
            draft_snapshot.matched_auto_actions,
        )
        diff = TriagePreviewDiff(
            triage_context_changed=(baseline.triage_context != draft_snapshot.triage_context),
            wake_payload_changed=(
                baseline.wake_payload_preview != draft_snapshot.wake_payload_preview
            ),
            added_triage_rules=added_rules,
            removed_triage_rules=removed_rules,
            added_auto_actions=added_actions,
            removed_auto_actions=removed_actions,
        )
        results.append(ItemPreviewResult(item=item, preview=draft_snapshot, diff=diff))
    return results
