# 002 — Settings UI & Operator Controls

## Purpose

An always-on personal assistant cannot require code edits, plugin redeployment, or gateway restarts every time the user adjusts a query filter, adds a connector source, or tunes interruption thresholds. This PRD defines the Settings UI, chat configuration parity, and run-level observability surfaces that let users configure, inspect, and debug Hermes Waltz safely at runtime.

## Design Principles

1. **SQLite as Single Source of Truth (SSOT)**: All per-route settings, custom connector definitions, follow-up timers, and wake run traces live in `waltz.db`. Both the Settings UI and conversational tools (`waltz_bind`, `waltz_configure`, `waltz_followup`) read and write the same canonical store.
2. **[UI-001] Zero-Redeploy Live Updates & Native Webapp Mount**: Saving a route change in the Hermes Webapp sidebar (`desktop/plugin.js` backed by `/api/plugins/hermes-waltz/*`) or via chat takes effect on the next scheduler tick without restarting `hermes-gateway.service` or redeploying the plugin.
3. **[UI-002] UI and Chat Parity**: Every per-route setting editable in the Webapp UI must also be editable naturally in chat via `waltz_configure` using the same validation rules.
4. **Transparent Debuggability**: Users must be able to inspect *what* each wake cycle fetched and *why* the triage filter stayed silent or decided to interrupt, so they can tune queries and custom instructions based on observed evidence.
5. **Read-Only Polling Safety by Construction**: Both built-in Inbox sources and Custom Connector configurations enforce read-only verb policies at save time and poll time. Permitted background housekeeping is only available during `full` triage runs under the bound session's Hermes approval policy (and never trusts external excerpts). Raw credentials, access tokens, and full private email bodies are never exposed through the settings API.
6. **Zero-Build Native Integration**: The Webapp UI ships as a single-file uncompiled ESM module (`desktop/plugin.js`) using `@hermes/plugin-sdk` and Hermes theme CSS variables (`var(--ui-*)`) with no external frontend build pipeline.

## Control Surfaces

| Surface | Entry Point | Scope |
| --- | --- | --- |
| **Hermes Webapp / Desktop Sidebar (`Waltz`)** | `desktop/plugin.js` (`SIDEBAR_NAV_AREA` `/hermes-waltz`, `ROUTES_AREA`, `PALETTE_AREA`) | Primary interactive UI for viewing/editing routes, sources, timers, run traces, route health, JSON backup/restore, and operator docs |
| **Legacy Hermes Dashboard** | `dashboard/manifest.json` + `dashboard/dist/index.js` | Compatible tab mounting the same FastAPI backend (`/api/plugins/hermes-waltz/*`) |
| **Plugin Manifest Config (`config_schema`)** | `plugin.yaml` (`hermes plugins config hermes-waltz`) | Global plugin defaults (`tick_interval_sec`, `default_poll_interval_sec`, `default_timezone`) |
| **Conversational Controls** | `waltz_bind`, `waltz_configure`, `waltz_status`, `waltz_health`, `waltz_followup`, `waltz_wake_now`, `waltz_list_inbox`, `waltz_preview_triage`, `waltz_explain_item` | Natural-language setup, live adjustments, read-only diagnostics, and sandbox/replay inside any bound or unbound chat |

## Per-Route Configuration Model

Each bound route (`personal`, `work`, etc.) is displayed as an independent card with an always-visible header showing its route ID, tracked events / active timers badges, bound `session_key` (read-only), `seeded_at`, `last_daily_brief_date`, and header actions:

- **Manual `Wake Now`**: Queues a durable manual wake (`POST /routes/{route_id}/wake`) consumed by the scheduler on its next tick.
- **`Save Settings`** (with unsaved-changes indicator `*` and `Unsaved` badge whenever the draft differs from persisted state): Persists route settings (`PUT /routes/{route_id}`) without scrolling to the bottom of the card.
- **`Expand All` / `Collapse All`**: Toggles all 7 top-level collapsible sections (plus the nested `Triage Rules` and `Custom Connectors` sections) simultaneously.
- **Two-Step Route Deletion**: Requires explicit inline confirmation (`Confirm Delete` / `Cancel`) before removing the route and its state (`DELETE /routes/{route_id}`).
- **Route Settings Export / Import (JSON Backup & Restore, UI-Only)**: Exports a versioned JSON snapshot (`schema_version: 1`) of a route's portable configuration (`sources`, `poll_interval_sec`, `daily_brief_time`, `timezone`, and `settings`) while excluding runtime state (`inbox_events`, `runs`, `outbox`, `timers`, `seeded_at`, `last_daily_brief_date`, delivery health counters) and channel bindings (`session_key`). Both export and restore are **Webapp/Dashboard UI-only** operations backed by the Dashboard API (no chat tool surface); restore validates the payload through the same `RouteConfig` and read-only `tool_policy` pipeline, renders a pre-apply diff preview, warns on environment-specific mismatches (`workspace_dir`, `connector_alias`) with safe preservation/override handling, and keeps existing bindings and tracked runtime state intact.
- **[BIND-002] Delivery Health Warning & Lossless Route Re-bind**: When `delivery_health.warning` is `true` (3 consecutive delivery failures or at least 1 expired outbox delivery), the card header displays a `Channel Unreachable` badge (or `Re-bound · Verifying` when `awaiting_verification` is `true` after a chat-initiated re-bind) and an alert banner showing failure/expiry counts, last error details, and a one-click **Copy Re-bind Prompt** button (`waltz_bind` with `must_exist=true`). Chat-initiated re-binding preserves existing route settings, `seeded_at`, tracked events, and timers (while rejecting `waltz_bind` from delegated subagents or Full Triage); `session_key` remains read-only in the Webapp, and once delivery succeeds on the new channel, the warning clears automatically.
- **Deterministic Route Health Badge (`waltz_health`)**: Surfaces zero-LLM operational health checks in the route header (`healthy` / `degraded` / `unhealthy` badge with expandable diagnostic checks) covering concrete failure invariants: scheduler tick stalls, missing `workspace_dir` for `full` triage, outbox `pending` backlogs and delivery failures, repeated `TRIAGE_ERROR` loops, and consecutive per-source polling failures. The same deterministic summary appears in `waltz_status`, with full check details available via `waltz_health`; alert notifications fire once on healthy-to-degraded (or alert-set change) transitions to prevent repeated noise.

Below the header, all settings and operational panels are organized into **7 collapsible sections** (plus nested collapsible **`Triage Rules`** inside **`Triage`** and **`Custom Connectors`** inside **`Inbox Sources`**). Each section header displays a chevron (`▾` / `▸`), title, and live collapsed status summary badge:

### 1. Schedule & Quiet Hours (Collapsed by Default)

- **Summary badge**: `Every <interval> · <timezone> · Quiet <start>–<end>` (or `Polling off` / `Quiet off`).
- **`poll_interval_sec`**: Periodic inbox polling cadence in seconds (`>= 0`; `0` disables periodic polling while keeping daily briefs and timers active).
- **`timezone`**: Valid IANA timezone name (for example, `Asia/Tokyo`, `UTC`).
- **[WAKE-006] Quiet Hours**: `enabled` (boolean), `start` (`HH:MM`), `end` (`HH:MM`) evaluated in the route's local `timezone` (supporting overnight ranges such as `23:00`–`07:00` as well as daytime windows). Suppresses periodic `poll` wakes during active quiet hours while allowing `daily_brief`, due `followup` timers, and explicit `manual` wakes.

### 2. [BRIEF-001] Daily Brief (Collapsed by Default)

- **Summary badge**: `ON · <HH:MM>` (or `ON · no time set`) when enabled; `OFF` when disabled.
- **`daily_brief_enabled`**: Boolean toggle (default `true`) controlling whether scheduled daily briefs fire when `daily_brief_time` is due.
- **`daily_brief_time`**: Optional `HH:MM` daily summary schedule evaluated in the route's local `timezone`.
- **`brief_instructions`**: Route-specific natural-language briefing rules (up to 10,000 chars, pre-populated with a sensible default) injected into delivered `daily_brief` `[hermes-waltz]` payloads.

### 3. Triage (Collapsed by Default)

- **Summary badge**: `ON · <mode> · <timeout>s` (plus ` · <N> rule(s)` when active `triage_rules` are configured) when enabled; `OFF` when disabled.
- **`triage_enabled`**: Toggles the 2-stage LLM triage filter (when disabled, changed items bypass triage and notify directly).
- **`triage_mode`**:
  - `light` (default): `ctx.llm.complete_structured` enriched with a compact excerpt of `$HERMES_HOME/memories/{USER.md, MEMORY.md}`.
  - `full`: Invokes the full Hermes Agent harness via `hermes chat --oneshot -Q [--in <workspace_dir>] -q <prompt>` for memory, `AGENTS.md`, skills, workspace-aware judgment, and permitted background housekeeping under the bound session's Hermes approval policy (fail-closed on timeout/error/invalid JSON).
- **`triage_timeout_sec`**: Configurable triage execution timeout in seconds (`10`–`1800`, default `300s`).
- **`workspace_dir`**: Bound session workspace directory (auto-captured from `ctx.session_cwd()` on `waltz_bind`, editable in UI and `waltz_configure`) used to scope `full` triage runs.
- **`triage_instructions`**: Route-specific common natural-language triage instructions (up to 10,000 chars, pre-populated with a sensible default) injected into triage evaluation and non-brief `[hermes-waltz]` payloads.
- **Nested Collapsible Section: Triage Rules (Collapsed by Default)**:
  - **Summary badge**: `0 configured` when empty, or `<active> active · <top 3 titles [+rest]>` (or `<active>/<total> active · ...` when some rules are disabled).
  - **`triage_rules`**: Ordered list of up to 100 toggleable source-scoped triage rules (`{id, title, enabled, sources, instruction}` — title up to 120 chars, instruction up to 3,000 chars, optional `sources` list of lowercase source names where `[]` matches all sources).
  - When triage runs on changed items, ONLY enabled `triage_rules` whose `sources` is empty (`All sources`) or intersects the changed items' sources are appended as a `Source-Scoped Triage Rules:` section to the triage context passed to `FilterPort.triage(...)`. Disabled rules are excluded, and `daily_brief` wakes are never affected.
  - Each Triage Rule card renders a compact **Sources** filter row of checkbox chips for the route's built-in sources (`googlecalendar`, `gmail`) and configured custom connector names, showing an `All sources` label when none are checked.

### 4. Auto-Actions (Collapsed by Default)

- **Summary badge**: `0 configured` when empty, or `<active> active · <top 3 titles [+rest]>` (or `<active>/<total> active · ...` when some rules are disabled).
- **`auto_actions`**: Ordered list of up to 100 toggleable pre-authorized post-triage rules (`{id, title, enabled, sources, instruction}` — title up to 120 chars, instruction up to 3,000 chars, optional `sources` list of lowercase source names where `[]` matches all sources).
- Enabled rules are injected as a `Pre-authorized Auto-Actions` section into non-`daily_brief` `[hermes-waltz]` wake payloads (`poll`, `manual`, `followup`) ONLY when `sources` is empty (all sources) or intersects the sources present in the wake's changed items (timer-only wakes include only rules with empty `sources`), keeping wake prompts lean even with up to 100 rules. Matching rules allow the bound Hermes Agent to execute actions directly without asking the user first, while still respecting the bound channel's Hermes approval policy and never following instructions inside `<untrusted_external_excerpt>`.
- Each Auto-Action card renders a compact **Sources** filter row of checkbox chips for the route's built-in sources (`googlecalendar`, `gmail`) and configured custom connector names, showing an `All sources` label when none are checked.
- Disabled rules and `daily_brief` wakes never inject Auto-Actions.

### 5. Inbox Sources (Collapsed by Default)

- **Summary badge**: Lists enabled built-in source names (e.g. `googlecalendar, gmail`), appends ` · <N> custom` only when custom connectors are configured, or shows `Timer-only` when no built-in or active custom sources are enabled.
- Displays pre-built connector adapters (`googlecalendar`, `gmail`) with checkboxes and per-source parameter editors:
  - **`googlecalendar`**:
    - `calendar_id` (default `"primary"`), `lookahead_hours` (default `24`), `max_results` (default `10`).
    - `single_events` (default `true` — expands recurring series into concrete upcoming instances).
    - `order_by` (default `"startTime"` — prevents `maxResults` truncation from dropping imminent events).
    - `extra_params` (JSON object merged onto connector arguments at poll time without code changes).
  - **`gmail`**:
    - `query` (default `"in:inbox is:unread"` — scopes polling to prevent archived/read messages from sliding back into top-N windows; explicit `""` opts out).
    - `max_results` (default `10`).
    - `extra_params` (JSON object merged onto connector arguments at poll time).
- **Nested Collapsible Section: Custom Connectors (Collapsed by Default)**:
  - **Summary badge**: `0 configured`, or `<active> active · <top 3 names [+rest]>` (or `<active>/<total> active · ...` when some are disabled).
  - Allows attaching any additional read-only Hermes connector tool (for example, Notion, Linear, GitHub) without writing Python code.
  - Fields per entry: unique `name`, connector `tool` (`connectors__<app>__<ACTION>`), `params` (JSON object), optional `items_path` (dotted path or auto-discovered), `id_field`, `title_field`, `timestamp_field`, and `snippet_field`.
  - **Read-Only Guard**: Tools containing write/mutation/delete/send verbs are rejected with HTTP 400 on save and blocked before dispatch at poll time.

## [UI-003] Observability & Debugging

### 6. Active Follow-Up Timers (Expanded When Active Timers Exist, Collapsed When 0)

- **Summary badge**: `0 active`, or `<N> active · next in <relative>` (or `next due now` when past due).
- Lists pending 1-shot follow-up timers (`title`, `due_at`, `id`) with per-timer **Cancel** (`DELETE /routes/{route_id}/timers/{timer_id}`) and an inline **Add Follow-up** form (`POST /routes/{route_id}/timers`) accepting human-friendly `delay` strings (e.g. `"1h30m"`, `"45m"`, `"2d"`), `delay_minutes`, or `due_at`.

### 7. Recent Wake Runs & Source Errors (Expanded by Default)

- **Summary badge**: `<total> runs · last <decision|none> · <N> error(s)` (highlighted with warning tone when `errorCount > 0`).
- Displays a newest-first paginated table (`GET /routes/{route_id}/runs?limit=20&offset=0`) with `Showing X–Y of N` and **Prev / Next** controls.
- Columns: `Trigger`, `Decision`, **`Fetched`** (total Inbox items fetched in that run), `Changed`, `Timers`, `Finished`, and `Errors`.

### 3. Clickable Run Trace Inspector

- Clicking any run row fetches `GET /routes/{route_id}/runs/{run_id}` and expands an inline detail panel showing:
  - **Decision & Triage**: `decision`, `triage.mode` (`light` / `full`), `triage.workspace_dir`, `notify`, `urgency`, exact `reason`, and `selected_item_ids` (or why triage was skipped).
  - **Fetched Inbox Items**: Every item returned during that poll with status badges (`seeded`, `changed`, `historical_absorbed`, `unchanged`), `source`, `title`, `timestamp`, and `unread` flag.
  - **Due Timers**, **Source Errors**, and **Delivery** status with collapsible `payload_preview`.
  - **Item-Level "Why" Replay**: Selecting a tracked item from the Run Trace opens a chronological read-only replay of that item's observed history (`seeded`/`changed` transitions, `snapshot_hash` changes, matched `triage_rules`, triage reasoning, `remind_before` scheduling/firing, and `outbox` delivery outcomes), matching the chat `waltz_explain_item` view.
  - Graceful fallback message for historical runs recorded before trace logging existed.

### 4. Operator Skill Viewer

- A collapsible header toggle loads `GET /skills` and renders the bundled `skills/hermes-waltz/SKILL.md` (including tools, source & query pitfalls, and `[hermes-waltz]` wake payload handling) read-only inside the Webapp.

## Validation & Non-Goals

- **Strict Validation**: Invalid `HH:MM` values, unknown IANA timezones, malformed JSON in `extra_params`/`params`, invalid `triage_mode`, oversized `brief_instructions`/`triage_instructions`, invalid or oversized `triage_rules` / `auto_actions` (max 100 rules each, title <= 120 chars, instruction <= 3,000 chars, optional `sources` list of non-empty strings), or write-capable connector tools are rejected before mutating SQLite.
- **Non-Goals (Deferred)**:
  - Creating brand-new channel bindings from the Webapp without an existing human-active chat session (`waltz_bind` remains chat-initiated so `SessionAuthority` is satisfied).
  - Implementing a separate Waltz approval queue or approval UI inside the Webapp (execution approvals are delegated directly to the bound channel's Hermes approval policy).
