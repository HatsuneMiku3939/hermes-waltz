# 003 — Built-In Connectors Expansion (`googletasks`, `linear`, `notion`)

## Purpose

Specify the technical architecture, adapter contracts, validation rules, allowlist additions, and UI/API wiring required to add three new first-class built-in Inbox connectors (`googletasks`, `linear`, and `notion`) alongside the existing `googlecalendar` and `gmail` adapters while preserving the `v0.15.0` kernel contracts.

Product requirements and defaults live in [PRD 004 — Built-In Inbox Connectors](../prd/004-built-in-connectors.md). Vanished-item detection and `RefetchResult` semantics live in [Design 002 — Vanished Item Detection & Bounded Refetch](002-vanished-item-refetch.md).

---

## Architectural Boundaries

1. **Zero Kernel Coupling**: `waltz/kernel/` remains pure Python + SQLite with zero imports from `hermes_cli`, `gateway`, `fastapi`, or `waltz/sources/`. No kernel schema migration is required; the existing `inbox_events` table (`item_id`, `kind`, `snapshot_hash`, `metadata_json`, `in_latest_poll`, `remind_before_json`) already supports all three new connectors generically.
2. **Adapter Isolation**: Each built-in connector lives in its own module under `waltz/sources/`:
   - `waltz/sources/googletasks.py` (`GoogleTasksSource`)
   - `waltz/sources/linear.py` (`LinearSource`)
   - `waltz/sources/notion.py` (`NotionSource`)
3. **Read-Only Allowlist Enforcement**: Every connector tool invoked by these adapters MUST be added to `READONLY_CONNECTOR_ALLOWLIST` in `waltz/sources/connector_port.py` and checked via `enforce_readonly_allowlist()` before every `connector.call_readonly(...)` call.

---

## Read-Only Allowlist Additions (`waltz/sources/connector_port.py`)

Add seven read-only tool names to `READONLY_CONNECTOR_ALLOWLIST`:

- `connectors__googletasks__LIST_ALL_TASKS`
- `connectors__googletasks__GET_TASK`
- `connectors__linear__LIST_LINEAR_ISSUES`
- `connectors__linear__GET_LINEAR_ISSUE`
- `connectors__linear__GET_CURRENT_USER`
- `connectors__notion__QUERY_DATABASE_WITH_FILTER`
- `connectors__notion__FETCH_ROW`

All seven tool names also satisfy `is_readonly_connector_tool()` (`LIST`, `GET`, `QUERY`, `FETCH` verbs; zero write verbs).

---

## Adapter Specifications

### 1. `GoogleTasksSource` (`waltz/sources/googletasks.py`)

#### Constructor & Defaults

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

- Invokes `connectors__googletasks__LIST_ALL_TASKS` with:
  - `showCompleted`: `self._show_completed`
  - `showAssigned`: `self._show_assigned`
  - `showDeleted`: `False`
  - `showHidden`: `False`
  - `max_tasks_total`: `self._max_results`
  - If `self._due_lookahead_days is not None`: `dueMax = (now_utc + timedelta(days=self._due_lookahead_days)).strftime("%Y-%m-%dT%H:%M:%SZ")`
  - Merges `self._extra_params` last.
- Response extraction supports common Composio envelope shapes (`data.tasks`, `data.items`, or list directly under `data`).
- If the response reports truncation (`data.truncated` / `data.is_truncated` is truthy) or `len(inbox_items)` hits `effective_cap`, sets `self.last_poll_truncated = True`.
- Client-side `tasklist_filter`: when non-empty, keeps only tasks whose `tasklist_id` or `tasklist_title` matches any configured entry (case-insensitive, stripped).
- Composite `item_id`: `f"{tasklist_id}/{task_id}"`. (If a malformed raw task lacks either ID, skip it defensively.)
- Normalization (`kind="google_task"`):
  - `stable_fields = {"id": task_id, "tasklist_id": tasklist_id, "updated": updated, "status": status, "title": title, "due": due, "parent": parent}`
  - `metadata = {"title": title, "status": status, "due_at": due, "timestamp": updated, "tasklist_id": tasklist_id, "tasklist_title": tasklist_title, "parent": parent, "snippet": notes[:200]}`

#### Vanished Refetch (`refetch_items(item_ids)`)

- Parses each `item_id` via `tasklist_id, sep, task_id = item_id.partition("/")`. Malformed IDs without `"/"` are recorded in `failed_ids` without issuing an API call.
- Invokes `connectors__googletasks__GET_TASK` with `{"tasklist_id": tasklist_id, "task_id": task_id}`.
- `404` / `410` / `NOT_FOUND` (via `is_not_found_connector_error`) -> append `item_id` to `deleted_ids`.
- Deleted flag (`raw.get("deleted") is True`) -> append `item_id` to `deleted_ids`.
- Otherwise normalize into `InboxItem` using the same `_normalize_raw_task()` helper (preserving `tasklist_id` from the composite key when `GET_TASK` omits it) so completed tasks emit `status: "completed"` with a new `snapshot_hash`.

---

### 2. `LinearSource` (`waltz/sources/linear.py`)

#### Constructor & Defaults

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
  - First check an instance-level cache (`self._resolved_me_id: str | None`).
  - If uncached, invoke `connectors__linear__GET_CURRENT_USER` (checked against `READONLY_CONNECTOR_ALLOWLIST`) to extract `user.id` (falling back to top-level `id` or `viewer.id` depending on envelope).
  - Cache the resolved UUID on the adapter instance for subsequent polls.
  - If `GET_CURRENT_USER` fails, return `([], error_msg)` rather than silently polling unfiltered issues.
- When `self._assignee_id == ""`, omit `assignee_id` from arguments (polls all accessible issues).
- Otherwise pass the explicit UUID string.

#### Poll Behavior (`poll()`)

- Paginates `connectors__linear__LIST_LINEAR_ISSUES` up to `self._max_pages` using `first = min(self._max_results, effective_cap)` and `after = page_info.endCursor` while `page_info.hasNextPage` is truthy (with duplicate-cursor loop guard identical to `GmailSource` / `GoogleCalendarSource`).
- Always sets `include_transitions: False` unless explicitly overridden in `extra_params`.
- Client-side `exclude_completed`: when `True`, skip issues whose `state.type` (case-insensitive) is in `{"completed", "canceled"}`.
- Sets `self.last_poll_truncated = True` if `effective_cap` or `max_pages` is reached while `hasNextPage` is still `True`, or if a subsequent page fails after page 0 succeeded.
- Normalization (`kind="linear_issue"`):
  - `item_id = str(raw.get("id") or "").strip()`
  - Extract nested objects defensively (`state` may be dict `{name, type}` or string; `assignee` may be dict `{id, name, email}` or string; `project` may be dict `{id, name}` or string).
  - `stable_fields = {"id": issue_id, "updatedAt": updated_at, "state_name": state_name, "priority": priority, "assignee_id": assignee_uid, "dueDate": due_date, "title": title}`
  - `metadata = {"identifier": identifier, "title": title, "state": state_name, "state_type": state_type, "priority": priority, "assignee": assignee_label, "project": project_name, "due_at": due_date, "timestamp": updated_at, "url": url, "snippet": description[:200]}`

#### Vanished Refetch (`refetch_items(item_ids)`)

- Invokes `connectors__linear__GET_LINEAR_ISSUE` with `{"issue_id": item_id}` for each vanished ID.
- `404` / `410` / `NOT_FOUND`, or a response where `data.issue is None` (as documented in `GET_LINEAR_ISSUE` for missing issues), or `archivedAt` is truthy -> append `item_id` to `deleted_ids` (or normalize with `status: "archived"` if `archivedAt` is present alongside issue fields; specifically, if `archivedAt` is set, include `"archived": True` in `stable_fields` and `metadata["status"] = "archived"`, whereas missing/null issue maps to `deleted_ids`).
- Otherwise normalize into `InboxItem` via `_normalize_raw_issue()` (bypassing `exclude_completed` during refetch so newly `completed`/`canceled` issues produce a changed `snapshot_hash` for triage!).

---

### 3. `NotionSource` (`waltz/sources/notion.py`)

#### UUID Extraction Helper

`normalize_notion_database_id(raw: str) -> str`:
- Accepts a 32-char hex string (with or without hyphens) or a Notion URL (e.g., `https://www.notion.so/workspace/Tasks-260beeb057b480dfacc9c3620f730dee?v=...`).
- Strips query parameters/fragments, searches for a 32-hex UUID (hyphenated or compact), and returns canonical hyphenated lowercase UUID (`xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx`). Raises `ValueError` if no valid 32-hex UUID is found.

#### Constructor & Defaults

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
- Iterates over each normalized `database_id` in `self._database_ids`:
  - Calls `connectors__notion__QUERY_DATABASE_WITH_FILTER` with:
    - `database_id`: `db_id`
    - `page_size`: `min(self._max_results, remaining_cap)`
    - `sorts`: `[{"timestamp": self._sort_timestamp, "direction": "descending"}]`
    - If `self._filter_spec`: `filter`: `self._filter_spec`
    - Merges `self._extra_params` last.
  - Paginates via `next_cursor` while `has_more` is truthy up to `max_pages_per_db` and per-DB `max_results`.
  - **Partial-Failure Guard**: If any database query fails (permission error, invalid filter on one DB's schema, transient 5xx), record the error message, set `self.last_poll_truncated = True` (preventing false vanished alerts for items from the failed DB), and continue collecting remaining databases. Return `(inbox_items, first_or_joined_error)`.
- Property extraction (resilient across heterogeneous DB schemas):
  - **Title**: If `title_property` is set and present in `page["properties"]`, extract its plain text; otherwise scan `page["properties"]` for the first entry with `prop["type"] == "title"` and join `plain_text` segments.
  - **Status**: If `status_property` is set and present, extract from `status.name`, `select.name`, `rich_text`, or `checkbox` (as `"true"`/`"false"`). Missing column -> `""`.
  - **Due**: If `due_property` is set and present with `type == "date"` and non-null `date.start`, extract `date.start`. Missing column -> `""`.
  - **Snippet**: Join up to `200` chars from non-title `rich_text` / `select` / `multi_select` properties (deterministic sorted key order) so triage gets compact context without fetching page blocks.
- Normalization (`kind="notion_db_item"`):
  - `item_id = page_id` (UUID)
  - `stable_fields = {"id": page_id, "last_edited_time": last_edited_time, "archived": archived, "title": title, "status": status, "due": due_at}`
  - `metadata = {"database_id": db_id, "title": title, "status": status, "due_at": due_at, "timestamp": last_edited_time, "created_time": created_time, "url": url, "snippet": snippet}`

#### Vanished Refetch (`refetch_items(item_ids)`)

- Invokes `connectors__notion__FETCH_ROW` with `{"page_id": item_id}` for each vanished page UUID.
- `404` / `410` / `NOT_FOUND` -> append `item_id` to `deleted_ids`.
- If `raw.get("in_trash") is True` or `raw.get("archived") is True`: normalize with `archived = True` and `metadata["status"] = "archived"` (updating `snapshot_hash` so triage sees archival/trash cleanly).
- Otherwise normalize via `_normalize_raw_row()` so status/filter transitions emit an updated `snapshot_hash`.

---

## Validation, Registry, API, and UI Integration

### 1. `waltz/sources/validation.py`

Extend `validate_source_configs(...)` with three dedicated validators matching `googlecalendar` and `gmail`:

- **`googletasks`**:
  - `show_completed`: `bool`
  - `show_assigned`: `bool`
  - `due_lookahead_days`: `None` or `int` in `1..365`
  - `tasklist_filter`: `list[str]` (stripped, non-empty strings, max 50 entries, deduplicated)
  - `max_results`: `int` in `1..100`
  - `track_vanished`: `bool`
  - `max_refetch_per_poll`: `int` in `1..50`
  - `extra_params`: JSON object
- **`linear`**:
  - `assignee_id`: `str` (stripped, max 128 chars; `""`, `"me"`, or UUID)
  - `project_id`: `str` (stripped, max 128 chars)
  - `exclude_completed`: `bool`
  - `max_results`: `int` in `1..100`
  - `track_vanished`: `bool`
  - `max_refetch_per_poll`: `int` in `1..50`
  - `extra_params`: JSON object
- **`notion`**:
  - `database_ids`: `list[str]` (1..10 entries when provided; each validated and normalized via `normalize_notion_database_id()`, deduplicated; additionally validate that when `"notion"` is in `route.sources`, `source_configs["notion"]["database_ids"]` is non-empty, or fail fast with a clear `ValueError`)
  - `filter`: `None` or JSON object (`dict`)
  - `sort_timestamp`: `"last_edited_time"` or `"created_time"`
  - `title_property`, `status_property`, `due_property`: `str` (stripped, max 128 chars)
  - `max_results`: `int` in `1..100`
  - `track_vanished`: `bool`
  - `max_refetch_per_poll`: `int` in `1..50`
  - `extra_params`: JSON object

### 2. `waltz/sources/registry.py`

Register `_build_googletasks`, `_build_linear`, and `_build_notion` in `SourceRegistry.__init__()` alongside `googlecalendar`, `gmail`, `weather`, and `connector`.

### 3. `dashboard/plugin_api.py`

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

Verify that `waltz/hermes_adapter/plugin.py` passes the full built-in source set (excluding internal `connector` and `weather` unless explicitly enabled) cleanly to both `waltz_bind` / `waltz_configure` and the Dashboard API.

### 4. Webapp Sidebar UI (`desktop/plugin.js`)

Follow the exact collapsible/toggle pattern used by `googlecalendar` and `gmail` in `desktop/plugin.js`:

- Add `googletasks`, `linear`, and `notion` to the built-in source toggle chips.
- Add dedicated configuration panels rendered when each source is enabled:
  - `googletasks config`: `show_completed` checkbox, `show_assigned` checkbox, `due_lookahead_days` optional number input (with helper hint noting tasks without due dates are excluded when set), `tasklist_filter` comma/newline-separated input, `max_results`, `track_vanished` (default checked), `max_refetch_per_poll`, `extra_params` JSON.
  - `linear config`: `assignee_id` text input (default `"me"`), `project_id` text input, `exclude_completed` checkbox (default checked), `max_results`, `track_vanished` (default checked), `max_refetch_per_poll`, `extra_params` JSON.
  - `notion config`: `database_ids` multiline input (one UUID or Notion URL per line, required), `sort_timestamp` select (`last_edited_time` / `created_time`), `title_property`, `status_property`, `due_property`, `filter` JSON textarea, `max_results`, `track_vanished` (default unchecked), `max_refetch_per_poll`, `extra_params` JSON.

### 5. Operator Skill & Documentation

- Update `skills/hermes-waltz/SKILL.md` with the new built-in source names, defaults, and query caveats (`dueMax` omitting undated Google Tasks, Linear `"me"` resolution, Notion `database_ids` + `filter` schema alignment).
- Update `README.md` Built-in Connectors table to list all 5 first-class connectors (`googlecalendar`, `gmail`, `googletasks`, `linear`, `notion`).

---

## Testing Strategy

1. **Unit Tests (`tests/test_sources.py`)**:
   - Offline fake `ConnectorPort` tests for each adapter covering: baseline poll normalization, stable-hash invariance on unchanged polls, pagination & truncation guards (`last_poll_truncated = True`), client-side filtering (`tasklist_filter`, `exclude_completed`), `"me"` caching & error handling in `LinearSource`, URL UUID extraction & partial DB failure guard in `NotionSource`, `refetch_items()` for updated/completed/archived/404-deleted/transient-error items, and `READONLY_CONNECTOR_ALLOWLIST` assertions.
2. **Validation & Registry Tests (`tests/test_sources.py`, `tests/test_dashboard_api.py`)**:
   - Valid and invalid config inputs for `googletasks`, `linear`, and `notion` (bounds, booleans, Notion URL normalization, empty `database_ids` rejection when enabled).
   - FastAPI `TestClient` round-trip tests through `GET /overview` (`available_sources`) and `PUT /routes/{route_id}`.
3. **Architecture Boundary & Lint Checks**:
   - Existing AST boundary test confirming `waltz/kernel/` has zero forbidden imports.
   - `ruff check`, `pytest`, and JS syntax check (`node --check desktop/plugin.js`).
