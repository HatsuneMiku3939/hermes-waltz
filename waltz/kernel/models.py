"""Immutable data models and deterministic hashing for the Waltz Kernel."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from waltz.kernel.lifecycle import normalize_lifecycle_map

MIN_REMIND_BEFORE_MINUTES = 1
MAX_REMIND_BEFORE_MINUTES = 10_080  # 7 days
_DURATION_TOKEN_RE = re.compile(
    r"^(?:(?P<days>\d+)\s*(?:d|days?)\s*)?"
    r"(?:(?P<hours>\d+)\s*(?:h|hrs?|hours?)\s*)?"
    r"(?:(?P<minutes>\d+)\s*(?:m|mins?|minutes?))?$",
    re.IGNORECASE,
)


def parse_duration_minutes(
    raw: Any,
    *,
    min_minutes: int = 1,
    max_minutes: int = 525_600,
) -> int:
    """Parse a single duration int or string (e.g. '1h30m', '45m', '2d') into minutes."""
    if isinstance(raw, bool) or raw is None:
        raise ValueError(
            "Duration must be an integer or duration string such as '1h30m', '45m', or '2d'."
        )
    if isinstance(raw, int):
        total = raw
    elif isinstance(raw, str):
        token = raw.strip()
        if not token:
            raise ValueError("Duration string must not be empty.")
        if token.isdigit():
            total = int(token)
        else:
            match = _DURATION_TOKEN_RE.match(token)
            if not match:
                raise ValueError(
                    f"Invalid duration {raw!r}; expected e.g. '1h30m', '45m', '2d', or '30'."
                )
            days_s, hours_s, minutes_s = (
                match.group("days"),
                match.group("hours"),
                match.group("minutes"),
            )
            if days_s is None and hours_s is None and minutes_s is None:
                raise ValueError(
                    f"Invalid duration {raw!r}; expected e.g. '1h30m', '45m', '2d', or '30'."
                )
            total = (
                (int(days_s) if days_s else 0) * 1440
                + (int(hours_s) if hours_s else 0) * 60
                + (int(minutes_s) if minutes_s else 0)
            )
    else:
        raise ValueError(
            "Duration must be an integer or duration string such as '1h30m', '45m', or '2d'."
        )

    if total < min_minutes or total > max_minutes:
        raise ValueError(
            f"Duration must be between {min_minutes} and {max_minutes} minutes (got {total})."
        )
    return total


def parse_remind_before_durations(raw: Any) -> list[int]:
    """Parse lead-time durations into deduplicated minutes sorted descending (1..10080)."""
    candidates: list[Any] = []
    if isinstance(raw, (list, tuple, set)):
        for entry in raw:
            if isinstance(entry, str):
                candidates.extend(re.split(r"[,;]+", entry))
            else:
                candidates.append(entry)
    elif isinstance(raw, str):
        candidates.extend(re.split(r"[,;]+", raw))
    elif isinstance(raw, int) and not isinstance(raw, bool):
        candidates.append(raw)
    else:
        return []

    parsed: set[int] = set()
    for candidate in candidates:
        try:
            minutes = parse_duration_minutes(
                candidate,
                min_minutes=MIN_REMIND_BEFORE_MINUTES,
                max_minutes=MAX_REMIND_BEFORE_MINUTES,
            )
        except ValueError:
            continue
        parsed.add(minutes)
    return sorted(parsed, reverse=True)


def format_duration_minutes(minutes: int) -> str:
    """Format a duration in minutes into compact human-readable d/h/m text."""
    total = max(0, int(minutes))
    if total == 0:
        return "0m"
    days, rem = divmod(total, 1440)
    hours, mins = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if mins:
        parts.append(f"{mins}m")
    return "".join(parts)


def normalize_remind_before_map(raw: Any) -> dict[str, list[int]]:
    """Normalize {item_id: raw_durations} into {item_id: [60, 30]}, dropping empty entries."""
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, list[int]] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.strip():
            continue
        offsets = parse_remind_before_durations(value)
        if offsets:
            normalized[key.strip()] = offsets
    return normalized


def parse_triggered_reminders(raw: Any) -> list[tuple[str, str, list[int]]]:
    """Parse serialized [[source, item_id, [offsets...]], ...] triggered reminder tuples."""
    if not isinstance(raw, list):
        return []
    result: list[tuple[str, str, list[int]]] = []
    for entry in raw:
        if not isinstance(entry, (list, tuple)) or len(entry) != 3:
            continue
        source, item_id, offsets = entry
        if not isinstance(source, str) or not isinstance(item_id, str):
            continue
        if not isinstance(offsets, list):
            continue
        clean_offsets = [o for o in offsets if isinstance(o, int) and not isinstance(o, bool)]
        if clean_offsets:
            result.append((source, item_id, clean_offsets))
    return result


def compute_snapshot_hash(stable_fields: dict[str, Any]) -> str:
    """Return a 16-char lowercase SHA-256 hex digest over canonical JSON."""
    canonical = json.dumps(
        stable_fields,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def compute_rule_content_hash(rule: dict[str, Any]) -> str:
    """Return a deterministic 16-char SHA-256 hex digest over a rule's content fields."""
    raw_title = rule.get("title")
    title = raw_title.strip() if isinstance(raw_title, str) else ""
    raw_instruction = rule.get("instruction")
    instruction = raw_instruction.strip() if isinstance(raw_instruction, str) else ""
    raw_sources = rule.get("sources")
    sources: list[str] = []
    if isinstance(raw_sources, (list, tuple, set)):
        sources = sorted(
            {src.strip().lower() for src in raw_sources if isinstance(src, str) and src.strip()}
        )
    return compute_snapshot_hash(
        {
            "title": title,
            "instruction": instruction,
            "sources": sources,
        }
    )


@dataclass(frozen=True)
class InboxItem:
    """Normalized observation emitted by a read-only Inbox source."""

    source: str
    item_id: str
    kind: str
    snapshot_hash: str
    metadata: dict[str, Any] = field(default_factory=dict)
    revision: int | None = None


DEFAULT_MAX_REFETCH_PER_POLL = 10
MAX_REFETCH_PER_POLL_CAP = 50


@dataclass(frozen=True)
class RefetchResult:
    """Outcome of a bounded batch refetch for vanished item IDs."""

    items: list[InboxItem] = field(default_factory=list)
    deleted_ids: list[str] = field(default_factory=list)
    failed_ids: list[str] = field(default_factory=list)
    error: str | None = None


DEFAULT_QUIET_HOURS_START = "23:00"
DEFAULT_QUIET_HOURS_END = "07:00"
DEFAULT_TRIAGE_MODE = "light"
VALID_TRIAGE_MODES: tuple[str, ...] = ("light", "full")
DEFAULT_TRIAGE_CONTEXT_DETAIL = "medium"
VALID_TRIAGE_CONTEXT_DETAILS: tuple[str, ...] = ("low", "medium", "high")
DEFAULT_TRIAGE_TIMEOUT_SEC = 300


@dataclass(frozen=True)
class TriageContextPreset:
    """Preset budgets for snippet length, reference context packing, and auto-action previews."""

    name: str
    max_snippet_length: int
    reference_context_max_chars: int
    reference_max_upcoming: int
    reference_max_related: int
    reference_max_timers: int
    reference_snippet_chars: int
    auto_action_instruction_chars: int
    auto_actions_context_chars: int


TRIAGE_CONTEXT_PRESETS: dict[str, TriageContextPreset] = {
    "low": TriageContextPreset(
        name="low",
        max_snippet_length=200,
        reference_context_max_chars=1500,
        reference_max_upcoming=5,
        reference_max_related=3,
        reference_max_timers=3,
        reference_snippet_chars=120,
        auto_action_instruction_chars=160,
        auto_actions_context_chars=1500,
    ),
    "medium": TriageContextPreset(
        name="medium",
        max_snippet_length=400,
        reference_context_max_chars=3000,
        reference_max_upcoming=10,
        reference_max_related=5,
        reference_max_timers=5,
        reference_snippet_chars=160,
        auto_action_instruction_chars=300,
        auto_actions_context_chars=3000,
    ),
    "high": TriageContextPreset(
        name="high",
        max_snippet_length=800,
        reference_context_max_chars=6000,
        reference_max_upcoming=15,
        reference_max_related=10,
        reference_max_timers=10,
        reference_snippet_chars=300,
        auto_action_instruction_chars=500,
        auto_actions_context_chars=6000,
    ),
}


def resolve_triage_context_preset(raw: Any) -> TriageContextPreset:
    """Resolve a triage_context_detail setting to its preset, defaulting to 'medium'."""
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        preset = TRIAGE_CONTEXT_PRESETS.get(normalized)
        if preset is not None:
            return preset
    return TRIAGE_CONTEXT_PRESETS[DEFAULT_TRIAGE_CONTEXT_DETAIL]


MIN_TRIAGE_TIMEOUT_SEC = 10
MAX_TRIAGE_TIMEOUT_SEC = 1800
MAX_INSTRUCTIONS_LEN = 10_000
MAX_WORKSPACE_DIR_LEN = 1024
MAX_TRIAGE_MODEL_LEN = 200
MAX_TRIAGE_PROVIDER_LEN = 100
MAX_AUTO_ACTIONS = 100
MAX_AUTO_ACTION_TITLE_LEN = 120
MAX_AUTO_ACTION_INSTRUCTION_LEN = 3000
MAX_TRIAGE_RULES = 100
MAX_TRIAGE_RULE_TITLE_LEN = 120
MAX_TRIAGE_RULE_INSTRUCTION_LEN = 3000
OUTBOX_INITIAL_BACKOFF_SEC = 60
OUTBOX_MAX_BACKOFF_SEC = 1800
OUTBOX_MAX_ATTEMPTS = 8
OUTBOX_DEFAULT_TTL_SEC = 6 * 3600
DELIVERY_UNREACHABLE_FAILURE_THRESHOLD = 3
DEFAULT_BRIEF_INSTRUCTIONS = (
    "Summarize today's schedule in chronological order, highlight urgent unread emails "
    "and active follow-up timers, and keep the briefing concise."
)
DEFAULT_TRIAGE_INSTRUCTIONS = (
    "Interrupt only for time-sensitive or context-switching items (imminent schedule "
    "changes, urgent requests, important reservations/deliveries). Stay silent for "
    "newsletters, promotions, and routine FYIs."
)


def default_route_settings() -> dict[str, Any]:
    """Return a fresh normalized default settings dict for a route."""
    return {
        "source_configs": {},
        "custom_sources": [],
        "quiet_hours": {
            "enabled": False,
            "start": DEFAULT_QUIET_HOURS_START,
            "end": DEFAULT_QUIET_HOURS_END,
        },
        "daily_brief_enabled": True,
        "brief_instructions": DEFAULT_BRIEF_INSTRUCTIONS,
        "triage_enabled": True,
        "triage_mode": DEFAULT_TRIAGE_MODE,
        "triage_context_detail": DEFAULT_TRIAGE_CONTEXT_DETAIL,
        "triage_timeout_sec": DEFAULT_TRIAGE_TIMEOUT_SEC,
        "triage_model": "",
        "triage_provider": "",
        "triage_instructions": DEFAULT_TRIAGE_INSTRUCTIONS,
        "triage_rules": [],
        "auto_actions": [],
        "workspace_dir": "",
    }


def _normalize_source_scoped_rules(
    raw: Any,
    *,
    max_items: int,
    max_title_len: int,
    max_instruction_len: int,
    default_id_prefix: str,
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw):
        if len(normalized) >= max_items:
            break
        if not isinstance(entry, dict):
            continue
        raw_title = entry.get("title")
        raw_instruction = entry.get("instruction")
        if not isinstance(raw_title, str) or not raw_title.strip():
            continue
        if not isinstance(raw_instruction, str) or not raw_instruction.strip():
            continue
        raw_id = entry.get("id")
        base_id = (
            raw_id.strip()
            if isinstance(raw_id, str) and raw_id.strip()
            else f"{default_id_prefix}-{idx + 1}"
        )
        rule_id = base_id
        suffix = 2
        while rule_id in seen_ids:
            rule_id = f"{base_id}-{suffix}"
            suffix += 1
        seen_ids.add(rule_id)
        raw_enabled = entry.get("enabled")
        enabled = raw_enabled if isinstance(raw_enabled, bool) else True
        raw_sources = entry.get("sources")
        sources: list[str] = []
        if isinstance(raw_sources, list):
            seen_sources: set[str] = set()
            for src in raw_sources:
                if isinstance(src, str) and src.strip():
                    src_norm = src.strip().lower()
                    if src_norm not in seen_sources:
                        seen_sources.add(src_norm)
                        sources.append(src_norm)
        normalized.append(
            {
                "id": rule_id,
                "title": raw_title.strip()[:max_title_len],
                "enabled": enabled,
                "sources": sources,
                "instruction": raw_instruction.strip()[:max_instruction_len],
            }
        )
    return normalized


def _normalize_auto_actions(raw: Any) -> list[dict[str, Any]]:
    return _normalize_source_scoped_rules(
        raw,
        max_items=MAX_AUTO_ACTIONS,
        max_title_len=MAX_AUTO_ACTION_TITLE_LEN,
        max_instruction_len=MAX_AUTO_ACTION_INSTRUCTION_LEN,
        default_id_prefix="aa",
    )


def _normalize_triage_rules(raw: Any) -> list[dict[str, Any]]:
    return _normalize_source_scoped_rules(
        raw,
        max_items=MAX_TRIAGE_RULES,
        max_title_len=MAX_TRIAGE_RULE_TITLE_LEN,
        max_instruction_len=MAX_TRIAGE_RULE_INSTRUCTION_LEN,
        default_id_prefix="tr",
    )


def _normalize_custom_sources(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    normalized: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        tool = entry.get("tool")
        if not isinstance(name, str) or not name.strip():
            continue
        if not isinstance(tool, str) or not tool.strip():
            continue
        raw_kind = entry.get("kind")
        if isinstance(raw_kind, str) and raw_kind.strip():
            kind = raw_kind.strip().lower()
        else:
            kind = "connector"
        if kind not in ("connector", "mcp", "plugin"):
            continue
        server = ""
        if kind == "mcp":
            raw_server = entry.get("server")
            if not isinstance(raw_server, str) or not raw_server.strip():
                continue
            server = raw_server.strip()
        params = entry.get("params")
        lifecycle_map = normalize_lifecycle_map(entry.get("lifecycle_map"))
        item: dict[str, Any] = {
            "name": name.strip(),
            "kind": kind,
            "tool": tool.strip(),
            "params": dict(params) if isinstance(params, dict) else {},
            "items_path": str(entry.get("items_path", "") or "").strip(),
            "id_field": str(entry.get("id_field", "id") or "id").strip() or "id",
            "title_field": str(entry.get("title_field", "title") or "title").strip() or "title",
            "timestamp_field": str(entry.get("timestamp_field", "") or "").strip(),
            "snippet_field": str(entry.get("snippet_field", "") or "").strip(),
            "thread_field": str(entry.get("thread_field", "") or "").strip(),
            "participants_field": str(entry.get("participants_field", "") or "").strip(),
            "due_field": str(entry.get("due_field", "") or "").strip(),
            "status_field": str(entry.get("status_field", "") or "").strip(),
            "lifecycle_map": lifecycle_map,
        }
        if kind == "mcp":
            item["server"] = server
        normalized.append(item)
    return normalized


def normalize_route_settings(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Normalize a raw route settings mapping with canonical defaults."""
    defaults = default_route_settings()
    if not isinstance(raw, dict):
        return defaults

    raw_source_configs = raw.get("source_configs")
    source_configs: dict[str, dict[str, Any]] = {}
    if isinstance(raw_source_configs, dict):
        for src_name, cfg in raw_source_configs.items():
            if isinstance(src_name, str) and src_name.strip() and isinstance(cfg, dict):
                source_configs[src_name.strip().lower()] = dict(cfg)

    custom_sources = _normalize_custom_sources(raw.get("custom_sources"))

    raw_quiet = raw.get("quiet_hours")
    quiet_hours = dict(defaults["quiet_hours"])
    if isinstance(raw_quiet, dict):
        if isinstance(raw_quiet.get("enabled"), bool):
            quiet_hours["enabled"] = raw_quiet["enabled"]
        if isinstance(raw_quiet.get("start"), str) and raw_quiet["start"].strip():
            quiet_hours["start"] = raw_quiet["start"].strip()
        if isinstance(raw_quiet.get("end"), str) and raw_quiet["end"].strip():
            quiet_hours["end"] = raw_quiet["end"].strip()

    raw_daily_brief_enabled = raw.get("daily_brief_enabled")
    daily_brief_enabled = (
        raw_daily_brief_enabled if isinstance(raw_daily_brief_enabled, bool) else True
    )

    raw_brief_instructions = raw.get("brief_instructions")
    brief_instructions = (
        raw_brief_instructions
        if isinstance(raw_brief_instructions, str)
        else DEFAULT_BRIEF_INSTRUCTIONS
    )

    raw_triage = raw.get("triage_enabled")
    triage_enabled = raw_triage if isinstance(raw_triage, bool) else True

    raw_triage_mode = raw.get("triage_mode")
    if raw_triage_mode is None:
        triage_mode = DEFAULT_TRIAGE_MODE
    elif isinstance(raw_triage_mode, str) and raw_triage_mode.strip().lower() in VALID_TRIAGE_MODES:
        triage_mode = raw_triage_mode.strip().lower()
    else:
        allowed = ", ".join(VALID_TRIAGE_MODES)
        raise ValueError(f"Invalid 'triage_mode': {raw_triage_mode!r}. Must be one of: {allowed}.")

    triage_context_detail = resolve_triage_context_preset(raw.get("triage_context_detail")).name

    raw_triage_timeout = raw.get("triage_timeout_sec")
    if isinstance(raw_triage_timeout, bool) or not isinstance(raw_triage_timeout, int):
        triage_timeout_sec = DEFAULT_TRIAGE_TIMEOUT_SEC
    else:
        triage_timeout_sec = max(
            MIN_TRIAGE_TIMEOUT_SEC,
            min(MAX_TRIAGE_TIMEOUT_SEC, raw_triage_timeout),
        )

    raw_triage_instructions = raw.get("triage_instructions")
    triage_instructions = (
        raw_triage_instructions
        if isinstance(raw_triage_instructions, str)
        else DEFAULT_TRIAGE_INSTRUCTIONS
    )

    raw_triage_model = raw.get("triage_model")
    triage_model = (
        raw_triage_model.strip()[:MAX_TRIAGE_MODEL_LEN] if isinstance(raw_triage_model, str) else ""
    )

    raw_triage_provider = raw.get("triage_provider")
    triage_provider = (
        raw_triage_provider.strip()[:MAX_TRIAGE_PROVIDER_LEN]
        if isinstance(raw_triage_provider, str)
        else ""
    )

    triage_rules = _normalize_triage_rules(raw.get("triage_rules"))
    auto_actions = _normalize_auto_actions(raw.get("auto_actions"))

    raw_workspace_dir = raw.get("workspace_dir")
    workspace_dir = raw_workspace_dir.strip() if isinstance(raw_workspace_dir, str) else ""

    return {
        "source_configs": source_configs,
        "custom_sources": custom_sources,
        "quiet_hours": quiet_hours,
        "daily_brief_enabled": daily_brief_enabled,
        "brief_instructions": brief_instructions,
        "triage_enabled": triage_enabled,
        "triage_mode": triage_mode,
        "triage_context_detail": triage_context_detail,
        "triage_timeout_sec": triage_timeout_sec,
        "triage_model": triage_model,
        "triage_provider": triage_provider,
        "triage_instructions": triage_instructions,
        "triage_rules": triage_rules,
        "auto_actions": auto_actions,
        "workspace_dir": workspace_dir,
    }


@dataclass(frozen=True)
class RouteConfig:
    """Configuration binding a set of Inbox sources to one Outbox session."""

    route_id: str
    session_key: str
    sources: tuple[str, ...] = ()
    poll_interval_sec: int = 600
    daily_brief_time: str | None = None
    timezone: str = "UTC"
    settings: dict[str, Any] = field(default_factory=default_route_settings)

    def __post_init__(self) -> None:
        if not isinstance(self.sources, tuple):
            object.__setattr__(self, "sources", tuple(self.sources))
        object.__setattr__(self, "settings", normalize_route_settings(self.settings))


@dataclass(frozen=True)
class TimerRecord:
    """Durable timer entry for follow-ups or scheduled triggers."""

    id: str
    route_id: str
    kind: str
    due_at: str
    title: str
    payload: dict[str, Any] = field(default_factory=dict)
    status: str = "pending"
    created_at: str = ""
    completed_at: str | None = None
    item_source: str | None = None
    item_id: str | None = None
    item_snapshot: dict[str, Any] | None = None


@dataclass(frozen=True)
class TriageDecision:
    """Output of the triage filter for ordinary Inbox changes."""

    should_notify: bool
    urgency: str = "normal"
    reason: str = ""
    brief_hint: str = ""
    selected_item_ids: tuple[str, ...] = ()
    remind_before: dict[str, list[int]] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceError:
    """Isolated error reported by a single source adapter during a wake."""

    source: str
    error: str


@dataclass(frozen=True)
class OutboxRecord:
    """Durable outbox entry supporting backoff retries, TTL expiry, and rule re-synthesis."""

    id: int
    route_id: str
    digest_hash: str
    summary: str
    status: str
    payload_data: dict[str, Any] = field(default_factory=dict)
    attempts: int = 0
    next_retry_at: str | None = None
    expires_at: str | None = None
    last_error: str = ""
    created_at: str = ""
    updated_at: str | None = None


@dataclass(frozen=True)
class WakeResult:
    """Structured outcome of a single route wake execution."""

    route_id: str
    trigger: str
    decision: str
    changed_events: int = 0
    due_timers: int = 0
    delivered: bool = False
    digest_hash: str | None = None
    source_errors: tuple[SourceError, ...] = ()
    triage_decision: TriageDecision | None = None
