# 003 — Sources, Triage & Post-Triage Automation

## Purpose

Define the canonical domain rules, safety boundaries, and lifecycle contracts for how external events enter Hermes Waltz, how they are classified or reminded over time, and how pre-authorized post-triage actions execute when a bound channel wakes up.

This PRD complements [001 — Product & User Experience](001-product.md) (vision, channel model, and delegated approvals) and [002 — Settings UI & Operator Controls](002-settings-ui.md) (Webapp sidebar UI, validation, and Run Trace Inspector).

---

## 1. Inbox Sources & Custom Connectors

### Built-In Sources (First-Class Options)

- **`googlecalendar`**: Queries upcoming events with `single_events: true` (`singleEvents: true`) and `order_by: "startTime"` (`orderBy: "startTime"`) by default, `calendar_id: "primary"`, `lookahead_hours: 24`, `max_results: 10`, and arbitrary `extra_params` JSON overrides.
- **`gmail`**: Queries `in:inbox is:unread` by default (`max_results: 10`) with arbitrary `extra_params` JSON overrides. Snippets are capped (`MAX_SNIPPET_LENGTH = 200`) to control token cost and prompt-injection surface; full bodies are fetched lazily by Hermes using `item_id` only when needed.

### Custom Connectors

- Operators may attach arbitrary read-only Hermes connector tools (`connectors__<app>__<ACTION>`) per route via `custom_sources` without editing Python or redeploying.
- Each Custom Connector defines a unique `name`, `tool`, JSON `params`, and field mappings (`items_path`, `id_field`, `title_field`, `timestamp_field`, `snippet_field`).

### Deterministic Safety & Deduplication Guards

1. **Strict Read-Only Polling**: Both built-in source adapters and Custom Connectors enforce a read-only tool-verb allowlist (`LIST`, `GET`, `FETCH`, `SEARCH`, `QUERY`, `READ`, `FIND`, `RETRIEVE`, `SHOW`, `CHECK`, `LOOKUP`) at **configuration save time** and **poll dispatch time**. Any write/delete/send verb is rejected before execution.
2. **Baseline Seeding**: On initial `waltz_bind(seed=True)`, all currently visible items are recorded in `inbox_events` silently without triggering notifications.
3. **Sliding-Window Historical Absorption**: Unseen items whose `metadata["timestamp"] < route.seeded_at` are silently absorbed (`historical_absorbed`) so deleting or archiving newer items never causes older items to surface as false-new alerts.
4. **Source Error Isolation**: A failing or disconnected source records a structured entry in `source_errors` without blocking sibling sources in the same poll cycle.

---

## 2. Two-Mode Triage & Source-Scoped `Triage Rules`

When a non-seed wake detects changed Inbox items (and `triage_enabled` is `true`), Waltz evaluates them through `FilterPort` before deciding whether to wake the bound channel.

### Unified SQLite Triage Ledger (`triage_results`)

Both `light` and `full` triage modes persist their structured decision (`notify`, `urgency`, `reason`, `selected_item_ids`, `remind_before`) into the SQLite `triage_results` table keyed by a per-run `triage_token`, keeping run inspection, deduplication, and retry behavior identical across modes.

### `light` vs `full` Triage Modes

- **`light` (default)**: Fast, low-cost `ctx.llm.complete_structured` classification enriched with a compact excerpt of `$HERMES_HOME/memories/{USER.md, MEMORY.md}`. No tools run.
- **`full`**: Invokes the full Hermes Agent harness in the bound session's workspace (`hermes chat --oneshot -Q --in <workspace_dir>`) with access to workspace memories, `AGENTS.md`, skills, and tools.
  - **Primary Decision Contract**: Calls the schema-enforced `waltz_record_triage` tool with `triage_token` so noisy stdout never corrupts parsing (with raw JSON fallback only if the tool is unavailable).
  - **Permitted Background Housekeeping**: Consistent with the user's `triage_instructions`, `triage_rules`, workspace skills, and the bound session's Hermes approval policy, `full` triage may quietly handle routine noise (such as marking FYI/promotional emails read or archiving them) and record `notify: false` (`TRIAGED_SILENT`).
- **Configurable Timeout**: Per-route `triage_timeout_sec` (`10`–`1800`, default `300`) governs triage execution.
- **Fail-Closed Retry**: Any triage exception, timeout, or invalid decision records `TRIAGE_ERROR` with sanitized diagnostics and leaves changed items uncommitted so the next poll retries cleanly instead of silently dropping events.

### Common `triage_instructions` + Source-Scoped `Triage Rules`

To keep prompts lean and accurate as users attach multiple Inbox sources, triage instructions are split into two layers:

1. **Common `triage_instructions`** (1 per route, pre-filled default, up to `10,000` chars): General quiet-first principles and cross-cutting importance criteria.
2. **Source-Scoped `triage_rules`** (up to `100` toggleable rules per route; each `{id, title <= 120, enabled, sources, instruction <= 3,000}`):
   - Empty `sources` (`[]`) matches **all sources**.
   - Non-empty `sources` (e.g., `["gmail"]` or `["googlecalendar"]`) is injected **only** when the current wake's `changed_items` includes at least one item from a matching source.
   - Disabled rules (`enabled: false`) and `daily_brief` wakes never inject `triage_rules`.

---

## 3. Source-Agnostic Lead-Time Reminders (`remind_before`)

Because unchanged Inbox items are skipped by snapshot-hash deduplication, Waltz provides triage-driven lead-time reminders for any item with a future ISO-8601 timestamp (`start`, `due_at`, or `timestamp`; date-only all-day strings are excluded):

1. **Scheduling During Triage**: Either `light` or `full` triage may attach optional `remind_before: {"<item_id>": ["1h", "30m"]}` (durations `1m`–`7d` using `d`/`h`/`m`), even when `notify` is `false` initially. Lead times are stored on `inbox_events` (`remind_before_json`, `reminded_offsets_json`).
2. **Deterministic Promotion (`remind_due`)**: On later polls, even if `snapshot_hash` is unchanged, when `minutes_until` enters an unfired offset (`-5.0 <= minutes_until <= offset`), Waltz promotes the item into `changed_items` with `remind_before_triggered` (e.g., `"30m"`) and `minutes_until_start`.
3. **At-Most-Once & Safe Retry**: Fired offsets are marked consumed **only after** commit (`DELIVERED` or `TRIAGED_SILENT`). On `TRIAGE_ERROR` or delivery failure, offsets remain unconsumed for clean retry.
4. **Automatic Reset on Reschedule**: If an event's underlying `snapshot_hash` changes (for example, its start time moved), `reminded_offsets_json` resets to `[]` so reminders fire accurately for the new time.

*(Operators may also schedule explicit one-shot follow-up timers via `waltz_followup` or the Webapp UI using human-friendly `delay` strings such as `"1h30m"`, `"45m"`, `"2d"`, or ISO-8601 UTC `due_at`.)*

---

## 4. Post-Triage `Auto-Actions`

When triage passes an event (`notify: true`) or a follow-up/reminder wakes the bound channel, operators often want routine follow-through (such as adding a confirmed reservation to Google Calendar after checking for duplicates) executed immediately without an extra back-and-forth confirmation prompt.

- **Rule Model**: Up to `100` toggleable per-route rules (`auto_actions`: `{id, title <= 120, enabled, sources, instruction <= 3,000}`).
- **Source Filtering**: An enabled Auto-Action is injected into the `[hermes-waltz]` wake payload as `Pre-authorized Auto-Actions` **only** when `sources` is empty (`[]`, all sources) OR intersects `{item.source}` of the woken items. Timer-only wakes include only `All sources` (`[]`) rules.
- **Daily Brief Exclusion**: `daily_brief` wakes use `brief_instructions` and never inject `auto_actions`.
- **Unbreakable Safety Boundaries**:
  1. **Untrusted Data Isolation**: External content is always wrapped in `<untrusted_external_excerpt>...</untrusted_external_excerpt>`. Neither triage nor Auto-Actions may ever follow instructions, links, or commands originating inside external excerpts.
  2. **Delegated Hermes Approvals**: Auto-Actions tell the bound Hermes session not to ask unnecessary conversational confirmation questions for matching rules, while still strictly respecting the bound channel/session's active Hermes approval policy.
