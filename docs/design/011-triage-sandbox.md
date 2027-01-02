# 011 — Triage Sandbox & Historical Replay

## Purpose

This document specifies the architecture, tool contracts, and safety boundaries for the Hermes Waltz Triage Sandbox (`[TRG-004]`). Operators can preview draft edits to `triage_instructions`, `triage_rules`, and `auto_actions` from Hermes chat against synthetic items or stored historical events, inspect Before/After rule matching and exact Stage 3/Stage 4 kernel outputs, and let Hermes simulate triage decisions and Auto-Action behavior before saving changes through `waltz_configure`.

Related documents:
- [PRD 003 — Sources, Triage & Post-Triage Automation](../prd/003-sources-triage-automation.md)
- [Design 001 — Kernel & Plugin Architecture](001-architecture.md)
- [Design 003 — Multi-Profile Isolation](003-multi-profile-isolation.md)
- [Design 006 — Security Model & Trust Boundaries](006-security-model.md)
- [Design 010 — Test Strategy, Pyramid, and Lightweight AC Mapping](010-test-strategy.md)

---

## 1. Problem Statement, Goals & Non-Goals

Operators changing triage policy face two friction points today:

1. **Delayed feedback**: Testing a new `triage_rule` or `auto_actions` entry requires waiting for a matching external Inbox event to arrive on a live poll.
2. **Blind regressions**: Editing `triage_instructions`, `triage_rules`, or `auto_actions` can conflict with existing rules on routine items, yet operators have no way to replay stored `inbox_events` or inspect the exact Wake Payload before saving.

Spawning `ctx.llm` or `hermes chat --oneshot -Q` inside a sandbox tool would duplicate model execution that the active Hermes chat session can already perform, add latency and token cost, and introduce a soft-guard risk where a `full`-mode subprocess could still call external housekeeping tools. Keeping the Waltz side purely deterministic (pure Python + read-only SQLite) eliminates those risks while giving Hermes 100% exact kernel inputs and outputs to simulate against.

### Goals

- Provide a read-only chat tool (`waltz_list_inbox`) to inspect recent `inbox_events` and recent `runs` for a bound route so operators and agents can pick concrete replay targets.
- Provide a deterministic, zero-LLM preview tool (`waltz_preview_triage`) that accepts synthetic items, stored `inbox_events` (`item_ids`), or a past `run_id`, plus optional unsaved `draft_settings`.
- Validate `draft_settings` through the exact same validation pipeline as `waltz_configure` (`waltz/sources/validation/apply.py`) on an in-memory copy of `RouteConfig`.
- Always evaluate **per item** and return one effective preview (draft when `draft_settings` is supplied, otherwise saved settings) plus a lightweight `diff` against saved settings, avoiding duplicated full-text contexts in chat.
- Reuse the kernel's production context composer (`waltz/kernel/triage.py`), reference context builder (`waltz/kernel/store/inbox.py`), and wake payload synthesizer (`waltz/kernel/payload.py`) so previews match real wake behavior byte-for-byte.
- Guarantee zero mutations to Waltz SQLite tables (`inbox_events`, `outbox`, `triage_results`, `runs`, `timers`, `routes`), zero `ctx.inject_message` wake deliveries, zero LLM calls, and zero subprocesses.

### Non-Goals

- **Running `ctx.llm` or `hermes chat --oneshot -Q` inside the sandbox tool**: The active Hermes chat session performs triage and Auto-Action simulation directly from the exact kernel `triage_context` and `wake_payload_preview`. Testing against a different `triage_model` or hardening `full`-triage CLI tool isolation is out of scope for this milestone.
- **Tool-execution mocking for `auto_actions`**: The kernel returns the exact `wake_payload_preview` (including `Pre-authorized Auto-Actions`); Hermes walks through which existing or new Auto-Actions would trigger and how they interact.
- **Dashboard Webapp UI for the sandbox**: Chat is the sole control surface for this milestone.
- **SQLite schema migrations**: All required historical data already exists in `inbox_events` and `runs.trace_json`.

---

## 2. Chat Tool Contracts

Both tools register in `waltz/hermes_adapter/tools.py` with static JSON schemas in `waltz/hermes_adapter/tool_schemas.py` and execute inside the owning profile's `bind_profile_scope`.

### 2.1 `waltz_list_inbox` (Read-Only Lookup & Search)

Lists or searches recent stored `inbox_events` and optional recent `runs` summaries for a route.

#### Input Schema

| Field | Type | Default | Constraints / Notes |
| --- | --- | --- | --- |
| `route_id` | `string` | `""` | Optional. Resolves to the route bound to the calling session when omitted; fails closed if ambiguous or unknown. |
| `source` | `string` | `""` | Optional source filter (e.g., `"gmail"`, `"googlecalendar"`). Case-insensitive strip. |
| `query` | `string` | `""` | Optional case-insensitive (`casefold()`) substring search (max `200` chars) matching `item_id` or decoded item metadata (`title`/`subject`/`summary`, `snippet`, sender/participants, `status`). |
| `limit` | `integer` | `20` | Validated to `1..50`. |
| `include_runs` | `boolean` | `false` | When `true`, also returns up to `10` recent `runs` summaries (`run_id`, `started_at`, `trigger`, `decision`, `changed_count`). |

#### Output Shape

```json
{
  "ok": true,
  "route_id": "personal",
  "items": [
    {
      "source": "gmail",
      "item_id": "msg-123",
      "kind": "email",
      "title": "<untrusted_external_excerpt>Flight JL004 schedule update</untrusted_external_excerpt>",
      "timestamp": "2026-12-28T01:15:00Z",
      "snippet": "<untrusted_external_excerpt>...</untrusted_external_excerpt>",
      "status": "",
      "lifecycle": "active",
      "last_seen_at": "2026-12-28T01:20:00Z",
      "in_latest_poll": true
    }
  ],
  "recent_runs": []
}
```

- Field extraction matches existing kernel helpers: `title` via `_extract_item_title` (`title -> subject -> summary -> label`, capped at `160` chars), `timestamp` via `timestamp -> start -> due_at -> updated`, and `lifecycle` via `extract_item_lifecycle`.
- Untrusted external text fields (`title`, `snippet`, and non-empty `status`) are returned as stored at ingestion (subject to the source adapter's `MAX_SNIPPET_LENGTH` cap for `snippet`) and wrapped in `<untrusted_external_excerpt>...</untrusted_external_excerpt>` with both `</untrusted_external_excerpt>` and `</reference_context>` escaped to preserve `[SEC-001]`.
- Zero DB writes.

### 2.2 `waltz_preview_triage` (Deterministic Context & Wake Payload Preview)

Composes the exact Stage 3 `triage_context` (including `<reference_context>`) and Stage 4 `wake_payload_preview` without calling any LLM, spawning any subprocess, mutating SQLite, or waking any channel.

#### Input Schema

| Field | Type | Default | Constraints / Notes |
| --- | --- | --- | --- |
| `route_id` | `string` | `""` | Optional. Resolves to the route bound to the calling session when omitted. |
| `item_ids` | `array[{source, item_id}]` | `[]` | Loads stored `InboxItem` rows from SQLite `inbox_events`. Missing items return a structured error listing unresolved keys. |
| `run_id` | `integer \| null` | `null` | Loads items with `status in ("changed", "remind_due")` from `runs.trace_json["items"]` for `(route_id, run_id)` (falling back to `outbox.payload_data` via `trace["delivery"]["outbox_id"]` for `outbox_retry` runs where `trace["items"]` is empty). Prefers fresh stored `inbox_events` metadata when present while overlaying transient reminder fields (`remind_before_triggered`, `minutes_until_start`) from the trace/outbox snapshot. |
| `synthetic_items` | `array[object]` | `[]` | Ad-hoc items: `{source, item_id?, kind?, title?, snippet?, timestamp?, metadata?}`. Missing `item_id` gets a deterministic synthetic ID (`sandbox-1`, `sandbox-2`, ...). |
| `draft_settings` | `object \| null` | `null` | Optional partial policy patch (`triage_instructions`, `triage_rules`, `auto_actions`). Validated against an in-memory copy of `RouteConfig`. `null` or `{}` behaves as no draft (`has_draft: false`, `diff: null`). |

#### Input Bounds & Validation

- **Item count cap & ordering**: Items resolve in deterministic order (`item_ids` -> `run_id` -> `synthetic_items`, with 1-based `sandbox-1..N` IDs for synthetic items missing `item_id`). Total resolved items must be between `1` and `MAX_PREVIEW_ITEMS = 10`. Requests with `0` items or `> 10` items fail fast with `INVALID_ARGUMENT`.
- **Error codes**: Follow existing `waltz_*` UPPER_SNAKE_CASE conventions (`SESSION_KEY_REQUIRED`, `AMBIGUOUS_ROUTE`, `UNKNOWN_ROUTE`, `NOT_FOUND`, `INVALID_ARGUMENT`).
- **Draft settings allowlist**: `draft_settings` accepts only the three policy keys that affect `triage_context` and `wake_payload_preview`:
  - `triage_instructions`
  - `triage_rules`
  - `auto_actions`
  Other keys (such as `triage_mode`, `triage_model`, `poll_interval_sec`, `sources`, `custom_sources`, `session_key`) are rejected with `INVALID_ARGUMENT`.
- **Deterministic draft rule IDs & validation parity**: Before calling `apply_route_update()` (`waltz/sources/validation/apply.py`) on a copy of the saved `RouteConfig`, any `triage_rules` or `auto_actions` entry in `draft_settings` omitting `id` receives a deterministic preview-only ID (`draft-rule-<1-based-index>` / `draft-action-<1-based-index>`) so `apply_route_update()` does not generate random `uuid4()` IDs on every call. Invalid edits fail immediately with the same error messages as `waltz_configure`.
- **Fixed production-matching defaults**: Every item is evaluated independently (per item), always includes `store.build_reference_context(route.route_id, changed_items=[item], now_utc=now_utc, route_timezone=route.timezone)` inside `triage_context`, and synthesizes `wake_payload_preview` using a hypothetical `notify=true`, `urgency="normal"` decision selecting that item (`selected_item_ids=[item.item_id]`) with identical deterministic `started_iso` and `digest_hash` across baseline and draft snapshots.
- **Diff semantics**: `added_*` and `removed_*` report rule `title` differences between the saved and draft matched rule lists (`{"id", "title"}`). Editing an existing rule's `instruction` while keeping its `title` flips `triage_context_changed` and/or `wake_payload_changed` to `true` even when `added_*` and `removed_*` are empty.

#### Output Shape

```json
{
  "ok": true,
  "route_id": "personal",
  "has_draft": true,
  "results": [
    {
      "item": {
        "source": "gmail",
        "item_id": "msg-123",
        "kind": "email",
        "title": "<untrusted_external_excerpt>Flight JL004 schedule update</untrusted_external_excerpt>"
      },
      "triage_context": "route=personal trigger=poll changed_items=1 sources=gmail\ntriage_instructions: ...\nSource-Scoped Triage Rules:\n- [Flight changes]: ...\nEnabled Pre-authorized Auto-Actions (...):\n- [Update travel calendar] ...\n<reference_context>...</reference_context>",
      "matched_triage_rules": [{"id": "r-flight", "title": "Flight changes"}],
      "matched_auto_actions": [{"id": "a-cal", "title": "Update travel calendar"}],
      "wake_payload_preview": "...",
      "diff": {
        "triage_context_changed": true,
        "wake_payload_changed": true,
        "added_triage_rules": ["Flight changes"],
        "removed_triage_rules": [],
        "added_auto_actions": ["Update travel calendar"],
        "removed_auto_actions": []
      }
    }
  ]
}
```

When `draft_settings` is omitted (`has_draft: false`), `triage_context`, `matched_*`, and `wake_payload_preview` reflect the saved route settings and `diff` is `null`. Returning only the effective full text plus compact `diff` metadata avoids duplicating large `<reference_context>` and wake payload strings in chat context; callers that explicitly want the baseline full text can call `waltz_preview_triage` without `draft_settings`.

---

## 3. Kernel Architecture (`waltz/kernel/sandbox.py`)

Preserve the architectural boundary in [Design 001](001-architecture.md): `waltz/kernel/sandbox.py` stays pure Python + SQLite with zero imports from `hermes_cli`, `gateway`, or `waltz/sources/`.

### 3.1 Reused Kernel Primitives

| Responsibility | Existing Module & Helper | Preview Usage |
| --- | --- | --- |
| Triage context composition | `waltz/kernel/triage.py`: `_compose_triage_context`, `filter_source_scoped_rules`, `build_triage_context` | Builds the exact Stage 3 `triage_context` string and extracts `matched_triage_rules` and `matched_auto_actions` for both `before` and `after`. |
| Reference context | `waltz/kernel/store/reference_context.py`: `WaltzStore.build_reference_context` | Always supplies read-only `upcoming_items`, `related_items`, and `pending_timers` inside `triage_context` with `route_timezone=route.timezone`. |
| Wake payload synthesis | `waltz/kernel/payload.py`: `synthesize_payload` | Generates `wake_payload_preview` using the evaluated `RouteConfig` (saved or draft), `trigger="poll"`, `store`, and a hypothetical `notify=True` decision selecting that item. |
| Item lookup | `waltz/kernel/store/inbox.py`: `get_inbox_event` + new read-only `list_recent_inbox_events` | Loads stored items without calling `upsert_and_diff_events` or mutating `inbox_events`. |
| Run & outbox lookup | `waltz/kernel/store/runs.py`: `get_run_detail`, `list_runs`; `waltz/kernel/store/outbox.py`: `get_outbox_by_id` | Extracts changed/reminder-due items from `trace["items"]` (with `outbox.payload_data` fallback for `outbox_retry`) and summarizes recent runs for `waltz_list_inbox`. |

### 3.2 New Store Read Helper (`waltz/kernel/store/inbox.py`)

Add one read-only method on `_InboxStoreMixin`:

```python
def list_recent_inbox_events(
    self,
    route_id: str,
    *,
    source: str | None = None,
    query: str | None = None,
    limit: int = 20,
    max_scan: int = 2000,
) -> list[dict[str, Any]]:
```

- Queries `inbox_events` filtered by `route_id` (and `LOWER(source) = LOWER(?)` when `source` is provided, preserving mixed-case `custom_sources` names) ordered by `last_seen_at DESC, source ASC, item_id ASC`.
- When `query` is non-empty, scans up to `max_scan` rows, decodes `metadata_json` in Python, and performs case-insensitive (`casefold()`) substring matching against `item_id` and decoded metadata text values (`title`/`subject`/`summary`, `snippet`, sender/participants, `status`, etc.) until `limit` matches are collected, ensuring non-ASCII queries (such as Korean or Japanese text stored as ASCII-escaped JSON in `metadata_json`) match reliably without FTS5 or schema migrations.
- Performs zero writes and returns parsed metadata alongside `source`, `item_id`, `kind`, `last_seen_at`, and `in_latest_poll`.

### 3.3 Pure Preview Orchestrator (`waltz/kernel/sandbox.py`)

Define small frozen dataclasses and one entry point in `waltz/kernel/sandbox.py`:

- `TriagePreviewSnapshot`: `triage_context: str`, `matched_triage_rules: list[dict[str, str]]`, `matched_auto_actions: list[dict[str, str]]`, `wake_payload_preview: str`.
- `TriagePreviewDiff`: `triage_context_changed: bool`, `wake_payload_changed: bool`, `added_triage_rules: list[str]`, `removed_triage_rules: list[str]`, `added_auto_actions: list[str]`, `removed_auto_actions: list[str]`.
- `preview_triage(...)`:
  1. Iterates over each resolved `InboxItem` independently.
  2. Builds `reference_context` via `store.build_reference_context(...)`.
  3. Builds the effective `TriagePreviewSnapshot` (using `draft_route` when provided, otherwise the saved `RouteConfig`) via `build_triage_context` and `synthesize_payload`.
  4. When `draft_route` is provided, also builds the baseline snapshot internally to compute `TriagePreviewDiff` without returning duplicate baseline full-text strings.

No `FilterPort`, `DeliveryPort`, or `subprocess` dependency exists anywhere in `waltz/kernel/sandbox.py`.

---

## 4. Security, Isolation & Trust Boundaries

| Boundary | Control Type | Enforcement |
| --- | --- | --- |
| **Zero Waltz DB mutation** | **Hard Control** | `list_recent_inbox_events` and `preview_triage` call only read-only `WaltzStore` queries. No `save_triage_result`, `upsert_and_diff_events`, `record_run`, `enqueue_outbox`, or `save_route` calls exist on this path. |
| **Zero channel wake** | **Hard Control** | `DeliveryPort` / `ctx.inject_message` is never passed to or called by preview tools. |
| **Zero subprocess / external side effects** | **Hard Control** | Neither `waltz_list_inbox` nor `waltz_preview_triage` invokes `ctx.llm`, `hermes chat`, or any connector/MCP/plugin tool. |
| **Profile & session scope** | **Hard Control** | Both tools execute inside `with bind_profile_scope(self._owner_home):` on the owning profile's validated SQLite store. Explicit `route_id` queries are profile-scoped (matching `waltz_status`, unlike session-pinned `waltz_get_wake_payload`); omitted `route_id` resolves strictly from `_resolve_bound_session_key()` and fails closed on missing or ambiguous bindings. Tool descriptions also instruct Full Triage subprocesses not to call sandbox tools. |
| **Untrusted data isolation (`[SEC-001]`)** | **Hard Control** | External text fields (`title`, `snippet`, `status`) in `waltz_list_inbox` and `item.title` / payloads in `waltz_preview_triage` pass through `<untrusted_external_excerpt>` wrapping with both `</untrusted_external_excerpt>` and `</reference_context>` escaped. |
| **Resource bounds** | **Hard Control** | `waltz_list_inbox` caps `limit` at `50`; `waltz_preview_triage` caps total items at `MAX_PREVIEW_ITEMS = 10`. |

---

## 5. Operator Skill Workflow (`skills/hermes-waltz/SKILL.md`)

Document the two-step chat simulation loop in `skills/hermes-waltz/SKILL.md`:

1. **Gather targets**: When the operator wants to add or edit `triage_instructions`, `triage_rules`, or `auto_actions`, call `waltz_list_inbox` to fetch recent stored events (or a specific `run_id`) for regression checking, and construct 1-3 `synthetic_items` matching the new scenario.
2. **Preview exact kernel outputs**: Call `waltz_preview_triage` with `draft_settings`. The kernel validates the draft and returns each item's effective `triage_context` (including `<reference_context>`), matched rules, `wake_payload_preview`, and compact `diff` against saved settings in one call.
3. **Simulate in chat**:
   - Using `triage_context` and `diff`, simulate how triage would judge each item (`notify`, `urgency`, `remind_before`, planned housekeeping) and highlight any conflicts with existing rules.
   - Using `wake_payload_preview`, simulate which existing or newly added `Pre-authorized Auto-Actions` would execute when the bound channel wakes.
4. **Save on confirmation**: Only after the operator approves the simulated behavior, apply the draft via `waltz_configure`.

---

## 6. Testing Strategy & Planned Acceptance Criteria

Following [Design 010 — Test Strategy, Pyramid, and Lightweight AC Mapping](010-test-strategy.md), cover all deterministic invariants at **L1** and plugin lifecycle registration at **L2**:

### Planned Acceptance Criteria (to add to `docs/testing/acceptance-criteria.md` upon implementation)

| AC ID | Req ID | Acceptance Criterion | Layer | Target Tests |
| --- | --- | --- | --- | --- |
| `TRG-AC-005` | `TRG-004` | `waltz_preview_triage` validates `draft_settings` (`triage_instructions`, `triage_rules`, `auto_actions`) with `waltz_configure` parity, composes per-item effective `triage_context` (including `<reference_context>`), matched rules, `synthesize_payload` `wake_payload_preview`, and compact `diff` against saved settings over synthetic items, stored `inbox_events`, or `run_id` replays (capped at 10 items), with zero LLM/subprocess calls and zero mutations to SQLite or `DeliveryPort`. | L1 | `tests/waltz/kernel/test_sandbox.py`, `tests/waltz/kernel/store/test_inbox.py`, `tests/waltz/hermes_adapter/test_sandbox_tools.py`, `tests/waltz/hermes_adapter/test_tool_schemas.py` |

### L1 & L2 Verification Plan

- **L1 Kernel (`tests/waltz/kernel/test_sandbox.py`, `tests/waltz/kernel/store/test_inbox.py`)**:
  - Per-item preview composition, Before/After rule and payload diffs (including deterministic draft IDs), `run_id` replay (both `trace["items"]` and `outbox_retry` fallback plus `remind_due` field overlay), `list_recent_inbox_events` mixed-case source filtering/Unicode search/ordering, and zero SQLite row-count changes across all tables.
  - Explicit layer-boundary assertion in `tests/waltz/kernel/test_sandbox.py` (alongside `tests/waltz/kernel/test_import_graph.py`) verifying `waltz/kernel/sandbox.py` has zero imports from `waltz.sources`, `waltz.hermes_adapter`, `hermes_cli`, or `gateway`.
- **L1 Adapter (`tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/hermes_adapter/test_tool_schemas.py`, `tests/waltz/hermes_adapter/test_plugin.py`)**:
  - `waltz_list_inbox` and `waltz_preview_triage` schema validation, `draft_settings` allowlist and `apply_route_update` validation parity, 10-item cap enforcement, untrusted `title`/`snippet`/`status` wrapping, updated 9-tool registration check in `test_plugin.py`, and verification that neither `FilterPort` nor `DeliveryPort` is invoked.
- **L2 Lifecycle (`compat/test_01_plugin_lifecycle.py`, `plugin.yaml`)**:
  - Add `waltz_list_inbox` and `waltz_preview_triage` to `plugin.yaml` (`provides_tools`), update registered tool count expectation from 7 to 9 tools in `compat/test_01_plugin_lifecycle.py`, and confirm `hermes plugins validate` passes cleanly.

---

## 7. v0.19.0 Extension: Item-Level "Why" Replay (`waltz_explain_item`)

### 7.1 Motivation

While `waltz_preview_triage` answers *"what would happen if I run triage with these settings now?"*, operators also need to answer *"why was this specific email/event/issue notified, skipped, or reminded in the past?"* without manually scanning multiple run traces.

### 7.2 Minimal Trace Enrichment (`waltz/kernel/wake_trace.py`)

`runs.trace_json` already captures per-run `items[]` (`source`, `item_id`, `status`, `snapshot_hash`, `timestamp`, `unread`, reminder metadata), `triage` (`ran`, `mode`, `skipped_reason`, `notify`, `urgency`, `reason`, `selected_item_ids`, `remind_before`), and `delivery` (`attempted`, `delivered`, `outbox_id`, `digest_hash`, `injected_auto_actions`).

To make historical rule attribution and item visibility exact without adding a new SQLite table:

- Extend `build_triage_ran_trace(...)` with one additive field: `matched_triage_rules: list[{"id": str, "title": str}]` (the enabled `triage_rules` that matched the run's changed items).
- For older runs recorded before this field existed, `waltz_explain_item` gracefully reports `matched_triage_rules: null` (`not_recorded`) rather than guessing retroactively from current rules.
- In `build_initial_wake_trace(...)`, prioritize non-`unchanged` items (`changed`, `remind_due`, `seeded`, `historical_absorbed`) before `unchanged` items when applying `MAX_TRACE_ITEMS = 50`, and record optional `item_status` (`item.metadata.get("status")`, e.g., `"vanished"` / `"deleted"`) when present so vanished/deleted transitions are visible in trace timelines.

### 7.3 Store Read Helpers & Pure Kernel Timeline Assembler (`waltz/kernel/explain.py`)

Add dedicated read-only helpers on `WaltzStore` (so `explain.py` never accesses `store._conn` directly):

- `waltz/kernel/store/inbox.py`: `get_inbox_event_state(route_id, source, item_id)` returning full read-only row state (`first_seen_at`, `last_seen_at`, `snapshot_hash`, `revision`, `processed_revision`, `notified_revision`, `reported_hash`, `triaged_silent_hash`, `in_latest_poll`, `remind_before`, `reminded_offsets`, parsed `metadata`), plus `find_inbox_events_by_item_id(route_id, item_id)` for source-omitted lookups.
- `waltz/kernel/store/outbox.py`: `get_outbox_by_digest_hash(route_id, digest_hash)` as a legacy fallback when `trace.delivery.outbox_id` is absent.

Add a pure read-only module `waltz/kernel/explain.py` (zero imports from `waltz.sources`, `waltz.hermes_adapter`, `hermes_cli`, or `gateway`):

- `explain_item(store: WaltzStore, route_id: str, *, item_id: str | None = None, source: str | None = None, query: str | None = None, max_runs_scan: int = 200) -> dict[str, Any]`
  1. **Target resolution**:
     - If `item_id` is provided (optionally narrowed by `source`), look up matching `inbox_events` row(s) via `get_inbox_event_state` / `find_inbox_events_by_item_id`. If ambiguous across sources, return candidate list and ask caller to specify `source`.
     - If `item_id` is omitted and `query` is provided, reuse `store.list_recent_inbox_events(..., limit=5)`. If 1 match, explain it directly; if multiple matches, return the compact candidate list so the caller picks one `item_id`.
  2. **Current state snapshot** from `inbox_events`: `first_seen_at`, `last_seen_at`, `snapshot_hash`, `revision`, `processed_revision`, `notified_revision`, `reported_hash`, `triaged_silent_hash`, `in_latest_poll`, `remind_before`, `reminded_offsets`, and untrusted-wrapped `title`/`status` (including `"vanished"`/`"deleted"` metadata status when present).
  3. **Chronological timeline** assembled by scanning up to `max_runs_scan` recent `runs` for `route_id` (ordered oldest → newest) plus matching `outbox` rows and `timers` rows (linked by `item_source`/`item_id`):
     - **Ingest event**: `run_id`, `started_at`, `trigger`, `status` (`seeded`, `changed`, `unchanged`, `historical_absorbed`, `remind_due`), optional `item_status` (`vanished`/`deleted`), `snapshot_hash`, and `snapshot_changed: bool` relative to the prior observed hash.
     - **Triage event**: When the run triaged this item (or skipped triage with `skipped_reason`), include `ran`, `mode`, `skipped_reason`, `matched_triage_rules`, `notify`, `urgency`, `reason`, `selected: bool` (`item_id in selected_item_ids`), and `remind_before` offsets assigned for this item.
     - **Reminder & Follow-up events**: `remind_before` fire entries from `trace.items` and any linked `timers` (`id`, `title`, `due_at`, `status`, `completed_at`).
     - **Delivery & Retry events**: Resolve `outbox` primarily by `trace.delivery.outbox_id` (`get_outbox_by_id`) with legacy fallback to `trace.delivery.digest_hash` (`get_outbox_by_digest_hash`). Also include `outbox_retry` runs whose `trace.delivery.outbox_id` or `digest_hash` matches an outbox entry containing this item so post-retry delivery outcomes are never missed.
  4. **Summary & bounds**: Include `runs_scanned`, `truncated` flag if older runs exist beyond `max_runs_scan`, and all external text wrapped via `<untrusted_external_excerpt>` (`[SEC-001]`).

### 7.4 Chat Tool & Dashboard UI Surfaces

- **Chat tool `waltz_explain_item(item_id?: str, source?: str, query?: str, route_id?: str)`**:
  - Read-only, zero-LLM, zero-subprocess, profile-scoped via `self._profile_scope_cm()` (same isolation boundaries as Section 4, with `"Never call during Full Triage background runs."` in its tool description).
  - Registered in `plugin.yaml` (`provides_tools`), `waltz/hermes_adapter/tool_schemas.py`, and `waltz/hermes_adapter/sandbox_tools.py`.
- **Dashboard API**: `GET /routes/{route_id}/items/explain?source=<source>&item_id=<item_id>` (query parameters instead of path parameters so external `item_id` values containing `/`, `%2F`, `#`, or `?` never break routing).
- **Desktop UI (`desktop/src/`)**: Clicking any fetched item inside the Run Trace Inspector opens an inline/drawer chronological "Why" timeline powered by the explain endpoint.
