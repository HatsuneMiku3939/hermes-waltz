# 004 — Built-In Inbox Connectors

## Purpose

Define the canonical product requirements, configuration options, default values, and lifecycle contracts for every **first-class built-in Inbox connector** in Hermes Waltz:

- **Implemented (`v0.15.0`):** `googlecalendar`, `gmail`
- **Planned Expansion:** `googletasks`, `linear`, `notion`

This PRD complements [001 — Product & User Experience](001-product.md) (vision and quiet-by-default rhythm), [002 — Settings UI & Operator Controls](002-settings-ui.md) (Webapp sidebar UI and `waltz_configure` parity), and [003 — Sources, Triage & Post-Triage Automation](003-sources-triage-automation.md) (triage, `remind_before`, and `Auto-Actions`).

---

## 1. Built-In Connectors vs. Custom Connectors

Hermes Waltz supports two tiers of external Inbox sources:

1. **First-Class Built-In Connectors**: Dedicated Python adapters under `waltz/sources/` with first-class Webapp configuration cards, typed validation in `waltz/sources/validation.py`, explicit read-only tool allowlist entries in `READONLY_CONNECTOR_ALLOWLIST`, and optional bounded `refetch_items()` vanished-item detection.
   - Reserved for widely used personal and developer Inbox/deadline sources whose APIs benefit from domain-specific query shaping (time windows, pagination, client-side filtering, URL normalization, or multi-step ID resolution).
2. **Custom Connectors (`custom_sources`)**: Zero-code read-only connector mappings configured per route (`connectors__<app>__<ACTION>` + JSON `params` + response field paths).
   - Remains the recommended escape hatch for niche, workspace-specific, or high-complexity sources (for example, Slack, Jira, Todoist, Sentry, or database-specific Notion queries requiring distinct per-database filters).

### Deliberate Exclusion: Slack

Slack is intentionally **excluded** from the first-class built-in connector tier for now. Reliable Slack polling spans multiple incompatible dimensions (bot vs. user OAuth tokens, main channel timeline vs. threaded replies, channel-level unread markers vs. workspace-wide search). Maintaining a single built-in Slack adapter would add disproportionate complexity relative to its value; operators who want Slack monitoring can attach `connectors__slack__SEARCH_MESSAGES`, `connectors__slack__FETCH_CONVERSATION_HISTORY`, or `connectors__slack__LIST_UNREAD_CHANNEL_MESSAGES` via Custom Connectors.

---

## 2. Shared Product Invariants (All Built-In Connectors)

Every built-in connector MUST uphold the following invariants:

1. **Strict Read-Only Enforcement**: Every polling and refetch tool is explicitly enumerated in `READONLY_CONNECTOR_ALLOWLIST` (`waltz/sources/connector_port.py`) and checked via `enforce_readonly_allowlist()` before dispatch. Built-in source polling never writes, mutates, or sends external data.
2. **Bounded Pagination & Truncation Signaling**: Multi-page polling caps both page count (`max_pages`, default `5`) and total items (`max_total_items`, default `50`). When a cap is reached or a partial page/sub-query fails, the adapter sets `last_poll_truncated = True` so `WaltzKernel` skips vanished-item detection for that cycle rather than emitting false vanished alerts.
3. **Stable-Field Snapshot Hashing**: `snapshot_hash` is computed only over semantically meaningful, stable fields so unchanged items stay silent across polls (`SILENT`, zero LLM tokens). Volatile API metadata (request IDs, ephemeral scores, fetch timestamps) is excluded.
4. **Compact Excerpts & Lazy Fetch**: Free-text excerpts (`snippet`) are capped at `MAX_SNIPPET_LENGTH = 200` characters to control token cost and prompt-injection exposure. Full bodies, comments, or page blocks are fetched lazily by Hermes using `item_id` only when needed.
5. **Normalized Timestamps & `remind_before` Compatibility**:
   - `metadata["timestamp"]` holds an ISO-8601 UTC timestamp representing the item's creation or last update time so Waltz's `seeded_at` historical absorption guard works deterministically.
   - Deadline-bearing sources populate `metadata["due_at"]` (or `metadata["start"]` for calendar events) so triage can schedule `remind_before` lead-time reminders without source-specific kernel code.
6. **First-Class Vanished-Item Detection (`v0.15.0` Contract)**:
   - Each built-in connector exposes `track_vanished: bool` and `max_refetch_per_poll: int` (`1`–`50`, default `10`) alongside a bounded `refetch_items(item_ids: list[str]) -> RefetchResult` hook.
   - Confirmed `404` / `410` / `NOT_FOUND` responses emit `status: "deleted"`; burst overflows (`len(vanished) > max_refetch_per_poll`) and transient `429` / `5xx` errors fall back once to `status: "vanished"` with `in_latest_poll = 0`.
7. **Zero-Redeploy Parity**: Every option is editable live from both the Hermes Webapp `Waltz` sidebar (`desktop/plugin.js`) and chat (`waltz_configure`), backed by shared validation in `waltz/sources/validation.py`, plus an `extra_params` JSON escape hatch for provider-specific parameters.

---

## 3. Built-In Connector Catalog

### 3.1 Google Calendar (`googlecalendar`) — *Implemented (`v0.15.0`)*

- **Purpose**: Watch upcoming schedule changes, cancellations, reschedules, and imminent events.
- **Read-Only Tools**:
  - Poll: `connectors__googlecalendar__EVENTS_LIST`
  - Refetch: `connectors__googlecalendar__EVENTS_GET`
- **Dedicated Options & Defaults**:
  - `calendar_id` (`str`, default `"primary"`)
  - `lookahead_hours` (`int`, `1`–`720`, default `24`)
  - `max_results` (`int`, `1`–`100`, default `10`)
  - `single_events` (`bool`, default `true`)
  - `order_by` (`str | null`, default `"startTime"`)
  - `track_vanished` (`bool`, default `true`)
  - `max_refetch_per_poll` (`int`, `1`–`50`, default `10`)
  - `extra_params` (`object`, default `{}`)
- **Normalized Event (`kind: "calendar_event"`)**:
  - `item_id`: Google Calendar event `id`
  - `stable_fields`: `id`, `updated`, `status`, `start`, `end`, `summary`, `has_location`
  - `metadata`: `summary`, `status`, `start`, `end`, `location`, `has_location`, `organizer`, `attendees` (up to `15`), `participants`
  - **Window Expiry Guard**: Past events (`start <= started_dt`) naturally leave the lookahead window and are cleared silently without triggering vanished refetch.

### 3.2 Gmail (`gmail`) — *Implemented (`v0.15.0`)*

- **Purpose**: Watch unread or query-matched incoming emails for high-signal alerts and optional `full`-mode background housekeeping.
- **Read-Only Tools**:
  - Poll: `connectors__gmail__FETCH_EMAILS`
  - Refetch: `connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID` (`format="metadata"`)
- **Dedicated Options & Defaults**:
  - `query` (`str | null`, default `"in:inbox is:unread"`)
  - `max_results` (`int`, `1`–`100`, default `10`)
  - `track_vanished` (`bool`, default `false` — bulk read/archive is common; opt-in when read/archive/delete transitions are desired)
  - `max_refetch_per_poll` (`int`, `1`–`50`, default `10`)
  - `extra_params` (`object`, default `{}`)
- **Normalized Event (`kind: "email_message"`)**:
  - `item_id`: Gmail `messageId` / `id`
  - `stable_fields`: `id`, `threadId`, `labels`, `timestamp`
  - `metadata`: `unread`, `labels`, `subject`, `sender`, `thread_id`, `participants`, `timestamp`, `snippet` (capped at `200` chars)

### 3.3 Google Tasks (`googletasks`) — *Planned*

- **Purpose**: Complete the personal Google Workspace trio (Calendar + Gmail + Tasks) by tracking active to-dos, due dates, edits, and task completion/deletion across task lists.
- **Read-Only Tools**:
  - Poll: `connectors__googletasks__LIST_ALL_TASKS`
  - Refetch: `connectors__googletasks__GET_TASK` (requires both `tasklist_id` and `task_id`)
- **Dedicated Options & Defaults**:
  - `show_completed` (`bool`, default `false` — overrides the API default `true` to prevent historical completed-task floods)
  - `show_assigned` (`bool`, default `false`)
  - `due_lookahead_days` (`int | null`, `1`–`365`, default `null` — when set, passes `dueMax = now + N days`; left `null` by default because Google Tasks omits tasks without a due date whenever `dueMax` is supplied)
  - `tasklist_filter` (`list[str]`, default `[]` — optional case-insensitive list of task list IDs or titles to include client-side; empty means all lists)
  - `max_results` (`int`, `1`–`100`, default `50` — mapped to `max_tasks_total`)
  - `track_vanished` (`bool`, default `true` — task completion/deletion is low-frequency and high-signal for triage and follow-up cleanup)
  - `max_refetch_per_poll` (`int`, `1`–`50`, default `10`)
  - `extra_params` (`object`, default `{}`)
- **Normalized Event (`kind: "google_task"`)**:
  - `item_id`: `"{tasklist_id}/{task_id}"` (composite key encoding both IDs required by `GET_TASK`)
  - `stable_fields`: `id`, `tasklist_id`, `updated`, `status`, `title`, `due`, `parent`
  - `metadata`: `title`, `status`, `due_at` (`due`), `timestamp` (`updated`), `tasklist_id`, `tasklist_title`, `parent`, `snippet` (`notes` capped at `200` chars)

### 3.4 Linear (`linear`) — *Planned*

- **Purpose**: Watch assigned or project-scoped engineering issues, priority/state changes, due dates, and issue completion/cancellation.
- **Read-Only Tools**:
  - Poll: `connectors__linear__LIST_LINEAR_ISSUES` (`include_transitions` always `false` unless explicitly overridden via `extra_params`)
  - Refetch: `connectors__linear__GET_LINEAR_ISSUE` (`issue_id`)
  - Helper: `connectors__linear__GET_CURRENT_USER` (cached once per adapter instance when `assignee_id == "me"` requires UUID resolution)
- **Dedicated Options & Defaults**:
  - `assignee_id` (`str`, default `"me"` — `"me"` filters to the authenticated user; empty string `""` polls all accessible issues; explicit Linear user UUID also accepted)
  - `project_id` (`str`, default `""` — optional Linear project UUID filter)
  - `exclude_completed` (`bool`, default `true` — client-side exclusion of `completed` and `canceled` workflow state types, since `LIST_LINEAR_ISSUES` does not expose a server-side state filter)
  - `max_results` (`int`, `1`–`100`, default `50` — bounded pagination via `first` and `after`)
  - `track_vanished` (`bool`, default `true` — detects completion, cancellation, reassignment, or archival/deletion cleanly)
  - `max_refetch_per_poll` (`int`, `1`–`50`, default `10`)
  - `extra_params` (`object`, default `{}`)
  - *YAGNI Note*: Additional client-side filters (`team_keys`, `priorities`, `labels`) are intentionally deferred until real operator demand warrants dedicated UI fields; `extra_params` remains available in the meantime.
- **Normalized Event (`kind: "linear_issue"`)**:
  - `item_id`: Linear issue UUID (`id`)
  - `stable_fields`: `id`, `updatedAt`, `state_name`, `priority`, `assignee_id`, `dueDate`, `title`
  - `metadata`: `identifier` (e.g. `ENG-123`), `title`, `state`, `state_type`, `priority`, `assignee`, `project`, `due_at` (`dueDate`), `timestamp` (`updatedAt`), `url`, `snippet` (`description` capped at `200` chars)

### 3.5 Notion (`notion`) — *Planned*

- **Purpose**: Watch one or more Notion databases (such as task trackers, project portals, or personal records) for newly added or edited rows and upcoming due dates.
- **Read-Only Tools**:
  - Poll: `connectors__notion__QUERY_DATABASE_WITH_FILTER` (chosen over `SEARCH_NOTION_PAGE` because Notion search indexing lags and may omit recent items)
  - Refetch: `connectors__notion__FETCH_ROW` (`page_id`)
- **Dedicated Options & Defaults**:
  - `database_ids` (`list[str]`, required when `notion` is enabled, `1`–`10` entries — accepts 32-char UUIDs with or without hyphens, or full Notion database URLs from which the UUID is extracted automatically)
  - `filter` (`object | null`, default `null` — optional Notion server-side filter JSON applied to each queried database)
  - `sort_timestamp` (`"last_edited_time" | "created_time"`, default `"last_edited_time"`, always sorted `descending`)
  - `title_property` (`str`, default `""` — optional property name; when empty, the adapter auto-detects the row's `type == "title"` property per database)
  - `status_property` (`str`, default `""` — optional property name, e.g., `"Status"`)
  - `due_property` (`str`, default `""` — optional date property name, e.g., `"Due Date"`, mapped to `metadata["due_at"]` for `remind_before`)
  - `max_results` (`int`, `1`–`100`, default `25` — per-database query cap with bounded overall pagination)
  - `track_vanished` (`bool`, default `false` — avoids noise when older rows slide out of an unfiltered top-N `last_edited_time` window; operators using status-filtered task databases can opt in)
  - `max_refetch_per_poll` (`int`, `1`–`50`, default `10`)
  - `extra_params` (`object`, default `{}`)
- **Normalized Event (`kind: "notion_db_item"`)**:
  - `item_id`: Notion page UUID (`page.id`, workspace-globally unique across databases)
  - `stable_fields`: `id`, `last_edited_time`, `archived`, `title`, `status`, `due`
  - `metadata`: `database_id`, `title`, `status`, `due_at` (date property `start`), `timestamp` (`last_edited_time`), `created_time`, `url`, `snippet` (compact text-property summary capped at `200` chars)

---

## 4. User-Visible Acceptance Criteria

1. Operators can enable any combination of `googlecalendar`, `gmail`, `googletasks`, `linear`, and `notion` on a route via either `waltz_bind` / `waltz_configure` or the Webapp `Waltz` sidebar without restarting Hermes.
2. Each built-in connector renders its own collapsible/toggleable configuration block in `desktop/plugin.js` with sensible defaults, validation feedback on invalid values (such as empty `database_ids` when `notion` is enabled, or out-of-range `max_refetch_per_poll`), and round-trip persistence through `/api/plugins/hermes-waltz/routes/{route_id}`.
3. Baseline seeding (`seed=True`) absorbs existing items silently for all five connectors; subsequent polls emit `SILENT` when nothing changed and surface only meaningful new, updated, or vanished/deleted items.
4. All five connectors remain strictly read-only, keep `waltz/kernel/` free of Hermes/FastAPI imports, and pass full offline unit and Dashboard API round-trip tests.
