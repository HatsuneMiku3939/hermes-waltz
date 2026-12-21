# 007 — Built-In Connectors

## Purpose

This document specifies the adapter contracts, shared helper reuse, allowlist additions, configuration validation, registry wiring, Dashboard API updates, and desktop UI module changes needed to add three first-class built-in hosted connectors (`googletasks`, `linear`, and `notion`) alongside `googlecalendar` and `gmail`.

Product requirements and defaults live in [PRD 004 — Built-In Inbox Connectors](../prd/004-built-in-connectors.md). Vanished-item detection and `RefetchResult` semantics live in [Design 002 — Vanished Item Detection & Bounded Refetch](002-vanished-item-refetch.md). Threat model and read-only trust boundaries live in [Design 006 — Security Model & Trust Boundaries](006-security-model.md). Unified time metadata and `all_day` normalization rules (including Google Tasks date-only normalization and timed-only `remind_before` semantics) live in [Design 008 — Time Semantics and All-Day Item Contract](008-time-and-all-day-contract.md).

---

## 1. Architectural and Security Boundaries

1. **Zero Kernel Coupling**: `waltz/kernel/` stays pure Python and SQLite with zero imports from `hermes_cli`, `gateway`, `fastapi`, or `waltz/sources/`. No SQLite schema migration is needed because `inbox_events` (`item_id`, `kind`, `snapshot_hash`, `metadata_json`, `in_latest_poll`, `remind_before_json`) already handles all three connectors without source-specific columns.
2. **Per-Connector Adapter Isolation**: Each built-in connector lives in its own module under `waltz/sources/`:
   - `waltz/sources/googletasks.py` (`GoogleTasksSource`)
   - `waltz/sources/linear.py` (`LinearSource`)
   - `waltz/sources/notion.py` (`NotionSource`, `normalize_notion_database_id`)
3. **Strict Read-Only Allowlist Enforcement (Design 006, T3)**: Every tool invoked by these adapters MUST be added to `READONLY_CONNECTOR_ALLOWLIST` in `waltz/sources/connector_port.py` and checked via `enforce_readonly_allowlist()` before every `connector.call_readonly(...)` call. Adding these seven tools expands `READONLY_CONNECTOR_ALLOWLIST` from 4 entries to 11 entries.
4. **Untrusted Data and Resource Caps (Design 006, T1 & T6)**: Free-text excerpts (`snippet`) cap at `MAX_SNIPPET_LENGTH = 200` characters, pagination caps both page count and total item count, and vanished refetch stays bounded by `max_refetch_per_poll` (`1` to `50`, default `10`).

---

## 2. Read-Only Allowlist Additions (`waltz/sources/connector_port.py`)

Add seven read-only hosted connector tool names to `READONLY_CONNECTOR_ALLOWLIST`:

- `connectors__googletasks__LIST_ALL_TASKS`
- `connectors__googletasks__GET_TASK`
- `connectors__linear__LIST_LINEAR_ISSUES`
- `connectors__linear__GET_LINEAR_ISSUE`
- `connectors__linear__GET_CURRENT_USER`
- `connectors__notion__QUERY_DATABASE_WITH_FILTER`
- `connectors__notion__FETCH_ROW`

All seven names also satisfy `is_readonly_connector_tool()` (`LIST`, `GET`, `QUERY`, `FETCH` verbs; zero write verbs).

---

## 3. Shared Helper Reuse (`waltz/sources/connector_helpers.py`)

`waltz/sources/connector_helpers.py` already provides `unwrap_single_item_envelope()`, `poll_paginated_connector()`, and `refetch_connector_items()` for `GoogleCalendarSource` and `GmailSource`.

New adapters reuse these helpers wherever the upstream protocol matches, with two small, backward-compatible extensions to `refetch_connector_items()`:

- Optional `is_deleted_item: Callable[[dict[str, Any]], bool] | None = None`: When a single-item refetch succeeds HTTP-wise but returns a tombstone marker (such as Google Tasks `deleted: true`), `refetch_connector_items()` appends `item_id` to `deleted_ids` instead of emitting an active `InboxItem`.
- Optional `is_missing_payload_deleted: bool = False` (or adapter-level check in `extract_single` / `is_deleted_response`): Lets `LinearSource` treat a valid `GET_LINEAR_ISSUE` envelope with `data.issue is None` as `deleted_ids` rather than a transient `INVALID_RESPONSE` failure.

`GoogleCalendarSource` and `GmailSource` keep their existing call sites unchanged.

---

## 4. Adapter Specifications

### 4.1 `GoogleTasksSource` (`waltz/sources/googletasks.py`)

#### Constructor and Defaults

```python
class GoogleTasksSource:
    def __init__(
        self,
        connector: ConnectorPort,
        clock: Clock | None = None,
        show_completed: bool = False,
        show_assigned: bool = False,
        due_lookahead_days: int | None = None,
        tasklist_filter: list[str] | tuple[str, ...] | None = None,
        max_results: int = 50,
        extra_params: dict[str, Any] | None = None,
        *,
        track_vanished: bool = True,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
        max_total_items: int = 100,
        name: str = "googletasks",
    ) -> None: ...
```

#### Poll Behavior (`poll()`)

- Resets `self.last_poll_truncated = False`.
- Checks `enforce_readonly_allowlist("connectors__googletasks__LIST_ALL_TASKS")` before calling `self._connector.call_readonly(...)`.
- Builds arguments:
  - `showCompleted`: `self._show_completed`
  - `showAssigned`: `self._show_assigned`
  - `showDeleted`: `False`
  - `showHidden`: `False`
  - `max_tasks_total`: `self._max_results`
  - If `self._due_lookahead_days is not None`: `dueMax = (now_utc + timedelta(days=self._due_lookahead_days)).strftime("%Y-%m-%dT%H:%M:%SZ")`
  - Merges `self._extra_params` last.
- Extracts task lists from hosted connector envelopes (`response.data.tasks`, `response.data.items`, or a list directly under `response.data`).
- Sets `self.last_poll_truncated = True` if the response flags truncation (`truncated` or `is_truncated` is truthy) or if collected items reach `effective_cap = max(self._max_results, self._max_total_items)`.
- Applies client-side `tasklist_filter`: when non-empty, keeps only tasks whose `tasklist_id` or `tasklist_title` matches any configured entry (case-insensitive, stripped).
- Builds composite `item_id = f"{tasklist_id}/{task_id}"`. Skips malformed rows missing either ID.
- Normalizes (`kind="google_task"`):
  - `stable_fields`: `{"id": task_id, "tasklist_id": tasklist_id, "updated": updated, "status": status, "title": title, "due": due, "parent": parent}`
  - `metadata`: `{"title": title, "status": status, "due_at": due, "timestamp": updated, "tasklist_id": tasklist_id, "tasklist_title": tasklist_title, "parent": parent, "snippet": notes[:200]}` *(see [Design 008](008-time-and-all-day-contract.md) for date-only `YYYY-MM-DD` + `all_day: true` normalization of `due_at`)*

#### Vanished Refetch (`refetch_items(item_ids)`)

- Splits each `item_id` via `tasklist_id, sep, task_id = item_id.partition("/")`. Malformed IDs without `"/"` or with an empty side go into `failed_ids` without issuing a connector call.
- Calls `refetch_connector_items()` with `connectors__googletasks__GET_TASK` and `{"tasklist_id": tasklist_id, "task_id": task_id}` for valid composite IDs.
- Maps `404` / `410` / `NOT_FOUND` (via `is_not_found_connector_error`) and `raw.get("deleted") is True` to `deleted_ids`.
- Normalizes live tasks with `_normalize_raw_task()` (preserving `tasklist_id` from the composite key when `GET_TASK` omits it) so completed tasks emit `status: "completed"` with a changed `snapshot_hash`.

---

### 4.2 `LinearSource` (`waltz/sources/linear.py`)

#### Constructor and Defaults

```python
class LinearSource:
    def __init__(
        self,
        connector: ConnectorPort,
        clock: Clock | None = None,
        assignee_id: str = "me",
        project_id: str = "",
        exclude_completed: bool = True,
        max_results: int = 50,
        extra_params: dict[str, Any] | None = None,
        *,
        track_vanished: bool = True,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
        max_pages: int = 5,
        max_total_items: int = 100,
        name: str = "linear",
    ) -> None: ...
```

#### `"me"` Assignee Resolution

- When `self._assignee_id.lower() == "me"`:
  - Reuses an instance-level cache `self._resolved_me_id: str | None`.
  - When uncached, checks `enforce_readonly_allowlist("connectors__linear__GET_CURRENT_USER")` and calls `connectors__linear__GET_CURRENT_USER`, extracting `user.id` (falling back to `viewer.id` or top-level `id`).
  - Caches the resolved UUID on the instance for later polls.
  - If resolution fails, returns `([], error_msg)` instead of polling unfiltered workspace issues.
- When `self._assignee_id == ""`, omits `assignee_id` from query arguments.
- Otherwise passes the explicit UUID string.

#### Poll Behavior (`poll()`)

- Paginates `connectors__linear__LIST_LINEAR_ISSUES` up to `self._max_pages` using `first = min(self._max_results, effective_cap)` and `after = page_info.endCursor` while `page_info.hasNextPage` is truthy, with a duplicate-cursor guard (`seen_cursors`) matching `poll_paginated_connector()`.
- Sets `include_transitions: False` unless overridden in `extra_params`.
- Applies client-side `exclude_completed`: when `True`, skips issues whose `state.type` (case-insensitive) is `"completed"` or `"canceled"`.
- Sets `self.last_poll_truncated = True` if `effective_cap` or `max_pages` stops pagination while `hasNextPage` is still `True`, or if a later page fails after page 0 succeeded.
- Normalizes (`kind="linear_issue"`):
  - `item_id = str(raw.get("id") or "").strip()`
  - Parses nested fields defensively (`state`, `assignee`, `project` may be dicts or strings).
  - `archived = bool(raw.get("archivedAt"))`
  - `stable_fields`: `{"id": issue_id, "updatedAt": updated_at, "state_name": state_name, "priority": priority, "assignee_id": assignee_uid, "dueDate": due_date, "title": title, "archived": archived}`
  - `metadata`: `{"identifier": identifier, "title": title, "state": state_name, "state_type": state_type, "status": "archived" if archived else state_type, "priority": priority, "assignee": assignee_label, "project": project_name, "due_at": due_date, "timestamp": updated_at, "url": url, "snippet": description[:200]}`

#### Vanished Refetch (`refetch_items(item_ids)`)

- Uses `refetch_connector_items()` with `connectors__linear__GET_LINEAR_ISSUE` and `{"issue_id": item_id}`.
- Maps `404` / `410` / `NOT_FOUND`, as well as a successful response whose `data.issue` is explicitly `None`, to `deleted_ids`.
- Normalizes archived issues (`archivedAt` truthy) with `archived = True` and `metadata["status"] = "archived"`, and normalizes completed/canceled issues without applying `exclude_completed` so triage receives the updated `snapshot_hash`.

---

### 4.3 `NotionSource` (`waltz/sources/notion.py`)

#### UUID Normalization Helper

`normalize_notion_database_id(raw: str) -> str`:
- Accepts a 32-hex string (with or without hyphens) or a Notion database URL (such as `https://www.notion.so/workspace/Tasks-260beeb057b480dfacc9c3620f730dee?v=...`).
- Strips query parameters and fragments, extracts the 32-hex UUID, and returns canonical hyphenated lowercase UUID (`xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`). Raises `ValueError` if no valid UUID is found.

#### Constructor and Defaults

```python
class NotionSource:
    def __init__(
        self,
        connector: ConnectorPort,
        clock: Clock | None = None,
        database_ids: list[str] | tuple[str, ...] = (),
        filter_spec: dict[str, Any] | None = None,
        sort_timestamp: str = "last_edited_time",
        title_property: str = "",
        status_property: str = "",
        due_property: str = "",
        max_results: int = 25,
        extra_params: dict[str, Any] | None = None,
        *,
        track_vanished: bool = False,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
        max_pages_per_db: int = 3,
        max_total_items: int = 100,
        name: str = "notion",
    ) -> None: ...
```

#### Poll Behavior (`poll()`)

- If `self._database_ids` is empty, returns `([], "CONFIGURATION_ERROR: notion source requires at least one database_id")`.
- Checks `enforce_readonly_allowlist("connectors__notion__QUERY_DATABASE_WITH_FILTER")` before dispatching queries.
- Iterates over each normalized `database_id` in `self._database_ids`:
  - Sends `database_id`, `page_size = min(self._max_results, remaining_cap)`, `sorts = [{"timestamp": self._sort_timestamp, "direction": "descending"}]`, optional `filter = self._filter_spec`, and `extra_params`.
  - Paginates via `start_cursor = next_cursor` while `has_more` is truthy up to `max_pages_per_db` and per-database `max_results`, with a duplicate-cursor guard (`seen_cursors`).
  - **Partial-Failure Guard**: If any database query fails (permission error, schema mismatch on `filter`, or transient `5xx`), records the error, sets `self.last_poll_truncated = True` (preventing false vanished alerts for items in the failed database), and continues polling remaining databases. Returns `(inbox_items, joined_error)` if any database failed.
- Property extraction across heterogeneous database schemas:
  - **Title**: Uses `title_property` when configured and present in `page["properties"]`; otherwise scans `page["properties"]` for the first property with `type == "title"` and joins `plain_text` segments.
  - **Status**: When `status_property` is configured and present, extracts from `status.name`, `select.name`, `rich_text`, or `checkbox` (`"true"` / `"false"`). Missing property returns `""`.
  - **Due**: When `due_property` is configured and present with `type == "date"` and non-null `date.start`, extracts `date.start`. Missing property returns `""`.
  - **Snippet**: Joins up to `200` characters from non-title `rich_text`, `select`, and `multi_select` properties in deterministic sorted key order.
- Normalizes (`kind="notion_db_item"`):
  - `item_id = page_id` (UUID)
  - `archived = bool(raw.get("archived") or raw.get("in_trash"))`
  - `stable_fields`: `{"id": page_id, "last_edited_time": last_edited_time, "archived": archived, "title": title, "status": status, "due": due_at}`
  - `metadata`: `{"database_id": db_id, "title": title, "status": "archived" if archived else status, "due_at": due_at, "timestamp": last_edited_time, "created_time": created_time, "url": url, "snippet": snippet}`

#### Vanished Refetch (`refetch_items(item_ids)`)

- Uses `refetch_connector_items()` with `connectors__notion__FETCH_ROW` and `{"page_id": item_id}`.
- Maps `404` / `410` / `NOT_FOUND` to `deleted_ids`.
- Normalizes trashed or archived rows (`in_trash` or `archived` truthy) with `archived = True` and `metadata["status"] = "archived"`, and normalizes active rows via `_normalize_raw_row()` so status or filter transitions update `snapshot_hash`.

---

## 5. Validation, Registry, API, and Desktop UI Wiring

### 5.1 Configuration Validation (`waltz/sources/validation/`)

1. **`waltz/sources/validation/source_configs.py`**: Add three validators to `_SOURCE_CONFIG_VALIDATORS` alongside `gmail`, `googlecalendar`, `phone_reminders`, and `phone_calendar`:
   - `googletasks`: `show_completed` (`bool`), `show_assigned` (`bool`), `due_lookahead_days` (`None` or `int` in `1..365`), `tasklist_filter` (`list[str]`, stripped non-empty strings, max 50 entries, deduplicated), `max_results` (`1..100`), `track_vanished` (`bool`), `max_refetch_per_poll` (`1..50`), `extra_params` (JSON object).
   - `linear`: `assignee_id` (`str`, stripped, max 128 chars), `project_id` (`str`, stripped, max 128 chars), `exclude_completed` (`bool`), `max_results` (`1..100`), `track_vanished` (`bool`), `max_refetch_per_poll` (`1..50`), `extra_params` (JSON object).
   - `notion`: `database_ids` (`list[str]`, `1..10` entries when present, each normalized via `normalize_notion_database_id()` and deduplicated), `filter` (`None` or JSON object), `sort_timestamp` (`"last_edited_time"` or `"created_time"`), `title_property` / `status_property` / `due_property` (`str`, stripped, max 128 chars), `max_results` (`1..100`), `track_vanished` (`bool`), `max_refetch_per_poll` (`1..50`), `extra_params` (JSON object).
2. **`waltz/sources/validation/apply.py`**: After validating `sources` and `source_configs` in `apply_route_update()`, verify that when `"notion"` is present in `sources`, `source_configs.get("notion", {}).get("database_ids")` is a non-empty list; otherwise raise `ValueError` fail-fast so routes cannot enable `notion` without a target database.

### 5.2 Source Registry (`waltz/sources/registry.py`)

Register `_build_googletasks`, `_build_linear`, and `_build_notion` in `SourceRegistry.__init__()` alongside `googlecalendar`, `gmail`, `connector`, `mcp`, `plugin`, `phone_reminders`, and `phone_calendar`.

### 5.3 Dashboard API (`dashboard/plugin_api.py`)

Update `DEFAULT_AVAILABLE_SOURCES`:

```python
DEFAULT_AVAILABLE_SOURCES: tuple[str, ...] = (
    "googlecalendar",
    "gmail",
    "googletasks",
    "linear",
    "notion",
)
```

`WaltzDashboardService.overview()` filters `DEFAULT_AVAILABLE_SOURCES` against `self._registry.available_types()`, so exposing the five hosted built-in connectors in `DEFAULT_AVAILABLE_SOURCES` surfaces them cleanly in `GET /api/plugins/hermes-waltz/overview` without exposing internal `connector`, `mcp`, or `plugin` generic types.

### 5.4 Webapp Sidebar UI (`desktop/src/` -> `desktop/plugin.js`)

The desktop UI is authored as ES modules under `desktop/src/` and bundled into `desktop/plugin.js` via `node scripts/build_desktop_plugin.mjs` (enforced by CI drift check `node scripts/build_desktop_plugin.mjs --check`).

Wire the three new connectors across the existing split modules:

- **`desktop/src/drafts.mjs`**: Extend `initialDraft(route)` with draft fields and defaults for `googletasks`, `linear`, and `notion`.
- **`desktop/src/components/route-card/settingsValidation.mjs`**: Add `validateGoogleTasksSourceConfig(draft)`, `validateLinearSourceConfig(draft)`, and `validateNotionSourceConfig(draft)` (including required non-empty `database_ids` check when `notion` is enabled) and invoke them inside `buildRouteSettingsPayload(...)`.
- **`desktop/src/components/route-card/SourceConfigSection.mjs`** (and `desktop/src/components/RouteCard.mjs`): Render dedicated `googletasks config`, `linear config`, and `notion config` subpanels when each source chip is checked:
  - `googletasks config`: `show_completed` checkbox, `show_assigned` checkbox, `due_lookahead_days` optional number input (noting undated tasks are omitted when set), `tasklist_filter` comma/newline input, `max_results`, `track_vanished` (default checked), `max_refetch_per_poll`, `extra_params` JSON.
  - `linear config`: `assignee_id` text input (default `"me"`), `project_id` text input, `exclude_completed` checkbox (default checked), `max_results`, `track_vanished` (default checked), `max_refetch_per_poll`, `extra_params` JSON.
  - `notion config`: `database_ids` multiline textarea (one UUID or Notion URL per line, required), `sort_timestamp` select (`last_edited_time` / `created_time`), `title_property`, `status_property`, `due_property`, `filter` JSON textarea, `max_results`, `track_vanished` (default unchecked), `max_refetch_per_poll`, `extra_params` JSON.
- Rebuild `desktop/plugin.js` with `node scripts/build_desktop_plugin.mjs` and verify no hardcoded hex colors enter the bundle.

### 5.5 Operator Skill, Tool Schemas, and Documentation

- Update `waltz/hermes_adapter/tool_schemas.py` examples/descriptions where built-in source names are listed.
- Update `skills/hermes-waltz/SKILL.md` with the new built-in source names, defaults, and query caveats (`dueMax` omitting undated Google Tasks, Linear `"me"` resolution, Notion `database_ids` and filter schema alignment).
- Update `README.md` Built-in Sources documentation and `docs/design/006-security-model.md` (T3 allowlist count: 4 -> 11) when implementation lands.

---

## 6. Testing and Verification Strategy

1. **Adapter Unit Tests (`tests/waltz/sources/`)**:
   - Dedicated test modules `test_googletasks.py`, `test_linear.py`, and `test_notion.py` using fake `ConnectorPort` instances covering baseline normalization, stable-hash invariance, pagination and truncation flags (`last_poll_truncated = True`), client-side filters (`tasklist_filter`, `exclude_completed`), `"me"` caching and error handling, Notion URL UUID extraction and partial-DB failure guards, `refetch_items()` transitions (`deleted_ids`, `archived`, `completed`, transient errors), and `READONLY_CONNECTOR_ALLOWLIST` coverage.
   - Update `tests/waltz/sources/test_connector_port.py`, `tests/waltz/sources/test_connector_helpers.py`, and `tests/waltz/sources/test_registry.py`.
2. **Validation and Dashboard API Tests (`tests/dashboard/test_plugin_api.py`)**:
   - Valid and invalid config cases for `googletasks`, `linear`, and `notion` (including Notion URL normalization and empty `database_ids` rejection when enabled).
   - FastAPI `TestClient` round-trip tests covering `GET /overview` (`available_sources`) and `PUT /routes/{route_id}`.
3. **Desktop UI Unit Tests (`desktop/tests/`)**:
   - Extend `desktop/tests/drafts.test.mjs` and `desktop/tests/routeCardSettingsValidation.test.mjs` for all three new connectors.
   - Run `node scripts/build_desktop_plugin.mjs --check`, `node --test desktop/tests/*.test.mjs`, and `node --input-type=module --check < desktop/plugin.js`.
4. **Static Analysis and Boundary Gates**:
   - `ruff check .`, `ruff format --check .`, `mypy` (strict mode), and `pytest -rs` (including `tests/waltz/kernel/test_import_graph.py`).
