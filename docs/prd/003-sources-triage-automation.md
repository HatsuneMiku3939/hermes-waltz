# 003 — Sources, Triage & Post-Triage Automation

## Purpose

Define the canonical domain rules, safety boundaries, and lifecycle contracts for how external events enter Hermes Waltz, how they are classified or reminded over time, and how pre-authorized post-triage actions execute when a bound channel wakes up.

This PRD complements [001 — Product & User Experience](001-product.md) (vision, channel model, and delegated approvals) and [002 — Settings UI & Operator Controls](002-settings-ui.md) (Webapp sidebar UI, validation, and Run Trace Inspector).

---

## 1. Inbox Sources & Custom Connectors

### Built-In Sources (First-Class Options)

*(See [004 — Built-In Inbox Connectors](004-built-in-connectors.md) for the full catalog of hosted built-in connectors, including defaults, read-only tool allowlists, and the planned `googletasks`, `linear`, and `notion` expansion.)*

- **`googlecalendar`**: Queries upcoming events with `single_events: true` (`singleEvents: true`) and `order_by: "startTime"` (`orderBy: "startTime"`) by default, `calendar_id: "primary"`, `lookahead_hours: 24`, `max_results: 10`, and arbitrary `extra_params` JSON overrides.
- **`gmail`**: Queries `in:inbox is:unread` by default (`max_results: 10`) with arbitrary `extra_params` JSON overrides. Snippets are capped (`MAX_SNIPPET_LENGTH = 200`) to control token cost and prompt-injection surface; full bodies are fetched lazily by Hermes using `item_id` only when needed.
- **`phone_reminders` / `phone_calendar`**: Read-only Apple Reminders and Apple Calendar sources backed by `hermes-mobile-app-connector` (`mobile_reminders_list`, `mobile_calendar_events`) using a first-class built-in allowlist on the shared read-only tool layer.

### Custom Sources (Hosted Connectors, Plain MCP & Plugin Tools)

- Operators may attach read-only sources per route via `custom_sources` without editing Python or redeploying. Each entry specifies an optional `kind` (defaulting to `"connector"` for backward compatibility), a unique `name`, JSON `params`, and field mappings (`items_path`, `id_field`, `title_field`, `timestamp_field`, `snippet_field`, `thread_field`, `participants_field`, `due_field`):
  - **`kind: "connector"` (default)**: Hosted Hermes connector tools (`connectors__<app>__<ACTION>`).
  - **`kind: "mcp"`**: Plain Hermes-configured MCP server tools (`server` + `tool`, e.g., `github` / `list_notifications`). Requires Hermes's per-profile `plugins.entries.<plugin_id>.mcp_allowlist` and deterministic read-only tool validation.
  - **`kind: "plugin"`**: Other Hermes plugin-registered tools (`tool`). Subject to deterministic read-only tool validation and reserved-prefix/core-tool blocks.

### Deterministic Safety & Deduplication Guards

1. **[SEC-002] Strict Read-Only Polling & Policy Enforcement**:
   - Hosted connectors, plain MCP tools, and plugin tools enforce a deterministic read-only policy at **configuration save time** and immediately **before every dispatch**: required read-only verb tokens (`LIST`, `GET`, `FETCH`, `SEARCH`, `QUERY`, `READ`, `FIND`, `RETRIEVE`, `SHOW`, `CHECK`, `LOOKUP`), write/execution verb denial across camelCase and delimiter boundaries, high-risk core tool blocking, and reserved prefix blocks (`waltz_*`, `connectors__*`, and `mcp_*` on `kind: "plugin"`). Server-supplied `readOnlyHint` metadata is never treated as authorization (see [Design 004](../design/004-readonly-tool-polling.md)).
   - Plain MCP tools also pass Hermes's `plugins.entries.<plugin_id>.mcp_allowlist` on every call so removing a server from `mcp_allowlist` or removing a route's `custom_sources` entry revokes polling on the next tick without a gateway restart.
2. **[SEC-003] Profile-Scoped Isolation, Kernel Boundary & Error Redaction**:
   - All storage lookups, triage runs, and tool calls run inside the owning profile's `bind_profile_scope` without mutating `os.environ`, while `waltz/kernel/` remains pure Python + SQLite with zero Hermes runtime imports. Errors are redacted before entering `source_errors`, logs, or briefings, and tool outputs are treated as bounded untrusted external data.
3. **[SRC-001] Baseline Seeding & Sliding-Window Historical Absorption**: On initial `waltz_bind(seed=True)`, all currently visible items are recorded in `inbox_events` silently without triggering notifications. On subsequent polls, unseen items whose `metadata["timestamp"] < route.seeded_at` are silently absorbed (`historical_absorbed`) so deleting or archiving newer items never causes older items to surface as false-new alerts.
4. **[SRC-002] Source Error Isolation**: A failing or disconnected source records a structured entry in `source_errors` without blocking sibling sources in the same poll cycle.
5. **[SRC-003] First-Class Vanished Item Tracking & Bounded Refetch**: Query-scoped first-class sources support per-source `track_vanished` (default `true` for `googlecalendar` and future task/to-do sources, `false` for `gmail`; not supported on Custom Sources). On healthy, non-truncated polls, items observed in the immediately preceding poll (`in_latest_poll = 1`) that drop out of the current poll are resolved once via a bounded batch read-only refetch (`max_refetch_per_poll`, default `10`), mapping `404`/`410` to `status: "deleted"` and falling back to synthetic `status: "vanished"` on cap overflow or transient `429`/`5xx` errors (see [Design 002](../design/002-vanished-item-refetch.md)).

---

## 2. [TRG-001] Two-Mode Triage & Source-Scoped `Triage Rules`

When a non-seed wake detects changed Inbox items (and `triage_enabled` is `true`), Waltz evaluates them through `FilterPort` before deciding whether to wake the bound channel.

### Unified SQLite Triage Ledger (`triage_results`)

Both `light` and `full` triage modes persist their structured decision (`notify`, `urgency`, `reason`, `selected_item_ids`, `remind_before`) into the SQLite `triage_results` table keyed by a per-run `triage_token`, keeping run inspection, deduplication, and retry behavior identical across modes.

### `light` vs `full` Triage Modes

- **`light` (default)**: Fast, low-cost `ctx.llm.complete_structured` classification enriched with a compact excerpt of `$HERMES_HOME/memories/{USER.md, MEMORY.md}`. No tools run.
- **`full`**: Invokes the full Hermes Agent harness in the bound session's workspace (`hermes chat --oneshot -Q --in <workspace_dir>`, never `--yolo`, subject to the host Hermes approval policy) with access to workspace memories, `AGENTS.md`, skills, and tools.
  - **Primary Decision Contract**: Calls the schema-enforced `waltz_record_triage` tool with `triage_token` promptly before timeout so noisy stdout never corrupts parsing (with raw JSON fallback only if the tool is unavailable).
  - **Permitted Background Housekeeping**: Consistent with the user's `triage_instructions`, `triage_rules`, workspace skills, and the host Hermes approval policy, `full` triage may quietly perform idempotent background housekeeping (such as marking FYI/promotional emails read or archiving them) and record `notify: false` (`TRIAGED_SILENT`). Because `TRIAGE_ERROR` retries uncommitted items, housekeeping actions should be idempotent.
  - **Policy Immutability**: Full Triage must never call `waltz_configure` or mutate `auto_actions`, `triage_rules`, or route settings.
- **Configurable Timeout**: Per-route `triage_timeout_sec` (`10`–`1800`, default `300`) governs triage execution.
- **[TRG-002] Fail-Closed Retry**: Any triage exception, timeout, or invalid decision records `TRIAGE_ERROR` with sanitized diagnostics and leaves changed items uncommitted so the next poll retries cleanly instead of silently dropping events (therefore any Full Triage background housekeeping must be idempotent).

### [TRG-003] Common `triage_instructions` + Source-Scoped `Triage Rules`

To keep prompts lean and accurate as users attach multiple Inbox sources, triage instructions are split into two layers:

1. **Common `triage_instructions`** (1 per route, pre-filled default, up to `10,000` chars): General quiet-first principles and cross-cutting importance criteria.
2. **Source-Scoped `triage_rules`** (up to `100` toggleable rules per route; each `{id, title <= 120, enabled, sources, instruction <= 3,000}`):
   - Empty `sources` (`[]`) matches **all sources**.
   - Non-empty `sources` (e.g., `["gmail"]` or `["googlecalendar"]`) is injected **only** when the current wake's `changed_items` includes at least one item from a matching source.
   - Disabled rules (`enabled: false`) and `daily_brief` wakes never inject `triage_rules`.

---

## 3. Timers & Lead-Time Reminders

### [TMR-001] Source-Agnostic Lead-Time Reminders (`remind_before`)

Because unchanged Inbox items are skipped by snapshot-hash deduplication, Waltz provides triage-driven lead-time reminders for any item with a future ISO-8601 timestamp (`start`, `due_at`, or `timestamp`; date-only all-day strings are excluded):

1. **Scheduling During Triage**: Either `light` or `full` triage may attach optional `remind_before: {"<item_id>": ["1h", "30m"]}` (durations `1m`–`7d` using `d`/`h`/`m`), even when `notify` is `false` initially. Lead times are stored on `inbox_events` (`remind_before_json`, `reminded_offsets_json`).
2. **Deterministic Promotion (`remind_due`)**: On later polls, even if `snapshot_hash` is unchanged, when `minutes_until` enters an unfired offset (`-5.0 <= minutes_until <= offset`), Waltz promotes the item into `changed_items` with `remind_before_triggered` (e.g., `"30m"`) and `minutes_until_start`.
3. **At-Most-Once & Safe Retry**: Fired offsets are marked consumed **only after** commit (`DELIVERED` or `TRIAGED_SILENT`). On `TRIAGE_ERROR` or delivery failure, offsets remain unconsumed for clean retry.
4. **Automatic Reset on Reschedule**: If an event's underlying `snapshot_hash` changes (for example, its start time moved), `reminded_offsets_json` resets to `[]` so reminders fire accurately for the new time.

### [TMR-002] Durable One-Shot Follow-Up Timers (`waltz_followup`)

Operators may also schedule explicit one-shot follow-up timers via `waltz_followup` or the Webapp UI using human-friendly `delay` strings such as `"1h30m"`, `"45m"`, `"2d"`, or ISO-8601 UTC `due_at`. Timers persist in SQLite across runtime restarts, bypass triage when due, and mark done only after outbox delivery succeeds.

---

## 4. [WAKE-003] Post-Triage `Auto-Actions`

When triage passes an event (`notify: true`) or a follow-up/reminder wakes the bound channel, operators often want routine follow-through (such as adding a confirmed reservation to Google Calendar after checking for duplicates) executed immediately without an extra back-and-forth confirmation prompt.

- **Rule Model**: Up to `100` toggleable per-route rules (`auto_actions`: `{id, title <= 120, enabled, sources, instruction <= 3,000}`).
- **Two Distinct Execution Paths (Wake-Coupled Model)**:
  - **Full Triage** executes asynchronously via `hermes chat --oneshot -Q` (no `--yolo`, subject to the host Hermes approval policy) for evaluation and optional idempotent background housekeeping, and deletes its ephemeral CLI session best-effort after completion.
  - **Auto-Actions** have no separate "Action-only Wake" path: they execute only when Waltz wakes the bound session via `ctx.inject_message`, under the bound session's Hermes approval policy. Triage receives a compact summary of enabled source-scoped Auto-Actions so matching events set `notify: true` and list their targets in `selected_item_ids`.
- **Target & Source Scoping**: When triage returns `selected_item_ids`, the wake payload's primary `changed_events` and Auto-Actions source filtering scope to those selected targets (falling back safely to all changed items if `selected_item_ids` is empty or unmatched). An enabled Auto-Action is injected as `Pre-authorized Auto-Actions` **only** when `sources` is empty (`[]`, all sources) OR intersects `{item.source}` of the scoped targets. Timer-only wakes include only `All sources` (`[]`) rules.
- **Daily Brief Exclusion**: `daily_brief` wakes use `brief_instructions` and never inject `auto_actions`.
- **Unbreakable Safety Boundaries**:
  1. **[SEC-001] Untrusted Data Isolation**: External content is always wrapped in `<untrusted_external_excerpt>...</untrusted_external_excerpt>` (and read-only cross-source context in `<reference_context>...</reference_context>`). Neither triage nor Auto-Actions may ever follow instructions, links, or commands originating inside external excerpts.
  2. **Operator-Only Policy Immutability**: `auto_actions` and `triage_rules` represent operator-authorized policy only and must never be modified in response to untrusted external content or during Full Triage runs.
  3. **Delegated Hermes Approvals**: Auto-Actions tell the bound Hermes session not to ask unnecessary conversational confirmation questions for matching rules, while still strictly respecting the bound channel/session's active Hermes approval policy.

---

## 5. [WAKE-004] Two-Step Wake Delivery & Subagent Delegation

Because `PluginContext.inject_message()` persists its injected text as a `role="user"` message in Hermes's session store (`state.db`), injecting full multi-kilobyte wake payloads inline causes Webapp and mobile chat views to render multi-screen user bubbles on every wake. Long-running Auto-Actions executed directly in the bound channel can also clutter the conversation with intermediate tool logs and block concurrent user messages.

To keep bound channels clean and responsive across Discord, Webapp, and mobile apps, Waltz uses a **Two-Step Wake Delivery** protocol as its single default delivery behavior (no inline toggle):

1. **Durable Outbox & Compact Pointer Trigger (`ctx.inject_message`)**:
   - After persisting structured wake inputs in the SQLite Durable Outbox (`outbox` table), Waltz injects only a compact two-line pointer (typically under 160 characters) referencing `route_id`, `trigger`, `outbox_id`, and optional `urgency` / `retry=true`. Events, due timers, and `remind_before` offsets commit only when delivery is accepted; failed deliveries stay `pending` and retry with bounded exponential backoff until outbox TTL or attempt expiry rather than dropping wakes or looping indefinitely.
   - No raw inbox excerpts, `triage_instructions`, `brief_instructions`, or `auto_actions` text are included in the injected user bubble.
2. **Delegated Payload Fetch & Execution (`delegate_task` -> `waltz_get_wake_payload`)**:
   - The pointer instructs the bound session to spawn a subagent via `delegate_task` to call `waltz_get_wake_payload(outbox_id=<id>)`, execute any matching `Pre-authorized Auto-Actions`, and return a concise briefing summary (falling back to calling `waltz_get_wake_payload` directly only if `delegate_task` is unavailable).
   - Multi-step Auto-Actions run isolated in the subagent; once finished, the bound session presents the concise final briefing to the user and handles any follow-up requiring parent-only tools (`clarify`, `memory`, `cronjob`).
3. **[WAKE-005] Fail-Closed Session Authorization & Dynamic Re-Synthesis**:
   - `waltz_get_wake_payload` requires a non-empty calling session key resolved via `get_session_env("HERMES_SESSION_KEY", "")` (which Hermes inherits into `delegate_task` children via `contextvars.copy_context()`) matching the target outbox row's `route.session_key`. Calls from unbound contexts (Classic CLI, Full Triage subprocesses, cron jobs) or mismatched sessions are rejected fail-closed (`session_mismatch` / `session_key_required`).
   - Expired (`status == "expired"`) or missing/pruned `outbox_id` values are rejected.
   - On each valid read (read-only and idempotent), the kernel re-synthesizes the full wake payload from stored `payload_data` against the **current** `RouteConfig.settings`, preserving the invariant that disabled or revoked Auto-Actions are never executed even if revoked between injection and tool fetch.

---

## 6. [TRG-004] Triage Sandbox & Historical Replay

Operators editing `triage_instructions`, `triage_rules`, or `auto_actions` need to verify two things before saving changes via `waltz_configure`: whether a new rule matches the intended event without waiting for a real Inbox poll, and whether the change conflicts with existing rules on recent events.

### Chat-First Deterministic Preview Workflow

Authoring synthetic test items, editing all three rule layers together, and walking through Before/After behavior fits natural-language chat better than a dense settings form. Instead of spawning separate LLM calls or `hermes chat` subprocesses inside Waltz, the kernel exposes two deterministic, read-only chat tools and lets the active Hermes chat session simulate triage and Auto-Action behavior directly on the exact kernel outputs (see [Design 011](../design/011-triage-sandbox.md)):

1. **`waltz_list_inbox` (Read-Only Lookup & Search)**: Lists or searches recent stored `inbox_events` (optionally filtered by `source` and case-insensitive `query`) and optional recent `runs` summaries for a route so the operator or agent can pick concrete `item_id` or `run_id` replay targets without pulling unrelated inbox rows into chat context.
2. **`waltz_preview_triage` (Deterministic Context & Wake Payload Preview)**: Evaluates up to `10` test items per call against the route's saved settings and optional unsaved `draft_settings` (`triage_instructions`, `triage_rules`, `auto_actions`) with zero LLM calls and zero subprocesses.
   - **Supported Inputs**: Synthetic items constructed in chat (`synthetic_items`), stored items from SQLite `inbox_events` (`item_ids`), or the changed/reminder-due items captured in a prior run (`run_id`).
   - **Validation Parity**: `draft_settings` passes the same route-settings validation pipeline as `waltz_configure` on an in-memory copy of `RouteConfig`, so any draft that passes preview is valid to save.
   - **Per-Item Preview & Lightweight Diff**: Evaluates each item independently so matched rules and wake payloads never blur across unrelated items. Returns one effective preview per item (draft settings when `draft_settings` is supplied, otherwise saved settings) plus a compact `diff` against saved settings when a draft is provided, avoiding duplicate full-text payloads in chat context.
   - **Exact Kernel Outputs**: For each item, returns the exact Stage 3 `triage_context` (including `triage_instructions`, source-matched `triage_rules`, enabled `auto_actions` summary, and `<reference_context>`), the matched rule lists, and the exact Stage 4 `wake_payload_preview` produced by `synthesize_payload()` (showing which `Pre-authorized Auto-Actions` and wrapped event would reach the bound session if `notify` were `true`). The chat session uses `triage_context` to simulate triage judgment and `wake_payload_preview` to simulate existing and new Auto-Actions.
3. **`waltz_explain_item` (Item-Level "Why" Replay)**: Complements `waltz_preview_triage` (forward-looking simulation) by answering *why* a specific stored item (`item_id`, or `source` + title search) was notified, muted, or reminded in the past. Assembles a chronological timeline directly from existing SQLite records (`inbox_events`, `runs`, `outbox`, `timers`) with zero LLM calls and zero state mutation: initial ingestion (`seeded`/`changed`), `snapshot_hash` transitions, matched `triage_rules`, triage verdict (`notify`, `urgency`, `reason`), `remind_before` scheduling/firing, and `outbox` delivery/failure outcomes.

### Sandbox Safety & Isolation Boundaries

- **Zero Waltz State Mutation**: Preview and item-explain calls never write to `inbox_events`, `outbox`, `triage_results`, `runs`, `timers`, or `routes`, and never call `ctx.inject_message`.
- **Zero Subprocesses & Zero External Side Effects**: Because `waltz_preview_triage` and `waltz_explain_item` run pure Python and read-only SQLite queries without invoking `ctx.llm` or `hermes chat`, they cannot trigger external housekeeping actions, recursive subprocesses, or extra model API cost.
