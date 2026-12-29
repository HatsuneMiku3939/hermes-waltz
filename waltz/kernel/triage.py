"""Stage 3 triage context composition, source-scoped rule filtering, and FilterPort dispatch."""

from __future__ import annotations

import inspect
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from waltz.kernel.formatting import UNTRUSTED_CLOSE, sanitize_single_line
from waltz.kernel.ingestion import IngestStageResult
from waltz.kernel.lifecycle import is_item_inactive
from waltz.kernel.models import (
    DEFAULT_TRIAGE_MODE,
    DEFAULT_TRIAGE_TIMEOUT_SEC,
    InboxItem,
    RouteConfig,
    TriageDecision,
    normalize_remind_before_map,
)
from waltz.kernel.ports import FilterPort
from waltz.kernel.schedule import extract_remind_before_target
from waltz.kernel.store import WaltzStore
from waltz.kernel.wake_trace import build_triage_ran_trace

REFERENCE_OPEN = "<reference_context>"
REFERENCE_CLOSE = "</reference_context>"
_MAX_REFERENCE_CONTEXT_CHARS = 2000
_MAX_TRIAGE_AUTO_ACTION_INSTRUCTION_CHARS = 200
_MAX_TRIAGE_AUTO_ACTIONS_CONTEXT_CHARS = 2000


def _format_reference_context(
    ref_ctx: dict[str, Any],
    *,
    max_chars: int = _MAX_REFERENCE_CONTEXT_CHARS,
) -> str:
    """Serialize non-empty reference_context into a bounded, tag-escaped XML block."""
    payload: dict[str, Any] = {}
    for key in ("upcoming_items", "related_items", "pending_timers"):
        entries = ref_ctx.get(key)
        if isinstance(entries, list) and entries:
            payload[key] = entries
    if not payload:
        return ""

    raw_body = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    safe_body = raw_body.replace(REFERENCE_CLOSE, "&lt;/reference_context&gt;").replace(
        UNTRUSTED_CLOSE, "&lt;/untrusted_external_excerpt&gt;"
    )
    overhead = len(REFERENCE_OPEN) + len(REFERENCE_CLOSE) + 2
    inner_cap = max(0, max_chars - overhead)
    if len(safe_body) > inner_cap:
        safe_body = (
            safe_body[: inner_cap - 3].rstrip() + "..." if inner_cap > 3 else safe_body[:inner_cap]
        )
    return f"{REFERENCE_OPEN}\n{safe_body}\n{REFERENCE_CLOSE}"


def filter_source_scoped_rules(
    raw_rules: Any,
    present_sources: set[str],
) -> list[dict[str, Any]]:
    """Return enabled rules whose optional sources filter is empty or intersects present_sources."""
    matched: list[dict[str, Any]] = []
    for entry in raw_rules if isinstance(raw_rules, list) else []:
        if not (
            isinstance(entry, dict)
            and entry.get("enabled", True) is True
            and isinstance(entry.get("title"), str)
            and entry["title"].strip()
            and isinstance(entry.get("instruction"), str)
            and entry["instruction"].strip()
        ):
            continue
        raw_rule_sources = entry.get("sources")
        rule_sources = (
            [
                src.strip().lower()
                for src in raw_rule_sources
                if isinstance(src, str) and src.strip()
            ]
            if isinstance(raw_rule_sources, list)
            else []
        )
        if not rule_sources or bool(present_sources.intersection(rule_sources)):
            matched.append(entry)
    return matched


def _format_triage_auto_actions_section(
    matched_actions: list[dict[str, Any]],
    *,
    max_chars: int = _MAX_TRIAGE_AUTO_ACTIONS_CONTEXT_CHARS,
) -> str:
    """Format matched enabled auto_actions as a compact, bounded triage context section."""
    if not matched_actions:
        return ""
    header = (
        "Enabled Pre-authorized Auto-Actions (wake-coupled — if a changed item matches "
        "one of these rules and requires bound-session execution, set notify=true and "
        "include its item_id in selected_item_ids):"
    )
    lines = [header]
    total_len = len(header)
    omitted = 0
    for idx, action in enumerate(matched_actions):
        rule_id = sanitize_single_line(action.get("id"), max_chars=64)
        title = sanitize_single_line(action.get("title"), max_chars=120)
        raw_sources = action.get("sources")
        sources = (
            [src.strip().lower() for src in raw_sources if isinstance(src, str) and src.strip()]
            if isinstance(raw_sources, list)
            else []
        )
        sources_label = ", ".join(sources) if sources else "all sources"
        preview = sanitize_single_line(
            action.get("instruction"),
            max_chars=_MAX_TRIAGE_AUTO_ACTION_INSTRUCTION_CHARS,
        )
        id_part = f"id={rule_id}, " if rule_id else ""
        line = f"- [{title}] ({id_part}sources={sources_label}): {preview}"
        remaining = len(matched_actions) - idx - 1
        footer_reserve = 48 if remaining > 0 else 0
        if total_len + 1 + len(line) + footer_reserve > max_chars:
            omitted = len(matched_actions) - idx
            break
        lines.append(line)
        total_len += 1 + len(line)
    if omitted > 0:
        footer = f"- ... (+{omitted} more enabled auto-actions omitted)"
        if total_len + 1 + len(footer) <= max_chars:
            lines.append(footer)
    return "\n".join(lines)


def _compose_triage_context(
    route_settings: dict[str, Any],
    changed_items: list[InboxItem],
) -> str:
    """Compose triage_instructions, source-matched triage_rules, and enabled auto_actions."""
    triage_instructions = str(route_settings.get("triage_instructions", "") or "").strip()
    present_sources = {
        item.source.strip().lower() for item in changed_items if item.source and item.source.strip()
    }
    matched_rules = filter_source_scoped_rules(
        route_settings.get("triage_rules", []),
        present_sources,
    )
    matched_auto_actions = filter_source_scoped_rules(
        route_settings.get("auto_actions", []),
        present_sources,
    )
    sections: list[str] = []
    if triage_instructions:
        sections.append(f"triage_instructions: {triage_instructions}")
    if matched_rules:
        rule_lines = ["Source-Scoped Triage Rules:"]
        for rule in matched_rules:
            rule_lines.append(f"- [{rule['title'].strip()}]: {rule['instruction'].strip()}")
        sections.append("\n".join(rule_lines))
    auto_actions_section = _format_triage_auto_actions_section(matched_auto_actions)
    if auto_actions_section:
        sections.append(auto_actions_section)
    return "\n".join(sections)


def call_filter_triage(
    filter_port: FilterPort,
    route_id: str,
    items: list[InboxItem],
    context_summary: str,
    *,
    triage_mode: str,
    workspace_dir: str = "",
    triage_timeout_sec: int = DEFAULT_TRIAGE_TIMEOUT_SEC,
    model: str = "",
    provider: str = "",
) -> TriageDecision:
    """Invoke filter_port.triage, passing optional kwargs supported by the signature."""
    kwargs: dict[str, Any] = {}
    try:
        sig = inspect.signature(filter_port.triage)
        has_var_kw = any(
            param.kind == inspect.Parameter.VAR_KEYWORD for param in sig.parameters.values()
        )
        if has_var_kw or "triage_mode" in sig.parameters:
            kwargs["triage_mode"] = triage_mode
        if has_var_kw or "workspace_dir" in sig.parameters:
            kwargs["workspace_dir"] = workspace_dir
        if has_var_kw or "triage_timeout_sec" in sig.parameters:
            kwargs["triage_timeout_sec"] = triage_timeout_sec
        if has_var_kw or "model" in sig.parameters:
            kwargs["model"] = model
        if has_var_kw or "provider" in sig.parameters:
            kwargs["provider"] = provider
    except (TypeError, ValueError):
        pass
    return filter_port.triage(route_id, items, context_summary, **kwargs)


def build_triage_context(
    route: RouteConfig,
    trigger: str,
    changed_items: list[InboxItem],
    reference_context: dict[str, Any] | None = None,
) -> str:
    """Build Stage 3 triage context summary for a route and changed items."""
    sources = sorted({item.source for item in changed_items})
    base = (
        f"route={route.route_id} trigger={trigger} "
        f"changed_items={len(changed_items)} sources={','.join(sources)}"
    )
    parts = [base]
    composed = _compose_triage_context(route.settings, changed_items)
    if composed:
        parts.append(composed)
    if reference_context:
        formatted_ref = _format_reference_context(reference_context)
        if formatted_ref:
            parts.append(formatted_ref)
    return "\n".join(parts)


@dataclass(frozen=True)
class TriageStageOutcome:
    """Structured outcome of Stage 3 triage evaluation."""

    status: Literal["bypassed", "notify", "silent", "error"]
    decision: TriageDecision | None = None
    error_detail: str = ""


def _resolve_triage_bypass_reason(
    route: RouteConfig,
    ingest: IngestStageResult,
    *,
    filter_port: FilterPort | None,
    effective_force_brief: bool,
) -> str | None:
    triage_enabled = bool(route.settings.get("triage_enabled", True))
    if effective_force_brief or bool(ingest.due_timers):
        return "bypass_trigger"
    if not triage_enabled:
        return "triage_disabled"
    if filter_port is None:
        return "no_filter"
    return None


def _persist_triage_remind_before(
    store: WaltzStore,
    route_id: str,
    polled_items: list[InboxItem],
    remind_before_map: dict[str, list[int]],
) -> dict[str, list[int]]:
    items_by_id: dict[str, list[InboxItem]] = {}
    for polled in polled_items:
        items_by_id.setdefault(polled.item_id, []).append(polled)
    persisted: dict[str, list[int]] = {}
    for target_item_id, offsets in remind_before_map.items():
        seen_sources: set[str] = set()
        for matched in items_by_id.get(target_item_id, ()):
            if matched.source in seen_sources:
                continue
            if is_item_inactive(matched.metadata):
                continue
            if extract_remind_before_target(matched.metadata) is None:
                continue
            seen_sources.add(matched.source)
            store.set_item_remind_before(route_id, matched.source, matched.item_id, offsets)
            persisted[target_item_id] = offsets
    return persisted


def _build_reference_context_for_triage(
    store: WaltzStore,
    route: RouteConfig,
    changed_items: list[InboxItem],
    *,
    started_dt: datetime,
) -> tuple[dict[str, Any], dict[str, int]]:
    ref_ctx = store.build_reference_context(
        route.route_id,
        changed_items=changed_items,
        now_utc=started_dt,
        route_timezone=route.timezone,
    )
    ref_ctx_counts = {
        k: len(ref_ctx.get(src_k, []))
        for k, src_k in (
            ("upcoming", "upcoming_items"),
            ("related", "related_items"),
            ("pending_timers", "pending_timers"),
        )
    }
    return ref_ctx, ref_ctx_counts


def _apply_triage_decision(
    store: WaltzStore,
    route_id: str,
    ingest: IngestStageResult,
    triage_decision: TriageDecision,
    *,
    triage_mode: str,
    triage_model: str,
    triage_provider: str,
    workspace_dir: str,
    ref_ctx_counts: dict[str, int],
) -> TriageStageOutcome:
    remind_before_map = normalize_remind_before_map(getattr(triage_decision, "remind_before", None))
    persisted_remind_before_map = (
        _persist_triage_remind_before(store, route_id, ingest.polled_items, remind_before_map)
        if remind_before_map
        else {}
    )
    selected_item_ids = list(
        getattr(triage_decision, "selected_item_ids", None)
        or (
            [item.item_id for item in ingest.changed_items] if triage_decision.should_notify else []
        )
    )
    ingest.trace["triage"] = build_triage_ran_trace(
        mode=triage_mode,
        model=triage_model,
        provider=triage_provider,
        notify=triage_decision.should_notify,
        urgency=triage_decision.urgency,
        reason=triage_decision.reason,
        selected_item_ids=selected_item_ids,
        ref_ctx_counts=ref_ctx_counts,
        workspace_dir=workspace_dir,
        remind_before_map=persisted_remind_before_map,
    )
    if not triage_decision.should_notify:
        store.mark_events_triaged_silent(route_id, ingest.changed_items)
        return TriageStageOutcome(status="silent", decision=triage_decision)
    return TriageStageOutcome(status="notify", decision=triage_decision)


def run_triage_stage(
    store: WaltzStore,
    filter_port: FilterPort | None,
    route: RouteConfig,
    ingest: IngestStageResult,
    *,
    trigger: str,
    started_dt: datetime,
    effective_force_brief: bool,
) -> TriageStageOutcome:
    """Execute Stage 3 triage filter, persist remind_before offsets, and update ingest.trace."""
    bypass_reason = _resolve_triage_bypass_reason(
        route,
        ingest,
        filter_port=filter_port,
        effective_force_brief=effective_force_brief,
    )
    if bypass_reason is not None or filter_port is None:
        ingest.trace["triage"]["skipped_reason"] = bypass_reason or "no_filter"
        return TriageStageOutcome(status="bypassed")

    route_id = route.route_id
    changed_items = ingest.changed_items
    settings = route.settings
    triage_mode = str(settings.get("triage_mode", DEFAULT_TRIAGE_MODE) or DEFAULT_TRIAGE_MODE)
    triage_timeout_sec = int(settings.get("triage_timeout_sec", DEFAULT_TRIAGE_TIMEOUT_SEC))
    triage_model = str(settings.get("triage_model") or "").strip()
    triage_provider = str(settings.get("triage_provider") or "").strip()
    workspace_dir = str(settings.get("workspace_dir") or "").strip()

    ref_ctx, ref_ctx_counts = _build_reference_context_for_triage(
        store, route, changed_items, started_dt=started_dt
    )
    context_summary = build_triage_context(route, trigger, changed_items, reference_context=ref_ctx)
    try:
        triage_decision = call_filter_triage(
            filter_port,
            route_id,
            changed_items,
            context_summary,
            triage_mode=triage_mode,
            workspace_dir=workspace_dir,
            triage_timeout_sec=triage_timeout_sec,
            model=triage_model,
            provider=triage_provider,
        )
    except Exception as exc:
        exc_detail = " ".join(str(exc).split()).strip()[:300]
        reason = f"{type(exc).__name__}: {exc_detail}" if exc_detail else type(exc).__name__
        ingest.trace["triage"] = build_triage_ran_trace(
            mode=triage_mode,
            model=triage_model,
            provider=triage_provider,
            notify=None,
            urgency=None,
            reason=reason,
            selected_item_ids=[],
            ref_ctx_counts=ref_ctx_counts,
            workspace_dir=workspace_dir,
        )
        return TriageStageOutcome(status="error", error_detail=reason)

    return _apply_triage_decision(
        store,
        route_id,
        ingest,
        triage_decision,
        triage_mode=triage_mode,
        triage_model=triage_model,
        triage_provider=triage_provider,
        workspace_dir=workspace_dir,
        ref_ctx_counts=ref_ctx_counts,
    )
