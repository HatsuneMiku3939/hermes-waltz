# 011 — Triage Sandbox & Historical Replay

## Purpose

This document specifies the architecture, tool contracts, and safety boundaries for the Hermes Waltz Triage Sandbox (`[TRG-004]`). Operators can test draft edits to `triage_instructions`, `triage_rules`, and `auto_actions` from Hermes chat against synthetic items or stored historical events, inspect Before/After decision diffs, and preview the synthesized Wake Payload before saving changes through `waltz_configure`.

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
2. **Blind regressions**: Editing `triage_instructions`, `triage_rules`, or `auto_actions` can silently conflict with existing rules on routine items (promoting noise to `notify: true` or suppressing an urgent item) with no way to replay past `inbox_events` before saving.

Building a dense form in the Settings UI for mock item authoring, three-layer rule editing, and Before/After comparison would add high UI complexity for a workflow that maps naturally to Hermes chat.

### Goals

- Provide a read-only chat tool (`waltz_list_inbox`) to inspect recent `inbox_events` and recent `runs` for a bound route so operators and agents can pick concrete replay targets.
- Provide a dry-run evaluation tool (`waltz_triage_sandbox`) that accepts synthetic items, stored `inbox_events` (`item_ids`), or a past `run_id`, plus optional unsaved `draft_settings`.
- Validate `draft_settings` through the exact same validation pipeline as `waltz_configure` (`waltz/sources/validation/apply.py`) on an in-memory copy of `RouteConfig`.
- Default to **per-item evaluation** (`per_item: true`) and **Before vs. After comparison** (`compare: true` when `draft_settings` is supplied) so rule conflicts on individual items are unambiguous.
- Reuse the kernel's production context composer (`waltz/kernel/triage.py`) and wake payload synthesizer (`waltz/kernel/payload.py`) so sandbox previews match real wake behavior.
- Guarantee zero mutations to Waltz SQLite tables (`inbox_events`, `outbox`, `triage_results`, `runs`, `timers`, `routes`) and zero `ctx.inject_message` wake deliveries.
- Report intended `full`-mode housekeeping as structured text (`planned_housekeeping`) instead of executing it.

### Non-Goals

- **CLI-level hard tool restriction for `full` triage (`hermes chat -t/--toolsets`)**: Hardening tool isolation inside `hermes chat --oneshot -Q` applies to production `full` triage as well as sandbox runs and will be addressed separately. This design uses a prompt-level dry-run guard in `full` mode and documents it explicitly as a Soft Control.
- **Tool-execution mocking for `auto_actions`**: The sandbox stops at the Triage decision and synthesized Wake Payload preview. Once the chat session sees the exact Wake Payload, Hermes can reason about or walk through downstream Auto-Action steps directly.
- **Dashboard Webapp UI for the sandbox**: Chat is the sole control surface for this milestone.
- **SQLite schema migrations**: All required historical data already exists in `inbox_events` and `runs.trace_json`.

---

## 2. Chat Tool Contracts

Both tools are registered in `waltz/hermes_adapter/tools.py` with static JSON schemas in `waltz/hermes_adapter/tool_schemas.py` and run inside the owning profile's `bind_profile_scope`.

### 2.1 `waltz_list_inbox` (Read-Only Lookup)

Lists recent stored `inbox_events` and optional recent `runs` summaries for a route.

#### Input Schema

| Field | Type | Default | Constraints / Notes |
| --- | --- | --- | --- |
| `route_id` | `string` | `""` | Optional. Resolves to the route bound to the calling session when omitted; fails closed if ambiguous or unknown. |
| `source` | `string` | `""` | Optional source filter (e.g., `"gmail"`, `"googlecalendar"`). Case-insensitive strip. |
| `limit` | `integer` | `20` | Clamped or validated to `1..50`. |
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

- External text fields returned for inspection (`snippet` or untrusted excerpts) remain bounded to `MAX_SNIPPET_LENGTH` (`200` chars) and wrapped/escaped to preserve `[SEC-001]`.
- Zero DB writes.

### 2.2 `waltz_triage_sandbox` (Dry-Run Evaluator)

Runs production triage context composition, classifier execution, and wake payload synthesis without mutating SQLite or waking any channel.

#### Input Schema

| Field | Type | Default | Constraints / Notes |
| --- | --- | --- | --- |
| `route_id` | `string` | `""` | Optional. Resolves to the route bound to the calling session when omitted. |
| `item_ids` | `array[{source, item_id}]` | `[]` | Loads stored `InboxItem` rows from SQLite `inbox_events`. Missing items return a structured error listing unresolved keys. |
| `run_id` | `integer \| null` | `null` | Loads `changed_events` from `runs.trace_json` for `(route_id, run_id)` (preferring fresh stored `inbox_events` metadata when present, falling back to the trace snapshot). |
| `synthetic_items` | `array[object]` | `[]` | Ad-hoc items: `{source, item_id?, kind?, title?, snippet?, timestamp?, metadata?}`. Missing `item_id` gets a deterministic synthetic ID (`sandbox-1`, `sandbox-2`, ...). |
| `draft_settings` | `object \| null` | `null` | Optional partial route-settings patch (`triage_instructions`, `triage_rules`, `auto_actions`, `triage_mode`, `triage_model`, `triage_provider`, `triage_timeout_sec`). Validated against an in-memory copy of `RouteConfig`. |
| `per_item` | `boolean` | `true` | `true`: evaluates each item independently (1 unit = 1 item). `false`: evaluates all resolved items together as one wake batch. |
| `compare` | `boolean \| null` | `null` | Defaults to `true` when `draft_settings` is non-empty, `false` otherwise. `compare: true` without `draft_settings` returns a validation error. |
| `include_reference_context` | `boolean` | `true` | Includes read-only `store.build_reference_context(...)` (upcoming items, related threads, pending timers) matching production Stage 3 triage. |

#### Input Bounds & Validation

- **Item count cap**: Total resolved items across `item_ids`, `run_id`, and `synthetic_items` must be between `1` and `MAX_SANDBOX_ITEMS = 10`. Requests with `0` items or `> 10` items fail fast before any LLM call.
- **Draft settings allowlist**: `draft_settings` accepts only triage-relevant and wake-relevant keys:
  - `triage_instructions`
  - `triage_rules`
  - `auto_actions`
  - `triage_mode`
  - `triage_model`
  - `triage_provider`
  - `triage_timeout_sec`
  Other keys (such as `poll_interval_sec`, `sources`, `custom_sources`, `session_key`) are rejected with a clear validation error so operators do not confuse sandbox overrides with polling or binding edits.
- **Validation parity**: `draft_settings` is merged onto a deep copy of the saved `RouteConfig` via `apply_route_update()` (`waltz/sources/validation/apply.py`) in memory only. Validation errors (for example, oversized instructions, invalid `triage_mode`, or CLI-unsafe `triage_model`) fail immediately with the same error messages as `waltz_configure`.

#### Output Shape

```json
{
  "ok": true,
  "route_id": "personal",
  "mode": {
    "before": "full",
    "after": "full"
  },
  "evaluation_unit": "per_item",
  "compare": true,
  "warnings": [
    "full mode suppresses external housekeeping via prompt-level dry-run instructions only; hard CLI tool blocking is tracked separately."
  ],
  "summary": {
    "total_units": 2,
    "changed_units": 1,
    "notify_flipped_on": 1,
    "notify_flipped_off": 0,
    "urgency_changed": 1
  },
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
        "decision": {
          "should_notify": false,
          "urgency": "low",
          "reason": "Routine airline email.",
          "selected_item_ids": [],
          "remind_before": {},
          "planned_housekeeping": "Mark as read."
        },
        "matched_triage_rules": [],
        "matched_auto_actions": [],
        "wake_payload_preview": null
      },
      "after": {
        "decision": {
          "should_notify": true,
          "urgency": "high",
          "reason": "Matches flight delay rule.",
          "selected_item_ids": ["msg-123"],
          "remind_before": {"msg-123": ["1h"]},
          "planned_housekeeping": ""
        },
        "matched_triage_rules": [{"id": "r-flight", "title": "Flight changes"}],
        "matched_auto_actions": [{"id": "a-cal", "title": "Update travel calendar"}],
        "wake_payload_preview": "..."
      },
      "diff": {
        "changed": true,
        "notify_changed": true,
        "urgency_changed": true,
        "selected_item_ids_changed": true,
        "remind_before_changed": true,
        "planned_housekeeping_changed": true,
        "added_triage_rules": ["Flight changes"],
        "removed_triage_rules": [],
        "added_auto_actions": ["Update travel calendar"],
        "removed_auto_actions": []
      }
    }
  ]
}
```

When `compare` is `false`, each entry contains `after` (or `result`, using `current` settings when `draft_settings` is omitted) and omits `before`/`diff` (or sets `diff: null`). Keeping `before` / `after` / `diff` consistent makes chat formatting predictable.

---

## 3. Kernel Architecture (`waltz/kernel/sandbox.py`)

Preserve the architectural boundary in [Design 001](001-architecture.md): `waltz/kernel/sandbox.py` stays pure Python + SQLite with zero imports from `hermes_cli`, `gateway`, or `waltz/sources/`.

### 3.1 Reused Kernel Primitives

| Responsibility | Existing Module & Helper | Sandbox Usage |
| --- | --- | --- |
| Triage context composition | `waltz/kernel/triage.py`: `_compose_triage_context`, `_filter_source_scoped_rules`, `_TriageStageMixin._build_triage_context` | Builds the exact `context_summary` string and extracts `matched_triage_rules` and `matched_auto_actions` for both `before` and `after`. |
| Reference context | `waltz/kernel/store/inbox.py`: `WaltzStore.build_reference_context` | Supplies read-only `upcoming_items`, `related_items`, and `pending_timers` when `include_reference_context=True`. |
| Wake payload synthesis | `waltz/kernel/payload.py`: `_PayloadMixin._synthesize_payload` | Generates `wake_payload_preview` whenever `decision.should_notify` is `True`, using the evaluated `RouteConfig` (saved for `before`, draft for `after`), `trigger="poll"`, and the decision's `selected_item_ids`. |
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
    limit: int = 20,
) -> list[dict[str, Any]]:
```

- Queries `inbox_events` ordered by `last_seen_at DESC, source ASC, item_id ASC` with `LIMIT ?`.
- Performs zero writes and returns parsed metadata alongside `source`, `item_id`, `kind`, `last_seen_at`, and `in_latest_poll`.

### 3.3 Kernel Models & Runner (`waltz/kernel/sandbox.py`)

Define small frozen dataclasses in `waltz/kernel/sandbox.py`:

- `SandboxDecision`: wraps `TriageDecision` plus `planned_housekeeping: str = ""`.
- `SandboxEvaluation`: holds `decision: SandboxDecision`, `matched_triage_rules: list[dict[str, str]]`, `matched_auto_actions: list[dict[str, str]]`, and `wake_payload_preview: str | None`.
- `SandboxUnitDiff`: boolean flags (`changed`, `notify_changed`, `urgency_changed`, `selected_item_ids_changed`, `remind_before_changed`, `planned_housekeeping_changed`) plus rule title deltas.
- `SandboxFilterPort` (Protocol): single method `sandbox_triage(route_id, items, context_summary, *, triage_mode, workspace_dir, triage_timeout_sec, model, provider) -> SandboxDecision`.
- `run_triage_sandbox(...)`: pure orchestration function that:
  1. Partitions resolved items into units (`[[item] for item in items]` when `per_item=True`, else `[items]`).
  2. For each unit, optionally builds `reference_context` via `store.build_reference_context(...)`.
  3. Evaluates `before` (saved `RouteConfig`) and/or `after` (draft `RouteConfig`) through `SandboxFilterPort`.
  4. Synthesizes `wake_payload_preview` whenever `decision.should_notify` is `True`.
  5. Computes `SandboxUnitDiff` and aggregate summary counts.

Error handling: if one unit fails (for example, LLM timeout or malformed JSON), record a sanitized error string on that unit rather than discarding already-completed units in the same sandbox call.

---

## 4. Adapter & Execution Semantics (`waltz/hermes_adapter/filter_port.py`)

Extend `HermesTriageFilter` with `sandbox_triage(...)` so sandbox runs share the exact prompt escaping, memory loading, model/provider routing, subprocess env allowlisting, and ephemeral session cleanup used in production triage, while removing all SQLite writes.

### 4.1 `light` Mode Execution

- Calls `ctx.llm.complete_structured` with the same `<hermes_memory_context>` (`USER.md` / `MEMORY.md`) and `<untrusted_external_excerpt>` framing as `_triage_light`.
- Uses `SANDBOX_TRIAGE_JSON_SCHEMA` (extending `TRIAGE_JSON_SCHEMA` with optional `selected_item_ids` and `planned_housekeeping` fields) so the output shape stays uniform across `light` and `full` modes.
- Zero tools available; zero DB writes (`save_triage_result` is never called).

### 4.2 `full` Mode Execution

- Invokes `[hermes_bin, *profile_args, "chat", "--oneshot", "-Q", ...]` with `--in <workspace_dir>`, optional `--model` and `--provider`, and the same allowlisted `child_env` as `_triage_full`.
- **Dry-run preamble (`_SANDBOX_FULL_TRIAGE_PREAMBLE`)**:
  - Identifies the run as a **dry-run Triage Sandbox simulation**.
  - Explicitly forbids calling `waltz_record_triage`, `waltz_configure`, `waltz_bind`, `waltz_triage_sandbox`, or any external mutating/housekeeping tool (such as marking emails read, archiving, trashing, or editing calendar events).
  - Instructs the model to return a single raw JSON object on stdout:
    ```json
    {
      "notify": true,
      "urgency": "low|medium|high",
      "reason": "<concise explanation>",
      "selected_item_ids": ["<item_id>"],
      "remind_before": {"<item_id>": ["1h"]},
      "planned_housekeeping": "<what background housekeeping you would have performed, or empty string>"
    }
    ```
- Does **not** mint a `triage_token` and does **not** write to `triage_results`.
- Parses stdout through `_extract_final_json_object` and validates it into `SandboxDecision`.
- Deletes the ephemeral CLI session best-effort via `_cleanup_ephemeral_session` in a `finally` block.

---

## 5. Security, Isolation & Trust Boundaries

| Boundary | Control Type | Enforcement |
| --- | --- | --- |
| **Zero Waltz DB mutation** | **Hard Control** | `run_triage_sandbox` and `sandbox_triage` only invoke read-only `WaltzStore` queries. No `save_triage_result`, `upsert_and_diff_events`, `record_run`, `enqueue_outbox`, or `save_route` calls exist on the sandbox path. |
| **Zero channel wake** | **Hard Control** | `DeliveryPort` / `ctx.inject_message` is never passed to or called by the sandbox. |
| **Recursion prevention** | **Hard Control** | Both `_triage_full` and `_sandbox_triage_full` inject `WALTZ_TRIAGE_SUBPROCESS=1` into `child_env`. `handle_triage_sandbox` in `waltz/hermes_adapter/tools.py` checks `os.environ.get("WALTZ_TRIAGE_SUBPROCESS") == "1"` and fails closed (`SANDBOX_RECURSION_FORBIDDEN`) so a `full` triage or sandbox subprocess can never spawn nested sandbox runs. |
| **Profile isolation** | **Hard Control** | `waltz_list_inbox` and `waltz_triage_sandbox` execute inside `bind_profile_scope` and validate storage ownership via `_ContextGuardMixin`. |
| **Untrusted data isolation (`[SEC-001]`)** | **Hard Control** | Synthetic and historical items pass through `_format_untrusted_item` and `_escape_untrusted` before reaching the LLM, and `waltz_list_inbox` caps and wraps untrusted snippets. |
| **Resource & cost bounds** | **Hard Control** | Hard cap of `MAX_SANDBOX_ITEMS = 10` items per call (`<= 20` LLM/subprocess evaluations even in per-item Before/After mode) and `triage_timeout_sec` (`10`-`1800`s) per evaluation. |
| **External tool suppression in `full` mode** | **Soft Control (Known Gap)** | `_SANDBOX_FULL_TRIAGE_PREAMBLE` instructs the model not to run housekeeping or mutating tools and instead report `planned_housekeeping`. Because `hermes chat --oneshot -Q` does not yet enforce CLI-level read-only tool blocking in `full` triage, this boundary is probabilistic. Every `full`-mode sandbox response includes an explicit warning noting this limitation. Hard CLI tool restriction is tracked separately with `full` triage isolation hardening. |

---

## 6. Operator Skill Workflow (`skills/hermes-waltz/SKILL.md`)

Document the recommended rule-authoring loop in `skills/hermes-waltz/SKILL.md`:

1. When the operator wants to add or edit `triage_instructions`, `triage_rules`, or `auto_actions`, gather concrete test targets:
   - Call `waltz_list_inbox` to fetch recent stored events (or a specific `run_id`) for regression checking.
   - Construct 1-3 `synthetic_items` matching the operator's new scenario.
2. Call `waltz_triage_sandbox` with `draft_settings` (leaving `per_item: true` and `compare: true` at defaults).
3. Present the Before vs. After diff table (`notify`, `urgency`, `selected_item_ids`, `remind_before`, `planned_housekeeping`), matched rules, and any `wake_payload_preview` changes.
4. Only after the operator confirms the sandbox results, apply the draft via `waltz_configure`.

---

## 7. Testing Strategy & Planned Acceptance Criteria

Following [Design 010 — Test Strategy, Pyramid, and Lightweight AC Mapping](010-test-strategy.md), cover all deterministic invariants at **L1** and host/subprocess wiring at **L2**:

### Planned Acceptance Criteria (to add to `docs/testing/acceptance-criteria.md` upon implementation)

| AC ID | Req ID | Acceptance Criterion | Layer | Target Tests |
| --- | --- | --- | --- | --- |
| `TRG-AC-005` | `TRG-004` | `waltz_triage_sandbox` validates `draft_settings` with `waltz_configure` parity, runs per-item Before vs. After comparisons over synthetic items, stored `inbox_events`, or `run_id` replays (capped at 10 items), returns matched rules and kernel-synthesized `wake_payload_preview`, and leaves all SQLite tables (`routes`, `inbox_events`, `outbox`, `triage_results`, `runs`, `timers`) and `DeliveryPort` untouched. | L1 | `tests/waltz/kernel/test_sandbox.py`, `tests/waltz/kernel/store/test_inbox.py`, `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/hermes_adapter/test_filter_port.py` |
| `TRG-AC-006` | `TRG-004` | `waltz_triage_sandbox` fails closed (`SANDBOX_RECURSION_FORBIDDEN`) when `WALTZ_TRIAGE_SUBPROCESS=1` is set, and `full`-mode sandbox runs omit `waltz_record_triage` tokens, parse `planned_housekeeping`, attach the soft-guard warning, and delete ephemeral CLI sessions best-effort. | L1 | `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/hermes_adapter/test_filter_port.py` |

### L1 & L2 Verification Plan

- **L1 Kernel (`tests/waltz/kernel/test_sandbox.py`, `tests/waltz/kernel/store/test_inbox.py`)**:
  - Per-item vs. batch partitioning, Before/After diff computation, `wake_payload_preview` synthesis matching production `_synthesize_payload`, `run_id` replay, `list_recent_inbox_events` filtering/ordering, and zero SQLite row-count changes across all tables.
  - Import graph check (`tests/waltz/kernel/test_import_graph.py`) verifying `waltz/kernel/sandbox.py` has zero Hermes runtime or `waltz/sources/` imports.
- **L1 Adapter (`tests/waltz/hermes_adapter/test_filter_port.py`, `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/hermes_adapter/test_tool_schemas.py`)**:
  - `sandbox_triage` in `light` mode (`ctx.llm.complete_structured`) and `full` mode (mocked `subprocess_runner` verifying `WALTZ_TRIAGE_SUBPROCESS=1`, dry-run preamble, `planned_housekeeping` parsing, zero `triage_results` writes, and ephemeral session cleanup).
  - `waltz_list_inbox` and `waltz_triage_sandbox` schema validation, `draft_settings` allowlist and `apply_route_update` validation parity, 10-item cap enforcement, and recursion guard (`SANDBOX_RECURSION_FORBIDDEN`).
- **L2 Lifecycle (`compat/test_01_plugin_lifecycle.py`)**:
  - Update registered tool count expectation from 7 to 9 tools (`waltz_list_inbox`, `waltz_triage_sandbox`) and confirm `hermes plugins validate` passes cleanly.
