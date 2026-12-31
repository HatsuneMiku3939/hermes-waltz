# 004 — Built-In Inbox Connectors

## Purpose

This document defines product requirements, configuration options, default values, and lifecycle contracts for every first-class built-in hosted connector in Hermes Waltz:

- **Implemented:** `googlecalendar`, `gmail`, `googletasks`, `linear`, `notion`

This PRD complements [001 — Product & User Experience](001-product.md) (vision and quiet-by-default rhythm), [002 — Settings UI & Operator Controls](002-settings-ui.md) (Webapp sidebar UI and `waltz_configure` parity), and [003 — Sources, Triage & Post-Triage Automation](003-sources-triage-automation.md) (built-in phone plugin sources, custom sources, triage, `remind_before`, and `Auto-Actions`).

---

## 1. Source Tiers in Hermes Waltz

Hermes Waltz supports three categories of read-only Inbox sources:

1. **First-Class Built-In Hosted Connectors** (`googlecalendar`, `gmail`, `googletasks`, `linear`, `notion`): Dedicated Python adapters under `waltz/sources/` backed by `ConnectorPort`. Each adapter has a dedicated configuration panel in the Webapp sidebar (`desktop/src/`), typed validation in `waltz/sources/validation/source_configs.py`, explicit entries in `READONLY_CONNECTOR_ALLOWLIST`, and bounded `refetch_items()` support for vanished-item detection. This tier covers widely used personal and developer Inbox and deadline sources whose APIs need domain-specific query shaping (time windows, cursor pagination, client-side filtering, URL UUID extraction, or `"me"` user resolution).
2. **Built-In Plugin Sources** (`phone_reminders`, `phone_calendar`): Dedicated read-only adapters in `waltz/sources/phone.py` backed by `PluginToolPort` and `READONLY_PHONE_TOOLS`. Covered in [PRD 003](003-sources-triage-automation.md) and [Design 004](../design/004-readonly-tool-polling.md).
3. **Custom Sources (`custom_sources`)**: Zero-code read-only source mappings configured per route across hosted connectors (`kind: "connector"`), plain MCP tools (`kind: "mcp"`), and plugin tools (`kind: "plugin"`). Custom Sources remain the escape hatch for niche, workspace-specific, or high-complexity tools (such as Slack, Jira, Todoist, Sentry, or Notion queries that need distinct filters per database).

---

## 2. [SRC-004] Shared Product Invariants

Every built-in hosted connector MUST uphold eight invariants:

1. **Strict Read-Only Allowlist**: Each polling and refetch tool name appears in `READONLY_CONNECTOR_ALLOWLIST` (`waltz/sources/connector_port.py`) and passes `enforce_readonly_allowlist()` before every `connector.call_readonly(...)` dispatch. Built-in source polling never writes, mutates, or sends external data.
2. **Bounded Pagination and Truncation Signaling**: Multi-page polling caps both page count (`max_pages`, default `5`, or `max_pages_per_db = 3` for multi-database Notion polling) and total items (`max_total_items`, default `50` or `100`). When polling hits a cap, detects a duplicate page cursor, or fails on a later page or sub-query, the adapter sets `last_poll_truncated = True`. `WaltzKernel` then skips vanished-item detection for that cycle instead of raising false vanished alerts.
3. **Stable-Field Snapshot Hashing**: `snapshot_hash` hashes only semantically meaningful, stable fields so unchanged items stay `SILENT` across polls (zero LLM tokens). Volatile API metadata (request IDs, ephemeral relevance scores, fetch timestamps) stays out of the hash.
4. **Compact Excerpts and Lazy Fetch**: Free-text excerpts (`snippet`) cap at `MAX_SNIPPET_LENGTH = 200` characters to bound token spend and prompt-injection exposure. Hermes fetches full email bodies, issue comments, or page blocks on demand using `item_id` only when triage or the user asks for them.
5. **[SRC-005] Normalized Timestamps, Lifecycle, and `remind_before` Compatibility**:
   - `metadata["timestamp"]` stores an ISO-8601 UTC timestamp for item creation or last update so Waltz's `seeded_at` historical absorption guard works deterministically.
   - Deadline-bearing sources populate `metadata["due_at"]` (or `metadata["start"]` for calendar events) using timezone-aware ISO-8601 for timed deadlines (`remind_before` eligible) or `YYYY-MM-DD` with `all_day: true` for date-only items (surfaced in Daily Brief `upcoming` and triage reference context; see [Design 008](../design/008-time-and-all-day-contract.md)).
   - Sources normalize kernel-facing `metadata["lifecycle"]` into the closed enum (`active`, `completed`, `cancelled`, `archived`, `deleted`, including optional `lifecycle_map` on `notion` and `custom_sources`) so inactive items drop out of upcoming/reminder filters while preserving raw upstream `metadata["status"]` for display and triage (see [Design 009](../design/009-item-lifecycle-and-status-contract.md)).
6. **First-Class Vanished-Item Detection**:
   - Each built-in connector exposes `track_vanished: bool` and `max_refetch_per_poll: int` (`1` to `50`, default `10`) alongside `refetch_items(item_ids: list[str]) -> RefetchResult`.
   - Confirmed `404`, `410`, or `NOT_FOUND` responses emit `status: "deleted"`. Burst overflows (`len(vanished) > max_refetch_per_poll`) and transient `429` or `5xx` errors fall back once to `status: "vanished"` with `in_latest_poll = 0` (see [Design 002](../design/002-vanished-item-refetch.md)).
7. **Zero-Redeploy Parity**: Operators can edit every connector option live from both the Hermes Webapp `Waltz` sidebar (`desktop/src/`, bundled to `desktop/plugin.js`) and chat (`waltz_configure`), backed by one validation layer (`waltz/sources/validation/source_configs.py` and `apply.py`) and persisted in SQLite `routes.settings_json`.
8. **Route-Scoped Multi-Account Pinning (`connector_alias`)**: Each built-in hosted connector supports an optional top-level `connector_alias` (`str | null`, default `null`) to target one account when multiple accounts are connected for the same app. Waltz trims and persists `connector_alias` across restarts and partial rebinds, forwards it on list polls, auxiliary lookups (`connectors__linear__GET_CURRENT_USER`), and vanished-item refetches without leaking list-only `extra_params`, and rejects changing or clearing an already pinned alias on the same route (operators bind a new route to switch accounts; see [Design 007](../design/007-built-in-connectors.md)).

---

## 3. Built-In Connector Catalog

### 3.1 Google Calendar (`googlecalendar`) — Implemented (`v0.15.0`)

- **Purpose**: Watch upcoming schedule changes, cancellations, reschedules, and imminent events.
- **Read-Only Tools**:
  - Poll: `connectors__googlecalendar__EVENTS_LIST`
  - Refetch: `connectors__googlecalendar__EVENTS_GET`
- **Dedicated Options and Defaults**:
  - `calendar_id` (`str`, default `"primary"`)
  - `lookahead_hours` (`int`, `1` to `720`, default `24`)
  - `max_results` (`int`, `1` to `100`, default `10`)
  - `single_events` (`bool`, default `true`)
  - `order_by` (`str | null`, default `"startTime"`)
  - `track_vanished` (`bool`, default `true`)
  - `max_refetch_per_poll` (`int`, `1` to `50`, default `10`)
  - `connector_alias` (`str | null`, default `null`; optional Hermes connector alias pinned per route)
  - `extra_params` (`object`, default `{}`)
- **Normalized Event (`kind: "calendar_event"`)**:
  - `item_id`: Google Calendar event `id`
  - `stable_fields`: `id`, `updated`, `status`, `start`, `end`, `summary`, `has_location`
  - `metadata`: `summary`, `status`, `start`, `end`, `location`, `has_location`, `organizer`, `attendees` (up to `15`), `participants`
  - **Window Expiry Guard**: Past events (`start <= started_dt`) leave the lookahead window naturally and clear silently without triggering vanished refetch.

### 3.2 Gmail (`gmail`) — Implemented (`v0.15.0`)

- **Purpose**: Watch unread or query-matched incoming emails for high-signal alerts and optional `full`-mode background housekeeping.
- **Read-Only Tools**:
  - Poll: `connectors__gmail__FETCH_EMAILS`
  - Refetch: `connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID` (`format="metadata"`)
- **Dedicated Options and Defaults**:
  - `query` (`str | null`, default `"in:inbox is:unread"`)
  - `max_results` (`int`, `1` to `100`, default `10`)
  - `track_vanished` (`bool`, default `false`; bulk read/archive is common, so operators opt in when they want read, archive, or delete transitions tracked)
  - `max_refetch_per_poll` (`int`, `1` to `50`, default `10`)
  - `connector_alias` (`str | null`, default `null`; optional Hermes connector alias pinned per route)
  - `extra_params` (`object`, default `{}`)
- **Normalized Event (`kind: "email_message"`)**:
  - `item_id`: Gmail `messageId` or `id`
  - `stable_fields`: `id`, `threadId`, `labels`, `timestamp`
  - `metadata`: `unread`, `labels`, `subject`, `sender`, `thread_id`, `participants`, `timestamp`, `snippet` (capped at `200` chars)

### 3.3 Google Tasks (`googletasks`) — Implemented

- **Purpose**: Complete the personal Google Workspace set (Calendar, Gmail, Tasks) by tracking active to-dos, due dates, edits, and task completion or deletion across task lists.
- **Read-Only Tools**:
  - Poll: `connectors__googletasks__LIST_ALL_TASKS`
  - Refetch: `connectors__googletasks__GET_TASK` (requires both `tasklist_id` and `task_id`)
- **Dedicated Options and Defaults**:
  - `show_completed` (`bool`, default `false`; overrides the API default `true` to prevent historical completed-task floods)
  - `show_assigned` (`bool`, default `false`)
  - `due_lookahead_days` (`int | null`, `1` to `365`, default `null`; when set, sends `dueMax = now + N days`; defaults to `null` because Google Tasks omits tasks without a due date whenever `dueMax` is present)
  - `tasklist_filter` (`list[str]`, default `[]`; optional case-insensitive list of task list IDs or titles filtered client-side; empty polls all lists)
  - `max_results` (`int`, `1` to `100`, default `50`; mapped to `max_tasks_total`)
  - `track_vanished` (`bool`, default `true`; task completion and deletion happen at low frequency and carry high signal for triage and follow-up cleanup)
  - `max_refetch_per_poll` (`int`, `1` to `50`, default `10`)
  - `connector_alias` (`str | null`, default `null`; optional Hermes connector alias pinned per route)
  - `extra_params` (`object`, default `{}`)
- **Normalized Event (`kind: "google_task"`)**:
  - `item_id`: `"{tasklist_id}/{task_id}"` (composite key encoding both IDs required by `GET_TASK`)
  - `stable_fields`: `id`, `tasklist_id`, `updated`, `status`, `title`, `due`, `parent`
  - `metadata`: `title`, `status`, `due_at` (`due`), `timestamp` (`updated`), `tasklist_id`, `tasklist_title`, `parent`, `snippet` (`notes` capped at `200` chars)

### 3.4 Linear (`linear`) — Implemented

- **Purpose**: Watch assigned or project-scoped engineering issues, priority and state changes, due dates, and issue completion or cancellation.
- **Read-Only Tools**:
  - Poll: `connectors__linear__LIST_LINEAR_ISSUES` (`include_transitions` defaults to `false` unless overridden in `extra_params`)
  - Refetch: `connectors__linear__GET_LINEAR_ISSUE` (`issue_id`)
  - Helper: `connectors__linear__GET_CURRENT_USER` (cached once per adapter instance when `assignee_id == "me"` needs UUID resolution)
- **Dedicated Options and Defaults**:
  - `assignee_id` (`str`, default `"me"`; `"me"` filters to the authenticated user, `""` polls all accessible issues, and explicit Linear user UUIDs pass through directly)
  - `project_id` (`str`, default `""`; optional Linear project UUID filter)
  - `exclude_completed` (`bool`, default `true`; client-side exclusion of `completed` and `canceled` workflow state types because `LIST_LINEAR_ISSUES` has no server-side state filter)
  - `max_results` (`int`, `1` to `100`, default `50`; bounded cursor pagination via `first` and `after`)
  - `track_vanished` (`bool`, default `true`; detects completion, cancellation, reassignment, archival, and deletion)
  - `max_refetch_per_poll` (`int`, `1` to `50`, default `10`)
  - `connector_alias` (`str | null`, default `null`; optional Hermes connector alias pinned per route)
  - `extra_params` (`object`, default `{}`)
  - *YAGNI scope*: Extra client-side filters (`team_keys`, `priorities`, `labels`) stay out of v1 until real operator usage calls for dedicated UI fields; `extra_params` covers custom query parameters in the meantime.
- **Normalized Event (`kind: "linear_issue"`)**:
  - `item_id`: Linear issue UUID (`id`)
  - `stable_fields`: `id`, `updatedAt`, `state_name`, `priority`, `assignee_id`, `dueDate`, `title`, `archived`
  - `metadata`: `identifier` (for example `ENG-123`), `title`, `state`, `state_type`, `status` (`"archived"` when `archivedAt` is set), `priority`, `assignee`, `project`, `due_at` (`dueDate`), `timestamp` (`updatedAt`), `url`, `snippet` (`description` capped at `200` chars)

### 3.5 Notion (`notion`) — Implemented

- **Purpose**: Watch one or more Notion databases (task trackers, project portals, personal records) for added or edited rows and upcoming due dates.
- **Read-Only Tools**:
  - Poll: `connectors__notion__QUERY_DATABASE_WITH_FILTER` (chosen over `SEARCH_NOTION_PAGE` because Notion search indexing lags behind writes and can omit recent rows)
  - Refetch: `connectors__notion__FETCH_ROW` (`page_id`)
- **Dedicated Options and Defaults**:
  - `database_ids` (`list[str]`, required when `notion` is enabled, `1` to `10` entries; accepts 32-char UUIDs with or without hyphens, or full Notion database URLs whose UUID is extracted automatically)
  - `filter` (`object | null`, default `null`; optional Notion server-side filter JSON applied to each queried database)
  - `sort_timestamp` (`"last_edited_time" | "created_time"`, default `"last_edited_time"`, sorted `descending`)
  - `title_property` (`str`, default `""`; optional property name; when empty, the adapter auto-detects the row's `type == "title"` property per database)
  - `status_property` (`str`, default `""`; optional property name such as `"Status"`)
  - `due_property` (`str`, default `""`; optional date property name such as `"Due Date"`, mapped to `metadata["due_at"]` for Daily Brief/reference context and, when timed, `remind_before`)
  - `max_results` (`int`, `1` to `100`, default `25`; per-database query cap with bounded pagination)
  - `track_vanished` (`bool`, default `false`; avoids noise when older rows slide out of an unfiltered top-N `last_edited_time` window; operators with status-filtered task databases can opt in)
  - `max_refetch_per_poll` (`int`, `1` to `50`, default `10`)
  - `connector_alias` (`str | null`, default `null`; optional Hermes connector alias pinned per route)
  - `extra_params` (`object`, default `{}`)
- **Normalized Event (`kind: "notion_db_item"`)**:
  - `item_id`: Notion page UUID (`page.id`, workspace-globally unique across databases)
  - `stable_fields`: `id`, `last_edited_time`, `archived`, `title`, `status`, `due`
  - `metadata`: `database_id`, `title`, `status`, `due_at` (date property `start`), `timestamp` (`last_edited_time`), `created_time`, `url`, `snippet` (compact text-property summary capped at `200` chars)

---

## 4. User-Visible Acceptance Criteria

1. Operators can enable any combination of `googlecalendar`, `gmail`, `googletasks`, `linear`, and `notion` on a route via `waltz_bind`, `waltz_configure`, or the Webapp `Waltz` sidebar without restarting Hermes.
2. Each built-in connector renders its own configuration panel in the Webapp sidebar (`desktop/src/components/route-card/SourceConfigSection.mjs`, bundled into `desktop/plugin.js`) with sensible defaults, validation feedback on invalid values (such as missing `database_ids` when `notion` is enabled, or out-of-range `max_refetch_per_poll`), and round-trip persistence through `PUT /api/plugins/hermes-waltz/routes/{route_id}`.
3. Baseline seeding (`seed=True`) absorbs existing items silently across all five connectors. Subsequent polls stay `SILENT` when nothing changed and surface only meaningful new, updated, or vanished/deleted items.
4. All five connectors enforce `READONLY_CONNECTOR_ALLOWLIST`, keep `waltz/kernel/` free of Hermes or FastAPI imports, and pass offline unit, Dashboard API, mypy strict, and desktop UI tests.
5. For multi-account setups, operators can set top-level `connector_alias` on any of the five built-in hosted connectors via `waltz_bind`, `waltz_configure`, or the Webapp sidebar; the alias persists across restarts and partial rebinds, applies to list, auxiliary, and refetch calls, and cannot be silently mutated or cleared on the same route.
