# 009 — Item Lifecycle and Status Contract

## Purpose

This document defines the separation between kernel-facing item lifecycle state (`lifecycle`) and model/user-facing source status (`status`) across Waltz Inbox sources and kernel consumers. It mirrors the design pattern of [Design 008 — Time Semantics and All-Day Item Contract](008-time-and-all-day-contract.md): adapters emit a small canonical field when known, and a single pure-Python kernel helper resolves fallback values for custom sources and pre-existing rows.

Related documents:
- [Design 001 — Kernel & Plugin Architecture](001-architecture.md)
- [Design 002 — Vanished Item Detection & Bounded Refetch](002-vanished-item-refetch.md)
- [Design 007 — Built-In Connectors](007-built-in-connectors.md)
- [Design 008 — Time Semantics and All-Day Item Contract](008-time-and-all-day-contract.md)

---

## 1. Problem Statement and Scope

Item status handling currently conflates deterministic kernel filtering with source-specific display state:

1. **Duplicated inactive-status checks**: Identical `_INACTIVE_ITEM_STATUSES = frozenset({"removed", "cancelled", "canceled", "deleted", "vanished"})` sets and helper functions are duplicated in `waltz/kernel/ingestion.py` (`_is_inactive_item_metadata`) and `waltz/kernel/store/inbox.py` (`_is_inactive_item_status`).
2. **Missing built-in terminal states**: Built-in connectors already emit `status: "completed"` (`GoogleTasksSource`, `LinearSource`) and `status: "archived"` (`LinearSource`, `NotionSource`), neither of which is in `_INACTIVE_ITEM_STATUSES`. A completed all-day task or archived issue can remain in `upcoming_items`, `active_inbox_items`, or `remind_before` evaluation until its schedule window expires.
3. **Unnormalized source vocabularies**: Different sources use domain-specific strings (`"tentative"`, `"needsAction"`, `"In Review"`, custom Notion statuses in any language). Overwriting `metadata["status"]` with a rigid enum would lose context that triage, `auto_actions`, and bound-channel briefings rely on.

### Goals

- Separate deterministic **kernel lifecycle** (`metadata["lifecycle"]`) from **source/display status** (`metadata["status"]` and source-specific fields such as `state` or `state_type`).
- Define a closed five-value lifecycle enum (`active`, `completed`, `cancelled`, `archived`, `deleted`) and centralize resolution in one pure-Python kernel module (`waltz/kernel/lifecycle.py`).
- Support explicit operator-configured `lifecycle_map` (mapping source-native status strings such as `"Done"`, `"완료"`, or `"Won't Do"` to canonical lifecycles) on `NotionSource` and generic `custom_sources` (`FieldMapping`, covering plain MCP, plugin, and generic connector sources), plus optional `status_field` on `custom_sources`, preserved end-to-end through `RouteConfig` normalization and Desktop UI saves.
- Preserve raw `metadata["status"]` untouched for triage, `auto_actions`, Daily Briefs, and bound-channel delivery.
- Preserve `snapshot_hash` stability so existing stored items do not trigger spurious one-time `changed` wakes on upgrade.

### Non-Goals

- Adding SQLite schema migrations (`inbox_events.metadata_json` already stores all item metadata).
- Heuristic auto-classification of arbitrary user-defined status strings (such as guessing whether `"Done"` or `"Closed"` means completed vs. cancelled without an explicit `lifecycle_map`).
- Modifying `TimerRecord.status`, `OutboxRecord.status`, or Daily Brief `source_health` status (those are kernel-internal enums, not Inbox item metadata).

---

## 2. Two-Layer Model: `lifecycle` vs. `status`

| Layer | Key | Audience | Values | Mutability / Ownership |
| --- | --- | --- | --- | --- |
| **Kernel Lifecycle** | `metadata["lifecycle"]` *(optional)* | Deterministic kernel filters (`briefing`, `store/inbox`, `store/reference_context`, `ingestion`, `triage`) | Closed enum: `"active"`, `"completed"`, `"cancelled"`, `"archived"`, `"deleted"` | Normalized by source adapters or kernel synthesis; inferred from `status` by kernel when absent |
| **Display / Domain Status** | `metadata["status"]` *(plus `state`, `state_type`, etc.)* | Triage LLM, `auto_actions`, Daily Brief prose, bound-channel agent | Source-native strings (for example `"confirmed"`, `"tentative"`, `"needsAction"`, `"In Review"`, `"검토 중"`) | Preserved verbatim from the upstream source (except kernel-synthesized `deleted`/`vanished` items) |

### Closed Lifecycle Enum (`ItemLifecycle`)

- **`active`**: Item is live and eligible for `upcoming_events`, `active_inbox_items`, `reference_context`, `remind_before`, and vanished-item tracking.
- **`completed`**: Work or reminder is finished (for example Google Tasks `completed`, Linear `state.type == "completed"`, Apple Reminders `completed: true`).
- **`cancelled`**: Event or task was cancelled (for example Google Calendar `cancelled`, Linear `state.type == "canceled"`).
- **`archived`**: Item was archived or moved to trash without hard deletion (for example Linear `archivedAt`, Notion `archived` or `in_trash`).
- **`deleted`**: Item is no longer present in the upstream source, covering both confirmed hard deletions (`404`/`410`/`NOT_FOUND` or tombstone `deleted: true`) and unverified disappearances (`status: "vanished"`). The distinction between confirmed deletion and unverified disappearance remains in `metadata["status"]` (`"deleted"` vs. `"vanished"`) and `refetch_error` for triage and channel delivery.

An item is **active** if and only if its resolved lifecycle is `"active"`. The other four values (`completed`, `cancelled`, `archived`, `deleted`) are **inactive**.

---

## 3. Source Normalization Contract

Adapters set `metadata["lifecycle"]` when the upstream API or `lifecycle_map` provides an unambiguous lifecycle signal, while leaving `metadata["status"]` and active-item `snapshot_hash` inputs unchanged:

| Source | Module | `metadata["lifecycle"]` Rule | `metadata["status"]` (Display) |
| --- | --- | --- | --- |
| `googlecalendar` | `waltz/sources/googlecalendar.py` | `"cancelled"` when `status.strip().lower() in {"cancelled", "canceled"}`, else `"active"` | Raw Google Calendar `status` (`"confirmed"`, `"tentative"`, `"cancelled"`) |
| `googletasks` | `waltz/sources/googletasks.py` | `"completed"` when `status.strip().lower() == "completed"`, else `"active"` | Raw Google Tasks `status` (`"needsAction"`, `"completed"`) |
| `linear` | `waltz/sources/linear.py` | `"archived"` if `archived`, else `"completed"` if `state_type.lower() == "completed"`, else `"cancelled"` if `state_type.lower() in {"canceled", "cancelled"}`, else `"active"` | Existing `"archived" if archived else state_type` (plus `state` for human label) |
| `notion` | `waltz/sources/notion.py` | `"archived"` if `archived` (`archived` or `in_trash`), else matched entry in `lifecycle_map` (case-insensitive on `status`), else omitted so kernel `status` fallback stays consistent for literal `"Completed"`/`"Cancelled"` statuses | Existing `"archived" if archived else status` (preserves user-defined status text) |
| `phone_reminders` | `waltz/sources/phone.py` | `"completed"` when `bool(raw.get("completed"))` or `str(raw.get("status") or "").strip().lower() == "completed"`, else `"active"` | Not emitted by `PhoneRemindersSource` |
| `phone_calendar` | `waltz/sources/phone.py` | `"cancelled"` when `str(raw.get("status") or "").strip().lower() in {"cancelled", "canceled"}`, else `"active"` | Not emitted by `PhoneCalendarSource` |
| `gmail` | `waltz/sources/gmail.py` | Omitted (defaults to `"active"` in kernel; messages are observation events) | Not emitted |
| Custom (`generic_*`) | `waltz/sources/item_mapping.py` | Matched entry in `lifecycle_map` (case-insensitive on extracted `status`); otherwise omitted so kernel infers from `metadata["status"]` via fallback | Extracted from `status_field` when non-empty; otherwise falls back to `"status"` then `"state"` |
| Kernel synthesis | `waltz/kernel/ingestion.py` | Both `_synthesize_deleted_item()` and `_synthesize_vanished_item()` set `lifecycle = "deleted"` | Keeps existing `status = "deleted"` / `"vanished"` (so triage and channel delivery still distinguish confirmed deletion from unverified disappearance) |

### Explicit `lifecycle_map` Contract (`notion` and `custom_sources`)

Only sources with user-defined status vocabularies need `lifecycle_map`: `NotionSource` among built-in connectors (where `Status`/`Select` properties hold arbitrary strings without group metadata on row responses) and `custom_sources` (`FieldMapping` shared by plain MCP, plugin, and generic connector sources). Fixed-vocabulary built-in sources (`googlecalendar`, `googletasks`, `linear`, `phone_reminders`, `phone_calendar`, `gmail`) derive `lifecycle` directly from upstream API fields and do not expose `lifecycle_map`.

- **Shape and defaults**: `lifecycle_map: dict[str, str] = {}` (optional; `None` normalizes to `{}`). Example: `{"Done": "completed", "완료": "completed", "Closed": "completed", "Won't Do": "cancelled"}`.
- **Matching**: Keys are stripped and normalized to lowercase (`key.strip().lower()`) during validation and adapter construction, then matched against `status.strip().lower()`. Matching sets `metadata["lifecycle"]` without modifying `metadata["status"]`.
- **Validation and bounds** (`validate_lifecycle_map()` in `waltz/sources/validation/rules.py`, called from `_validate_notion_config()` in `waltz/sources/validation/source_configs.py` and `validate_custom_sources()` in `waltz/sources/validation/custom_sources.py`):
  - `None` normalizes to `{}`. Otherwise must be a JSON object (`dict`) with at most `50` entries.
  - Each key must be a non-empty string (`<= 64` chars after strip). Case-insensitive duplicate keys (for example `"Done"` and `"done"`) raise `ValueError`.
  - Each value must pass `normalize_item_lifecycle()` (`"active"`, `"completed"`, `"cancelled"`, `"archived"`, `"deleted"`; US `"canceled"` normalizes to `"cancelled"`). Unknown values fail validation immediately.
- **Custom source `status_field`**: Add optional `status_field: str = ""` to `FieldMapping` (`waltz/sources/item_mapping.py`), `validate_custom_sources()` (`<= 128` chars), `waltz/kernel/models.py:_normalize_custom_sources()`, and `waltz/sources/registry.py:_parse_generic_source_spec()`. Fall back to `"status"` then `"state"` **only when `mapping.status_field == ""`**, matching `timestamp_field` semantics so an empty configured status field never reads an unrelated `"state"` field.
- **Persistence and UI round-trip safety**:
  - `waltz/kernel/models.py:_normalize_custom_sources()` MUST preserve `status_field` and normalized `lifecycle_map` on every `RouteConfig` load/save cycle (otherwise `RouteConfig.__post_init__()` strips them).
  - Desktop UI (`desktop/src/drafts.mjs`, `desktop/src/components/route-card/settingsValidation.mjs`, `desktop/src/components/route-card/NotionSourceSubpanel.mjs`, bundled to `desktop/plugin.js`) MUST preserve `source_configs.notion.lifecycle_map` (editable via `JsonObjectField` on Notion) and passthrough custom source fields (`kind`, `server`, `thread_field`, `participants_field`, `due_field`, `status_field`, `lifecycle_map`) when saving route settings via `PUT /routes/{route_id}`.
  - Expose `lifecycle_map` and `status_field` in `waltz/hermes_adapter/tool_schemas.py` (`_WALTZ_CONFIGURE_SCHEMA`) and `skills/hermes-waltz/SKILL.md`.
- **Precedence**: On `NotionSource`, `archived` / `in_trash` always takes precedence (`lifecycle = "archived"`) over `lifecycle_map`. On `custom_sources`, an explicit `lifecycle_map` match sets `metadata["lifecycle"]` directly instead of relying on kernel `status` fallback.

### Snapshot Hash Stability

Adding `metadata["lifecycle"]` MUST NOT alter `stable_fields` or `snapshot_hash` inputs for existing active items. Existing stored items stay `SILENT` across upgrade until their underlying upstream fields actually change. For `PhoneRemindersSource` and `PhoneCalendarSource` (which did not previously hash `completed` or `status`), include `"lifecycle": lifecycle` in `stable_fields` **only when `lifecycle != "active"`**: active items keep identical pre-M3 hashes while `active -> completed` and `active -> cancelled` transitions still emit a transition wake like every other source.

---

## 4. Unified Kernel Lifecycle Module (`waltz/kernel/lifecycle.py`)

Create a small pure-Python module `waltz/kernel/lifecycle.py` using only Python standard library modules (`collections.abc`, `typing`). It has zero imports from `waltz/sources/`, `hermes_cli`, or `gateway`, passes `mypy --strict`, and stays acyclic under `tests/waltz/kernel/test_import_graph.py` (including when imported by `waltz/kernel/models.py`).

### Types and Functions

```python
ItemLifecycle = Literal[
    "active",
    "completed",
    "cancelled",
    "archived",
    "deleted",
]

VALID_ITEM_LIFECYCLES: frozenset[str] = frozenset(
    {"active", "completed", "cancelled", "archived", "deleted"}
)

INACTIVE_ITEM_LIFECYCLES: frozenset[str] = frozenset(
    {"completed", "cancelled", "archived", "deleted"}
)
```

Use typed `dict[str, ItemLifecycle]` lookup maps internally so `mypy --strict` narrows return types without `typing.cast`:

1. **`normalize_item_lifecycle(value: Any) -> ItemLifecycle | None`**
   - Accepts a string, strips and lowercases it, and looks it up in `_LIFECYCLE_ALIASES: dict[str, ItemLifecycle]` (mapping all five canonical values plus `"canceled"` -> `"cancelled"`). Returns `None` for non-strings or unrecognized values.
2. **`extract_item_lifecycle(metadata: Mapping[str, Any] | None) -> ItemLifecycle`**
   - If `metadata` is not a `Mapping`, returns `"active"`.
   - Checks `normalize_item_lifecycle(metadata.get("lifecycle"))` first; if non-`None`, returns it directly.
   - Otherwise inspects `metadata.get("status")` (stripped, lowercased) via `_STATUS_FALLBACK_LIFECYCLES: dict[str, ItemLifecycle]`:
     - `"completed"` -> `"completed"`
     - `"cancelled"`, `"canceled"` -> `"cancelled"`
     - `"archived"` -> `"archived"`
     - `"deleted"`, `"removed"`, `"vanished"` -> `"deleted"`
     - Anything else (including `""`, `"confirmed"`, `"needsaction"`, `"started"`, custom strings) -> `"active"`.
3. **`is_item_inactive(metadata: Mapping[str, Any] | None) -> bool`**
   - Returns `extract_item_lifecycle(metadata) in INACTIVE_ITEM_LIFECYCLES`.

---

## 5. Consumer Policies and Transition Semantics

### Transition Wake vs. Subsequent Filtering

When an item transitions from `active` to an inactive lifecycle (`completed`, `cancelled`, `archived`, `deleted`):

1. **On the transition wake**: `snapshot_hash` changes across all sources (including `phone_reminders` and `phone_calendar` via their conditional `lifecycle != "active"` hash field) and `upsert_and_diff_events()` includes the item in `changed_items`. Triage, `auto_actions`, and the bound channel see both the raw `metadata["status"]` (when emitted) and `lifecycle` so the agent can react (for example cancelling a related follow-up timer or notifying the user).
2. **On all subsequent evaluations**: Once stored, `is_item_inactive(metadata)` filters the item out of active views so finished items stop cluttering briefs, reminders, and vanished-item scans.

### Kernel Consumer Matrix

| Consumer | File | Behavior for Inactive Items (`lifecycle != "active"`) |
| --- | --- | --- |
| **Daily Brief `upcoming_events` (live & stale fallback)** | `waltz/kernel/briefing.py` | Excluded via `is_item_inactive()` |
| **Daily Brief `active_inbox_items`** | `waltz/kernel/briefing.py` | Excluded via `is_item_inactive()` |
| **Triage `reference_context` (`upcoming_items` & `related_items`)** | `waltz/kernel/store/inbox.py` | Excluded via `is_item_inactive()` |
| **Future active item queries (`list_active_future_items`)** | `waltz/kernel/store/inbox.py` | Excluded via `is_item_inactive()` |
| **Vanished-item scan (`list_latest_poll_items`)** | `waltz/kernel/store/inbox.py` | Excluded via `is_item_inactive()` (already completed/archived items do not trigger redundant vanished refetches if they later leave the poll window) |
| **`remind_before` evaluation (`_evaluate_due_reminders`)** | `waltz/kernel/ingestion.py` | Excluded via `is_item_inactive()` (completing or archiving a task suppresses future lead-time alerts) |
| **`remind_before` persistence (`_persist_triage_remind_before`)** | `waltz/kernel/triage.py` | Guarded with `not is_item_inactive(matched.metadata)` so triage cannot attach new lead-time reminders to an already-inactive item |
| **Triage / `auto_actions` / Bound-channel payload** | `waltz/kernel/payload.py`, `waltz/kernel/triage.py` | Preserves raw `metadata["status"]` verbatim on changed items; does not strip display status |

### Cleanup and Compact Reference Parity

- Remove `_INACTIVE_ITEM_STATUSES` and `_is_inactive_item_status()` from `waltz/kernel/store/inbox.py`; call `is_item_inactive()` from `waltz.kernel.lifecycle`.
- Remove `_INACTIVE_ITEM_STATUSES` and `_is_inactive_item_metadata()` from `waltz/kernel/ingestion.py` and call `is_item_inactive()` from `waltz.kernel.lifecycle` in `briefing.py`, `ingestion.py`, and `triage.py`.
- In `waltz/kernel/store/inbox.py` (`_compact_reference_item()`), copy bounded `status` (`[:80]`) and normalized `lifecycle` (when explicitly present in `metadata`) so stale cached fallback entries in `_collect_cached_fallback_upcoming()` preserve display `status` and respect explicit `lifecycle: "active"` overrides. `_sanitize_brief_upcoming_entry()` in `waltz/kernel/briefing.py` continues emitting `status` (not internal `lifecycle`) in the final Daily Brief output.

---

## 6. Verification Plan

When implementing this design, add or update unit and integration tests covering:

- **`waltz/kernel/lifecycle.py`**:
  - `normalize_item_lifecycle()` and `extract_item_lifecycle()` with explicit `lifecycle` precedence over `status` (including `"canceled"` -> `"cancelled"` and explicit `lifecycle: "active"` overriding `status: "completed"`).
  - Fallback inference from `status` (case-insensitive, whitespace-trimmed) for `"completed"`, `"cancelled"`, `"canceled"`, `"archived"`, `"deleted"`, `"removed"`, `"vanished"` (mapped to `"deleted"`), and unknown/custom strings defaulting to `"active"`.
  - `is_item_inactive()` returns `False` only for `"active"`.
- **Kernel consumers**:
  - Completed Google Tasks and archived Linear/Notion items are excluded from Daily Brief `upcoming_events` (live and stale fallback), `active_inbox_items`, `build_reference_context()`, `list_active_future_items()`, `list_latest_poll_items()`, and `_evaluate_due_reminders()` / `_persist_triage_remind_before()`.
  - Transition from `active` to `completed`/`archived`/`cancelled` still emits a changed item on the transition wake with raw `metadata["status"]` intact for triage/payload delivery.
- **Source adapters, `RouteConfig` normalization, validation, and Desktop UI**:
  - `GoogleCalendarSource`, `GoogleTasksSource`, `LinearSource`, `NotionSource`, `PhoneRemindersSource`, and `PhoneCalendarSource` emit expected `lifecycle` values while preserving raw `status` and identical `snapshot_hash` for active items (and verifying that `PhoneRemindersSource`/`PhoneCalendarSource` change `snapshot_hash` on `active -> completed`/`cancelled` transitions).
  - `NotionSource` and `FieldMapping` (`normalize_mapped_items()`) apply `lifecycle_map` case-insensitively (including non-ASCII labels such as `"완료"`), honor `status_field` on `custom_sources` without falling back to `"state"` when `status_field` is explicitly set, keep Notion `archived`/`in_trash` precedence, and reject invalid lifecycle values, case-insensitive duplicate keys, or oversized maps in `source_configs.py` and `custom_sources.py`.
  - `RouteConfig` (`waltz/kernel/models.py:_normalize_custom_sources()`) preserves `status_field` and `lifecycle_map` across `apply_route_update()` and SQLite round-trips.
  - Desktop UI (`desktop/tests/routeCardSettingsValidation.test.mjs`) preserves `notion.lifecycle_map` and `custom_sources.{status_field, lifecycle_map}` across `buildRouteSettingsPayload()`, and `node scripts/build_desktop_plugin.mjs --check` passes.
- **Static checks**:
  - `ruff check .`, `ruff format --check .`, `mypy --strict`, `make js-check`, `tests/waltz/kernel/test_import_graph.py`, and `pytest -rs`.
