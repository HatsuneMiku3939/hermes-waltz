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
- Default to **per-item preview** (`per_item: true`) and **Before vs. After comparison** (when `draft_settings` is supplied) so rule matching and wake payload differences on individual items stay clear.
- Reuse the kernel's production context composer (`waltz/kernel/triage.py`), reference context builder (`waltz/kernel/store/inbox.py`), and wake payload synthesizer (`waltz/kernel/payload.py`) so previews match real wake behavior byte-for-byte.
- Support an optional `simulated_decision` input (`urgency`, `reason`, `selected_item_ids`, `remind_before`) so Hermes can also preview `wake_payload_preview` for a specific multi-item selection or simulated triage verdict.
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
| `query` | `string` | `""` | Optional case-insensitive substring search (max `200` chars) matching `item_id` or stored item metadata (`title`, `snippet`, sender/participants, `status`). Wildcards (`%`, `_`) are escaped as literals. |
| `limit` | `integer` | `20` | Validated to `1..50`. |
| `include_runs` | `boolean` | `false` | When `true`, also returns up to `10` recent `runs` summaries (`run_id`, `started_at`, `decision`, `changed_count`). |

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
      "title": "Flight JL004 schedule update",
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

- External text fields returned for inspection (`snippet`) are returned as stored at ingestion (subject to the source adapter's `MAX_SNIPPET_LENGTH` cap) and wrapped/escaped to preserve `[SEC-001]`.
- Zero DB writes.

### 2.2 `waltz_preview_triage` (Deterministic Context & Wake Payload Preview)

Composes the exact Stage 3 `triage_context` (including `<reference_context>`) and Stage 4 `wake_payload_preview` without calling any LLM, spawning any subprocess, mutating SQLite, or waking any channel.

#### Input Schema

| Field | Type | Default | Constraints / Notes |
| --- | --- | --- | --- |
| `route_id` | `string` | `""` | Optional. Resolves to the route bound to the calling session when omitted. |
| `item_ids` | `array[{source, item_id}]` | `[]` | Loads stored `InboxItem` rows from SQLite `inbox_events`. Missing items return a structured error listing unresolved keys. |
| `run_id` | `integer \| null` | `null` | Loads `changed_events` from `runs.trace_json` for `(route_id, run_id)` (preferring fresh stored `inbox_events` metadata when present, falling back to the trace snapshot). |
| `synthetic_items` | `array[object]` | `[]` | Ad-hoc items: `{source, item_id?, kind?, title?, snippet?, timestamp?, metadata?}`. Missing `item_id` gets a deterministic synthetic ID (`sandbox-1`, `sandbox-2`, ...). |
| `draft_settings` | `object \| null` | `null` | Optional partial route-settings patch (`triage_instructions`, `triage_rules`, `auto_actions`, `triage_mode`, `triage_model`, `triage_provider`, `triage_timeout_sec`). Validated against an in-memory copy of `RouteConfig`. |
| `per_item` | `boolean` | `true` | `true`: previews each item independently (1 unit = 1 item). `false`: previews all resolved items together as one wake batch. |
| `include_reference_context` | `boolean` | `true` | Includes read-only `store.build_reference_context(...)` (upcoming items, related threads, pending timers) inside `triage_context`, matching production Stage 3. |
| `simulated_decision` | `object \| null` | `null` | Optional simulated triage verdict `{urgency?, reason?, selected_item_ids?, remind_before?}` used when synthesizing `wake_payload_preview`. When omitted, defaults to a hypothetical `notify=true`, `urgency="normal"` decision selecting all items in the unit (which is exact for single-item previews). |

#### Input Bounds & Validation

- **Item count cap**: Total resolved items across `item_ids`, `run_id`, and `synthetic_items` must be between `1` and `MAX_PREVIEW_ITEMS = 10`. Requests with `0` items or `> 10` items fail fast.
- **Draft settings allowlist**: `draft_settings` accepts only triage-relevant and wake-relevant keys:
  - `triage_instructions`
  - `triage_rules`
  - `auto_actions`
  - `triage_mode`
  - `triage_model`
  - `triage_provider`
  - `triage_timeout_sec`
  Other keys (such as `poll_interval_sec`, `sources`, `custom_sources`, `session_key`) are rejected with a clear validation error.
- **Validation parity**: `draft_settings` is merged onto a deep copy of the saved `RouteConfig` via `apply_route_update()` (`waltz/sources/validation/apply.py`) in memory only. Invalid edits fail immediately with the same error messages as `waltz_configure`.

#### Output Shape

```json
{
  "ok": true,
  "route_id": "personal",
  "evaluation_unit": "per_item",
  "has_draft": true,
  "results": [
    {
      "unit_id": "gmail:msg-123",
      "items": [
        {
          "source": "gmail",
          "item_id": "msg-123",
          "kind": "email",
          "title": "Flight JL004 schedule update"
        }
      ],
      "before": {
        "triage_context": "route=personal trigger=poll changed_items=1 sources=gmail\ntriage_instructions: ...\n<reference_context>...</reference_context>",
        "matched_triage_rules": [],
        "matched_auto_actions": [],
        "wake_payload_preview": "..."
      },
      "after": {
        "triage_context": "route=personal trigger=poll changed_items=1 sources=gmail\ntriage_instructions: ...\nSource-Scoped Triage Rules:\n- [Flight changes]: ...\nEnabled Pre-authorized Auto-Actions (...):\n- [Update travel calendar] ...\n<reference_context>...</reference_context>",
        "matched_triage_rules": [{"id": "r-flight", "title": "Flight changes"}],
        "matched_auto_actions": [{"id": "a-cal", "title": "Update travel calendar"}],
        "wake_payload_preview": "..."
      },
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

When `draft_settings` is omitted (`has_draft: false`), each entry returns `before` (current saved settings) with `after: null` and `diff: null`.

---

## 3. Kernel Architecture (`waltz/kernel/sandbox.py`)

Preserve the architectural boundary in [Design 001](001-architecture.md): `waltz/kernel/sandbox.py` stays pure Python + SQLite with zero imports from `hermes_cli`, `gateway`, or `waltz/sources/`.

### 3.1 Reused Kernel Primitives

| Responsibility | Existing Module & Helper | Preview Usage |
| --- | --- | --- |
| Triage context composition | `waltz/kernel/triage.py`: `_compose_triage_context`, `_filter_source_scoped_rules`, `_TriageStageMixin._build_triage_context` | Builds the exact Stage 3 `triage_context` string and extracts `matched_triage_rules` and `matched_auto_actions` for both `before` and `after`. |
| Reference context | `waltz/kernel/store/inbox.py`: `WaltzStore.build_reference_context` | Supplies read-only `upcoming_items`, `related_items`, and `pending_timers` inside `triage_context` when `include_reference_context=True`. |
| Wake payload synthesis | `waltz/kernel/payload.py`: `_PayloadMixin._synthesize_payload` | Generates `wake_payload_preview` using the evaluated `RouteConfig` (saved for `before`, draft for `after`), `trigger="poll"`, and the effective `TriageDecision` (from `simulated_decision` or default `notify=True`). |
| Item lookup | `waltz/kernel/store/inbox.py`: `get_inbox_event` + new read-only `list_recent_inbox_events` | Loads stored items without calling `upsert_and_diff_events` or mutating `inbox_events`. |
| Run lookup | `waltz/kernel/store/runs.py`: `get_run_detail`, `list_runs` | Extracts `changed_events` for `run_id` replay and summarizes recent runs for `waltz_list_inbox`. |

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
) -> list[dict[str, Any]]:
```

- Queries `inbox_events` ordered by `last_seen_at DESC, source ASC, item_id ASC`.
- When `query` is non-empty, decodes `metadata_json` in Python and performs case-insensitive (`casefold()`) substring matching against `item_id` and decoded metadata text values (`title`, `snippet`, sender/participants, `status`, etc.) until `limit` matches are collected (bounded scan), ensuring non-ASCII queries (such as Korean or Japanese text stored as ASCII-escaped JSON in `metadata_json`) match reliably without FTS5 or schema migrations.
- Performs zero writes and returns parsed metadata alongside `source`, `item_id`, `kind`, `last_seen_at`, and `in_latest_poll`.

### 3.3 Pure Preview Orchestrator (`waltz/kernel/sandbox.py`)

Define small frozen dataclasses and one entry point in `waltz/kernel/sandbox.py`:

- `TriagePreviewSnapshot`: `triage_context: str`, `matched_triage_rules: list[dict[str, str]]`, `matched_auto_actions: list[dict[str, str]]`, `wake_payload_preview: str`.
- `TriagePreviewDiff`: `triage_context_changed: bool`, `wake_payload_changed: bool`, `added_triage_rules: list[str]`, `removed_triage_rules: list[str]`, `added_auto_actions: list[str]`, `removed_auto_actions: list[str]`.
- `preview_triage(...)`:
  1. Partitions resolved items into units (`[[item] for item in items]` when `per_item=True`, else `[items]`).
  2. For each unit, optionally builds `reference_context` via `store.build_reference_context(...)`.
  3. Builds `before` (`RouteConfig`) and optional `after` (draft `RouteConfig`) `TriagePreviewSnapshot` objects using `_build_triage_context` and `_synthesize_payload`.
  4. Computes `TriagePreviewDiff` when `draft_route` is provided.

No `FilterPort`, `DeliveryPort`, or `subprocess` dependency exists anywhere in `waltz/kernel/sandbox.py`.

---

## 4. Security, Isolation & Trust Boundaries

| Boundary | Control Type | Enforcement |
| --- | --- | --- |
| **Zero Waltz DB mutation** | **Hard Control** | `list_recent_inbox_events` and `preview_triage` call only read-only `WaltzStore` queries. No `save_triage_result`, `upsert_and_diff_events`, `record_run`, `enqueue_outbox`, or `save_route` calls exist on this path. |
| **Zero channel wake** | **Hard Control** | `DeliveryPort` / `ctx.inject_message` is never passed to or called by preview tools. |
| **Zero subprocess / external side effects** | **Hard Control** | Neither `waltz_list_inbox` nor `waltz_preview_triage` invokes `ctx.llm`, `hermes chat`, or any connector/MCP/plugin tool. |
| **Profile isolation** | **Hard Control** | Both tools execute inside `bind_profile_scope` and validate storage ownership via `_ContextGuardMixin`. |
| **Untrusted data isolation (`[SEC-001]`)** | **Hard Control** | Untrusted snippets in `waltz_list_inbox` and item payloads in `wake_payload_preview` / `triage_context` pass through existing `_wrap_untrusted_item` and closing-tag escaping. |
| **Resource bounds** | **Hard Control** | `waltz_list_inbox` caps `limit` at `50`; `waltz_preview_triage` caps total items at `MAX_PREVIEW_ITEMS = 10`. |

---

## 5. Operator Skill Workflow (`skills/hermes-waltz/SKILL.md`)

Document the two-step chat simulation loop in `skills/hermes-waltz/SKILL.md`:

1. **Gather targets**: When the operator wants to add or edit `triage_instructions`, `triage_rules`, or `auto_actions`, call `waltz_list_inbox` to fetch recent stored events (or a specific `run_id`) for regression checking, and construct 1-3 `synthetic_items` matching the new scenario.
2. **Preview exact kernel outputs**: Call `waltz_preview_triage` with `draft_settings` (`per_item: true` default). The kernel validates the draft and returns Before/After `triage_context` (including `<reference_context>`), matched rules, and `wake_payload_preview` in one call.
3. **Simulate in chat**:
   - Using `triage_context` (Before vs. After), simulate how triage would judge each item (`notify`, `urgency`, `remind_before`, planned housekeeping) and highlight any conflicts with existing rules.
   - Using `wake_payload_preview`, simulate which existing or newly added `Pre-authorized Auto-Actions` would execute when the bound channel wakes.
   - For multi-item batch previews where only a subset of items should wake, optionally call `waltz_preview_triage` again with `simulated_decision` (`selected_item_ids`) to verify exact Auto-Action source scoping.
4. **Save on confirmation**: Only after the operator approves the simulated behavior, apply the draft via `waltz_configure`.

---

## 6. Testing Strategy & Planned Acceptance Criteria

Following [Design 010 — Test Strategy, Pyramid, and Lightweight AC Mapping](010-test-strategy.md), cover all deterministic invariants at **L1** and plugin lifecycle registration at **L2**:

### Planned Acceptance Criteria (to add to `docs/testing/acceptance-criteria.md` upon implementation)

| AC ID | Req ID | Acceptance Criterion | Layer | Target Tests |
| --- | --- | --- | --- | --- |
| `TRG-AC-005` | `TRG-004` | `waltz_preview_triage` validates `draft_settings` with `waltz_configure` parity, composes per-item and batch Before vs. After `triage_context` (including `<reference_context>`), matched rules, and `_synthesize_payload` `wake_payload_preview` over synthetic items, stored `inbox_events`, or `run_id` replays (capped at 10 items), with zero LLM/subprocess calls and zero mutations to SQLite or `DeliveryPort`. | L1 | `tests/waltz/kernel/test_sandbox.py`, `tests/waltz/kernel/store/test_inbox.py`, `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/hermes_adapter/test_tool_schemas.py` |

### L1 & L2 Verification Plan

- **L1 Kernel (`tests/waltz/kernel/test_sandbox.py`, `tests/waltz/kernel/store/test_inbox.py`)**:
  - Per-item vs. batch partitioning, Before/After rule and payload diffs, `simulated_decision` scoping (`selected_item_ids`, `remind_before`), `run_id` replay, `list_recent_inbox_events` filtering/ordering, and zero SQLite row-count changes across all tables.
  - Import graph check (`tests/waltz/kernel/test_import_graph.py`) verifying `waltz/kernel/sandbox.py` has zero Hermes runtime or `waltz/sources/` imports.
- **L1 Adapter (`tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/hermes_adapter/test_tool_schemas.py`)**:
  - `waltz_list_inbox` and `waltz_preview_triage` schema validation, `draft_settings` allowlist and `apply_route_update` validation parity, 10-item cap enforcement, untrusted snippet wrapping, and verification that neither `FilterPort` nor `DeliveryPort` is invoked.
- **L2 Lifecycle (`compat/test_01_plugin_lifecycle.py`)**:
  - Update registered tool count expectation from 7 to 9 tools (`waltz_list_inbox`, `waltz_preview_triage`) and confirm `hermes plugins validate` passes cleanly.
