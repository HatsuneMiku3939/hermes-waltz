# Built-In Connectors Expansion (`googletasks`, `linear`, `notion`)

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This repository checks in `.agents/PLANS.md`; this ExecPlan must be maintained in accordance with `.agents/PLANS.md`.

## Purpose / Big Picture

Hermes Waltz currently ships two first-class built-in Inbox connectors (`googlecalendar` and `gmail`), while all other Hermes hosted connectors require manual Custom Connector JSON mapping without vanished-item refetch support. After completing this plan, operators will be able to enable and configure three additional first-class built-in connectors — **Google Tasks (`googletasks`)**, **Linear (`linear`)**, and **Notion (`notion`)** — directly from the Hermes Webapp `Waltz` sidebar or `waltz_bind` / `waltz_configure`, with typed validation, read-only allowlist enforcement, deadline metadata (`due_at`) for `remind_before`, and `v0.15.0`-compatible bounded `refetch_items()` vanished-item detection.

A human operator can verify the end-to-end outcome by running the offline test suite (`pytest`), verifying `desktop/plugin.js` syntax (`node --check desktop/plugin.js`), and inspecting all five built-in connectors (`googlecalendar`, `gmail`, `googletasks`, `linear`, `notion`) in the Webapp `Waltz` sidebar and `GET /api/plugins/hermes-waltz/overview`.

## Progress

- [x] (2026-12-17 09:00Z) Milestone 1: Author `docs/prd/004-built-in-connectors.md`, `docs/design/003-built-in-connectors-expansion.md`, and this ExecPlan; update `docs/prd/README.md`, `docs/prd/003-sources-triage-automation.md`, and `docs/design/README.md`.
- [ ] Milestone 2: Implement `GoogleTasksSource` (`waltz/sources/googletasks.py`), allowlist entries, registry factory, `validation.py` rules, and unit tests.
- [ ] Milestone 3: Implement `LinearSource` (`waltz/sources/linear.py`) with cached `"me"` resolution, allowlist entries, registry factory, `validation.py` rules, and unit tests.
- [ ] Milestone 4: Implement `NotionSource` (`waltz/sources/notion.py`) with `database_ids` array support, URL UUID normalization, partial-failure guard, allowlist entries, registry factory, `validation.py` rules, and unit tests.
- [ ] Milestone 5: Wire `DEFAULT_AVAILABLE_SOURCES` in `dashboard/plugin_api.py`, add Webapp settings cards in `desktop/plugin.js`, add Dashboard API round-trip tests, and update `skills/hermes-waltz/SKILL.md`, `README.md`, `plugin.yaml`, `pyproject.toml`, and `CHANGELOG.md`.

## Surprises & Discoveries

- Observation: `connectors__googletasks__LIST_ALL_TASKS` defaults `showCompleted` to `true`, and passing `dueMax` omits undated tasks in the Google Tasks API.
  Evidence: Inspected Hermes hosted connector schema for `connectors__googletasks__LIST_ALL_TASKS` on 2026-12-17; `GET_TASK` also requires both `tasklist_id` and `task_id`, which drives the composite `"{tasklist_id}/{task_id}"` `item_id` format.
- Observation: `connectors__linear__LIST_LINEAR_ISSUES` has no server-side state filter and notes that literal `"me"` may require `LINEAR_GET_CURRENT_USER` UUID resolution; `GET_LINEAR_ISSUE` returns a null issue object for certain missing-issue errors.
  Evidence: Inspected Hermes hosted connector schemas for `connectors__linear__LIST_LINEAR_ISSUES`, `connectors__linear__GET_LINEAR_ISSUE`, and `connectors__linear__GET_CURRENT_USER` on 2026-12-17.
- Observation: `connectors__notion__QUERY_DATABASE_WITH_FILTER` and `connectors__notion__FETCH_ROW` operate on workspace-globally unique page UUIDs, allowing multi-database polling (`database_ids: list[str]`) without `item_id` collisions or per-DB refetch routing.
  Evidence: Inspected Hermes hosted connector schemas for `connectors__notion__QUERY_DATABASE_WITH_FILTER` and `connectors__notion__FETCH_ROW` on 2026-12-17.

## Decision Log

- Decision: Create a dedicated `docs/prd/004-built-in-connectors.md` covering all five built-in connectors (`googlecalendar`, `gmail`, `googletasks`, `linear`, `notion`) rather than overloading `003-sources-triage-automation.md`.
  Rationale: Keeps built-in connector options, defaults, and vanished-item semantics in one canonical reference while letting PRD `003` focus on triage, `remind_before`, and `Auto-Actions`.
  Date/Author: 2026-12-17 / HatsuneMiku3939 & Miku
- Decision: Exclude Slack from first-class built-in connectors for now.
  Rationale: Slack spans bot vs. user token capabilities, main timeline vs. threaded replies, and unread vs. history vs. search modes, creating high maintenance complexity. Operators needing Slack can use Custom Connectors.
  Date/Author: 2026-12-17 / HatsuneMiku3939 & Miku
- Decision: Set `googletasks` defaults to `due_lookahead_days: null`, `show_completed: false`, `track_vanished: true`; set `linear` defaults to `assignee_id: "me"`, `exclude_completed: true`, `track_vanished: true` (deferring team/priority/label filters per YAGNI); set `notion` to accept `database_ids: list[str]` with `track_vanished: false`.
  Rationale: Matches operator workflows while avoiding false alerts, API storms, and premature filter UI bloat.
  Date/Author: 2026-12-17 / HatsuneMiku3939 & Miku
- Decision: Break implementation into one reviewable PR per connector (Milestones 2, 3, 4) followed by a unified UI/API/docs release PR (Milestone 5).
  Rationale: Keeps each PR small, independently testable, and easy to review.
  Date/Author: 2026-12-17 / Miku

## Outcomes & Retrospective

*(To be updated at each milestone completion and at final release.)*

## Context and Orientation

Hermes Waltz is a four-layer plugin located in the repository root:

- `waltz/kernel/` contains pure Python + SQLite state management (`models.py`, `ports.py`, `store.py`, `kernel.py`). CI enforces an AST boundary test forbidding imports from `hermes_cli`, `gateway`, `fastapi`, or `waltz/sources/` inside `waltz/kernel/`.
- `waltz/sources/` contains read-only Inbox adapters (`googlecalendar.py`, `gmail.py`, `generic_connector.py`, `weather.py`), the read-only allowlist and error helpers (`connector_port.py`), the factory registry (`registry.py`), and shared settings validation (`validation.py`).
- `waltz/hermes_adapter/` bridges Hermes Agent's plugin context, tools (`waltz_bind`, `waltz_configure`, `waltz_status`, `waltz_followup`, `waltz_wake_now`, `waltz_record_triage`, `waltz_get_wake_payload`), and two-mode triage.
- `dashboard/plugin_api.py` exposes FastAPI endpoints under `/api/plugins/hermes-waltz/*` and defines `DEFAULT_AVAILABLE_SOURCES`.
- `desktop/plugin.js` is a zero-build single-file ESM sidebar plugin for Hermes Gateway Webapp / Desktop that renders per-route collapsible sections and source configuration cards.
- `tests/` contains offline `unittest`/`pytest` suites (`tests/test_sources.py`, `tests/test_dashboard_api.py`, `tests/test_kernel_store.py`, etc.).

In `v0.15.0`, first-class adapters implement `poll() -> tuple[list[InboxItem], str | None]` plus optional vanished-item refetch support via `track_vanished: bool`, `max_refetch_per_poll: int`, `last_poll_truncated: bool`, and `refetch_items(item_ids: list[str]) -> RefetchResult`. Every connector tool call goes through `ConnectorPort.call_readonly(tool_name, arguments, call_id)` and is gated by `enforce_readonly_allowlist(tool_name)` against `READONLY_CONNECTOR_ALLOWLIST` in `waltz/sources/connector_port.py`.

## Plan of Work

Work proceeds across five PR-sized milestones. Each milestone leaves the repository in a clean, passing state.

### Milestone 1 — Documentation & Plan (PRD, Design, ExecPlan)

Create `docs/prd/004-built-in-connectors.md`, `docs/design/003-built-in-connectors-expansion.md`, and `docs/exec-plans/active/built-in-connectors-expansion.md`. Update `docs/prd/README.md`, `docs/prd/003-sources-triage-automation.md`, and `docs/design/README.md` to link the new documents. No runtime Python or JS files change in this milestone.

### Milestone 2 — Google Tasks Built-In Adapter (`googletasks`)

Add `connectors__googletasks__LIST_ALL_TASKS` and `connectors__googletasks__GET_TASK` to `READONLY_CONNECTOR_ALLOWLIST` in `waltz/sources/connector_port.py`. Create `waltz/sources/googletasks.py` implementing `GoogleTasksSource` with `poll()` and `refetch_items()` using composite `"{tasklist_id}/{task_id}"` IDs, `show_completed=False`, `show_assigned=False`, optional `due_lookahead_days`, client-side `tasklist_filter`, `max_results=50`, `track_vanished=True`, and `max_refetch_per_poll=10`. Register `_build_googletasks` in `waltz/sources/registry.py` and add `googletasks` validation in `waltz/sources/validation.py`. Add comprehensive offline unit tests in `tests/test_sources.py` covering normal polling, `dueMax` calculation, `tasklist_filter`, truncation detection, composite ID refetch (completed, deleted via `404` or `deleted: true`, malformed ID, transient error), and validation boundaries.

### Milestone 3 — Linear Built-In Adapter (`linear`)

Add `connectors__linear__LIST_LINEAR_ISSUES`, `connectors__linear__GET_LINEAR_ISSUE`, and `connectors__linear__GET_CURRENT_USER` to `READONLY_CONNECTOR_ALLOWLIST` in `waltz/sources/connector_port.py`. Create `waltz/sources/linear.py` implementing `LinearSource` with bounded `after`/`hasNextPage` pagination, cached `"me"` user ID resolution via `GET_CURRENT_USER`, `project_id` filtering, client-side `exclude_completed=True` filtering (bypassed during `refetch_items()`), `max_results=50`, `track_vanished=True`, and `max_refetch_per_poll=10`. Register `_build_linear` in `waltz/sources/registry.py` and add `linear` validation in `waltz/sources/validation.py`. Add offline unit tests in `tests/test_sources.py` covering `"me"` resolution caching and failure handling, pagination and duplicate-cursor guards, `exclude_completed`, `refetch_items()` for completed/canceled/archived/null-issue/404/transient-error outcomes, and validation rules.

### Milestone 4 — Notion Built-In Adapter (`notion`)

Add `connectors__notion__QUERY_DATABASE_WITH_FILTER` and `connectors__notion__FETCH_ROW` to `READONLY_CONNECTOR_ALLOWLIST` in `waltz/sources/connector_port.py`. Create `waltz/sources/notion.py` implementing `normalize_notion_database_id()` and `NotionSource` with `database_ids: list[str]` iteration (up to 10 databases), URL UUID extraction, default `last_edited_time` descending sort, optional `filter`, auto-detected `title_property`, optional `status_property` and `due_property`, `max_results=25`, `track_vanished=False`, `max_refetch_per_poll=10`, and partial-failure `last_poll_truncated = True` guarding. Implement `refetch_items()` via `FETCH_ROW` handling `404`/`410`/`NOT_FOUND` as `deleted_ids` and `archived`/`in_trash` as archived snapshots. Register `_build_notion` in `waltz/sources/registry.py` and add `notion` validation in `waltz/sources/validation.py` (including rejecting an enabled `notion` route with empty `database_ids`). Add offline unit tests in `tests/test_sources.py` covering URL extraction, multi-DB polling, heterogeneous column extraction, partial-DB error truncation guard, `refetch_items()`, and validation errors.

### Milestone 5 — Dashboard API, Webapp Sidebar UI, Operator Docs & Release Polish

Update `DEFAULT_AVAILABLE_SOURCES` in `dashboard/plugin_api.py` to `("googlecalendar", "gmail", "googletasks", "linear", "notion")` and verify `waltz/hermes_adapter/plugin.py` exposes the new built-in sources seamlessly through `waltz_bind` and `waltz_configure`. Update `desktop/plugin.js` to add built-in source toggles and dedicated configuration forms for `googletasks`, `linear`, and `notion` matching the existing `googlecalendar` and `gmail` cards (including client-side validation and dirty-state tracking). Add FastAPI `TestClient` round-trip and validation tests in `tests/test_dashboard_api.py`. Update `skills/hermes-waltz/SKILL.md`, `README.md`, `plugin.yaml` (version and metadata), `pyproject.toml`, and `CHANGELOG.md`, and move this ExecPlan to `docs/exec-plans/completed/` upon final release.

## Concrete Steps

All commands run from the task worktree root (e.g., `/home/filepang/workspaces/39claw/kb/worktrees/hermes-waltz/<task-branch>`):

    pytest -q
    ruff check waltz dashboard tests
    node --check desktop/plugin.js

Expected baseline (before Milestone 2): `pytest -q` passes all existing offline unit and FastAPI tests with exit code 0, `ruff check` reports no errors, and `node --check desktop/plugin.js` exits 0 with no output.

## Validation and Acceptance

- **Milestone 1 Acceptance**: All six documentation files exist or are updated, markdown links resolve to checked-in paths, and `pytest -q` remains green.
- **Milestone 2 Acceptance**: `SourceRegistry().build({"type": "googletasks"}, connector=fake)` polls `LIST_ALL_TASKS`, produces `kind="google_task"` items with `"{tasklist_id}/{task_id}"` IDs and `due_at` metadata, and refetches vanished tasks via `GET_TASK`. New tests in `tests/test_sources.py` fail before the implementation and pass after.
- **Milestone 3 Acceptance**: `SourceRegistry().build({"type": "linear"}, connector=fake)` resolves `"me"` once via `GET_CURRENT_USER`, polls `LIST_LINEAR_ISSUES` with `exclude_completed=True`, and refetches vanished issues via `GET_LINEAR_ISSUE` (detecting completed, archived, and missing issues). New tests in `tests/test_sources.py` pass.
- **Milestone 4 Acceptance**: `SourceRegistry().build({"type": "notion", "database_ids": [url_or_uuid]}, connector=fake)` normalizes Notion URLs to UUIDs, queries each database via `QUERY_DATABASE_WITH_FILTER`, sets `last_poll_truncated=True` on partial DB failure, and refetches via `FETCH_ROW`. Enabling `notion` without `database_ids` is rejected by validation. New tests in `tests/test_sources.py` pass.
- **Milestone 5 Acceptance**: `GET /api/plugins/hermes-waltz/overview` returns `["googlecalendar", "gmail", "googletasks", "linear", "notion"]` in `available_sources`; `PUT /api/plugins/hermes-waltz/routes/{route_id}` persists and validates `source_configs` for all five connectors; `node --check desktop/plugin.js`, `ruff check`, and `pytest -q` all exit 0.

## Idempotence and Recovery

All milestones are purely additive to `waltz/sources/`, `dashboard/plugin_api.py`, `desktop/plugin.js`, `tests/`, and `docs/`. No SQLite schema migration is required, so rolling back any milestone requires only reverting its branch/PR without touching existing `waltz.db` files. Routes that only enable `googlecalendar` and `gmail` remain 100% backward compatible.

## Artifacts and Notes

Reference PRDs and design documents checked in at Milestone 1:

- `docs/prd/004-built-in-connectors.md`
- `docs/design/003-built-in-connectors-expansion.md`

## Interfaces and Dependencies

No new third-party Python or JS dependencies are introduced. All adapters use Python 3.11+ stdlib (`datetime`, `re`, `typing`) plus existing internal modules:

In `waltz/sources/googletasks.py`:

    class GoogleTasksSource:
        name: str
        track_vanished: bool
        max_refetch_per_poll: int
        last_poll_truncated: bool
        def poll(self) -> tuple[list[InboxItem], str | None]: ...
        def refetch_items(self, item_ids: list[str]) -> RefetchResult: ...

In `waltz/sources/linear.py`:

    class LinearSource:
        name: str
        track_vanished: bool
        max_refetch_per_poll: int
        last_poll_truncated: bool
        def poll(self) -> tuple[list[InboxItem], str | None]: ...
        def refetch_items(self, item_ids: list[str]) -> RefetchResult: ...

In `waltz/sources/notion.py`:

    def normalize_notion_database_id(raw: str) -> str: ...

    class NotionSource:
        name: str
        track_vanished: bool
        max_refetch_per_poll: int
        last_poll_truncated: bool
        def poll(self) -> tuple[list[InboxItem], str | None]: ...
        def refetch_items(self, item_ids: list[str]) -> RefetchResult: ...

---

*Revision log: Initial ExecPlan authored on 2026-12-17 for Milestone 1 (`docs/built-in-connectors`); added `plugin.yaml` and `pyproject.toml` release manifest updates to Milestone 5 per operator feedback.*
