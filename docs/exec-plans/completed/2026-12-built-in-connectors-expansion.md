# Expand Built-In Inbox Connectors (`googletasks`, `linear`, `notion`)

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

Maintain this document in accordance with `.agents/PLANS.md` from the repository root.

## Purpose / Big Picture

Hermes Waltz currently ships two first-class built-in hosted Inbox connectors (`googlecalendar` and `gmail`) alongside two built-in phone plugin sources (`phone_reminders` and `phone_calendar`) and generic custom sources (`custom_sources`). After this plan is complete, operators will be able to enable three additional first-class built-in hosted connectors (`googletasks`, `linear`, and `notion`) on any route through `waltz_bind`, `waltz_configure`, or the Hermes Webapp `Waltz` sidebar without restarting Hermes.

Each new connector will poll strictly read-only hosted connector tools, absorb existing items silently on baseline seed (`seed=True`), stay `SILENT` when nothing changed, populate `metadata["due_at"]` so triage can schedule `remind_before` lead-time reminders, and support bounded vanished-item refetch (`refetch_items`) when items complete, cancel, archive, or vanish. A contributor or user can verify the work by running offline Python and desktop unit tests, static type and lint checks, and a Dashboard API round-trip saving and reading all five built-in hosted connectors.

## Progress

- [x] (2026-12-20 11:06Z) M1: Authored PRD (`docs/prd/004-built-in-connectors.md`), technical design (`docs/design/007-built-in-connectors-expansion.md`), this ExecPlan, and documentation index cross-links.
- [x] (2026-12-20 11:20Z) M2: Implemented `GoogleTasksSource`, read-only allowlist additions, shared `refetch_connector_items` tombstone hooks, validation, registry wiring, and offline unit tests.
- [x] (2026-12-20 11:25Z) M3: Implemented `LinearSource` (cached `"me"` resolution, cursor pagination, `refetch_items`), allowlist additions, validation, registry wiring, and offline unit tests.
- [x] (2026-12-20 11:32Z) M4: Implemented `NotionSource` (multi-database polling, UUID URL extraction, partial-failure truncation guard, `refetch_items`), allowlist additions, validation, `apply.py` non-empty `database_ids` guard, registry wiring, and offline unit tests.
- [x] (2026-12-20 11:40Z) M5: Exposed `googletasks`, `linear`, and `notion` in `dashboard/plugin_api.py`, added desktop UI configuration panels under `desktop/src/`, rebuilt `desktop/plugin.js`, added desktop and API round-trip tests, and updated `waltz/hermes_adapter/tool_schemas.py`, `skills/hermes-waltz/SKILL.md`, `README.md`, `docs/prd/004-built-in-connectors.md`, and `docs/design/006-security-model.md`.

## Surprises & Discoveries

None recorded yet. Update this section with concise observations and evidence as implementation milestones proceed.

## Decision Log

- Decision: Extend `refetch_connector_items()` in `waltz/sources/connector_helpers.py` with optional tombstone/deleted callbacks rather than duplicating the refetch loop across three new adapters.
  Rationale: `master` already consolidated pagination and refetch loops into `connector_helpers.py`. A small optional hook (`is_deleted_item` and/or `is_deleted_response`) keeps `GoogleTasksSource` (`deleted: true`), `LinearSource` (`data.issue is None`), and `NotionSource` DRY while leaving `GoogleCalendarSource` and `GmailSource` call sites unchanged.
  Date/Author: 2026-12-20 / PR #89.

- Decision: Enforce non-empty `database_ids` for enabled `notion` routes in `waltz/sources/validation/apply.py` (cross-field validation) as well as in `desktop/src/components/route-card/settingsValidation.mjs`.
  Rationale: `validate_source_configs()` inspects `source_configs` in isolation and does not know which sources are active on `route.sources`. Checking the pair in `apply_route_update()` fails fast for both `waltz_configure` and `PUT /routes/{route_id}` while still allowing operators to disable `notion` without clearing old config.
  Date/Author: 2026-12-20 / PR #89.

- Decision: Deliver implementation in four reviewable PRs after M1 docs (M2 `googletasks`, M3 `linear`, M4 `notion`, M5 Dashboard API + Desktop UI + docs/skill).
  Rationale: Splitting each adapter into its own PR keeps diffs focused, lets each adapter's mock payloads and edge cases be reviewed independently, and keeps UI/bundle changes isolated in M5.
  Date/Author: 2026-12-20 / PR #89.

## Outcomes & Retrospective

All five milestones (M1 docs #89, M2 `googletasks` #165, M3 `linear` #166, M4 `notion` #167, and M5 Dashboard API / Desktop UI / Skill / reference docs) are complete and verified against offline Python tests, strict mypy, ruff, and desktop bundle/UI tests. Independent code reviews caught three real edge-case bugs before merge: Google Tasks explicit `truncated: False` override, Linear falsy empty `issues.nodes: []` handling, and Notion UUID regex hex-boundary validation. This ExecPlan is moved to `docs/exec-plans/completed/2026-12-built-in-connectors-expansion.md`.

## Context and Orientation

Hermes Waltz is a standalone plugin for Hermes Agent. Its code is split into four layers so deterministic scheduling and storage stay independent of Hermes runtime internals:

1. `waltz/kernel/` holds the pure Python and SQLite state machine (`engine.py`, `models.py`, `ports.py`, `ingestion.py`, `triage.py`, `wake_stages.py`, `outbox_drain.py`, `store/`). It must never import `hermes_cli`, `gateway`, `fastapi`, or `waltz/sources/`. No kernel changes or SQLite schema migrations are required for this plan because `inbox_events` already stores generic `item_id`, `kind`, `snapshot_hash`, `metadata_json`, `in_latest_poll`, and `remind_before_json`.
2. `waltz/sources/` holds read-only Inbox source adapters, shared connector helpers, registry, and validation:
   - `waltz/sources/connector_port.py` defines `ConnectorPort`, `READONLY_CONNECTOR_ALLOWLIST`, `enforce_readonly_allowlist()`, `extract_connector_error()`, and `is_not_found_connector_error()`.
   - `waltz/sources/connector_helpers.py` defines `unwrap_single_item_envelope()`, `poll_paginated_connector()`, and `refetch_connector_items()`.
   - `waltz/sources/googlecalendar.py` and `waltz/sources/gmail.py` are the reference built-in hosted connectors.
   - `waltz/sources/registry.py` maps source names to factory functions in `SourceRegistry`.
   - `waltz/sources/validation/source_configs.py` validates per-source config dictionaries via `_SOURCE_CONFIG_VALIDATORS`.
   - `waltz/sources/validation/apply.py` applies partial updates to a `RouteConfig` via `apply_route_update()`.
3. `waltz/hermes_adapter/` binds the kernel to Hermes (`plugin.py`, `config.py`, `tools.py`, `tool_schemas.py`, `connector_port.py`). `config.py` turns `route.sources` and `route.settings["source_configs"]` into specs passed to `SourceRegistry.build_many()`.
4. `dashboard/` and `desktop/` provide the operator UI:
   - `dashboard/plugin_api.py` serves `/api/plugins/hermes-waltz/*` and publishes `DEFAULT_AVAILABLE_SOURCES` in `WaltzDashboardService.overview()`.
   - `desktop/src/` contains ES modules (`drafts.mjs`, `components/RouteCard.mjs`, `components/route-card/SourceConfigSection.mjs`, `components/route-card/settingsValidation.mjs`) compiled into `desktop/plugin.js` by `node scripts/build_desktop_plugin.mjs`. CI fails if `desktop/plugin.js` drifts from `desktop/src/` or contains hardcoded hex color literals (`#...`).

Key terms used in this plan:

- `ConnectorPort`: The read-only protocol in `waltz/sources/connector_port.py` with a single method `call_readonly(tool_name, arguments, call_id) -> dict[str, Any]`.
- `snapshot_hash`: Deterministic hash computed by `compute_snapshot_hash(stable_fields)` in `waltz/kernel/models.py`. Unchanged hashes keep a wake `SILENT`.
- `last_poll_truncated`: Boolean flag set on a source adapter when pagination hits a cap or a partial page/sub-query fails. When `True`, `WaltzKernel` skips vanished-item detection for that poll cycle.
- `refetch_items(item_ids) -> RefetchResult`: Optional method on a first-class source adapter called by `WaltzKernel` when previously seen items disappear from a healthy, non-truncated poll.

## Plan of Work

Work proceeds in five milestones. Each milestone maps to one PR merged to `master` before starting the next.

### Milestone 1: Product, Design, and Execution Plan Documentation (Current PR #89)

Author `docs/prd/004-built-in-connectors.md`, `docs/design/007-built-in-connectors-expansion.md`, and `docs/exec-plans/active/built-in-connectors-expansion.md`, and add index/cross-link entries in `docs/prd/README.md`, `docs/prd/003-sources-triage-automation.md`, and `docs/design/README.md`. No runtime code changes in M1.

### Milestone 2: Google Tasks Connector (`googletasks`)

In `waltz/sources/connector_port.py`, add `connectors__googletasks__LIST_ALL_TASKS` and `connectors__googletasks__GET_TASK` to `READONLY_CONNECTOR_ALLOWLIST`. In `waltz/sources/connector_helpers.py`, add an optional `is_deleted_item: Callable[[dict[str, Any]], bool] | None = None` parameter to `refetch_connector_items()` so responses containing a tombstone marker (such as `raw.get("deleted") is True`) route to `deleted_ids` without breaking existing callers.

Create `waltz/sources/googletasks.py` implementing `GoogleTasksSource`. Poll `connectors__googletasks__LIST_ALL_TASKS` with `showCompleted` (default `False`), `showAssigned` (default `False`), `showDeleted: False`, `showHidden: False`, `max_tasks_total: max_results` (default `50`), optional `dueMax` when `due_lookahead_days` is set, and `extra_params`. Apply case-insensitive client-side `tasklist_filter` matching either `tasklist_id` or `tasklist_title`, build composite `item_id = f"{tasklist_id}/{task_id}"`, normalize `kind="google_task"` with `notes[:200]` snippet and `due_at`, and set `last_poll_truncated = True` if the response flags truncation or reaches `effective_cap`. Implement `refetch_items()` by splitting valid `tasklist_id/task_id` keys (recording malformed keys in `failed_ids` without API calls) and calling `refetch_connector_items()` with `connectors__googletasks__GET_TASK` and `is_deleted_item=lambda raw: raw.get("deleted") is True`, preserving `tasklist_id` from the composite key when `GET_TASK` omits it.

Register `_build_googletasks` in `waltz/sources/registry.py`, add `_validate_googletasks_config` to `_SOURCE_CONFIG_VALIDATORS` in `waltz/sources/validation/source_configs.py`, and add offline tests in `tests/waltz/sources/test_googletasks.py`, `tests/waltz/sources/test_connector_helpers.py`, `tests/waltz/sources/test_connector_port.py`, and `tests/waltz/sources/test_registry.py`.

### Milestone 3: Linear Connector (`linear`)

In `waltz/sources/connector_port.py`, add `connectors__linear__LIST_LINEAR_ISSUES`, `connectors__linear__GET_LINEAR_ISSUE`, and `connectors__linear__GET_CURRENT_USER` to `READONLY_CONNECTOR_ALLOWLIST`. If needed for `data.issue is None` handling, add an optional `is_deleted_response: Callable[[Any], bool] | None = None` callback to `refetch_connector_items()` in `waltz/sources/connector_helpers.py`.

Create `waltz/sources/linear.py` implementing `LinearSource`. When `assignee_id.lower() == "me"`, resolve and cache the authenticated user UUID via `connectors__linear__GET_CURRENT_USER` (failing closed with `([], error_msg)` if resolution fails rather than polling unfiltered issues). Paginate `connectors__linear__LIST_LINEAR_ISSUES` up to `max_pages` (`5`) and `effective_cap` (`max(max_results, max_total_items)`) using `first` and `after` (`pageInfo.endCursor` / `hasNextPage`) with duplicate-cursor cycle detection, setting `include_transitions: False` unless overridden in `extra_params`. Apply client-side `exclude_completed` (skipping `state.type` in `{"completed", "canceled"}`) during `poll()`, but bypass `exclude_completed` during `refetch_items()` so completed or canceled issues emit an updated `snapshot_hash`. Normalize `kind="linear_issue"` with `description[:200]`, `due_at`, `archived`, and `status`. Implement `refetch_items()` via `refetch_connector_items()` using `connectors__linear__GET_LINEAR_ISSUE`.

Register `_build_linear` in `waltz/sources/registry.py`, add `_validate_linear_config` in `waltz/sources/validation/source_configs.py`, and add offline tests in `tests/waltz/sources/test_linear.py`, `tests/waltz/sources/test_connector_port.py`, and `tests/waltz/sources/test_registry.py`.

### Milestone 4: Notion Connector (`notion`)

In `waltz/sources/connector_port.py`, add `connectors__notion__QUERY_DATABASE_WITH_FILTER` and `connectors__notion__FETCH_ROW` to `READONLY_CONNECTOR_ALLOWLIST`.

Create `waltz/sources/notion.py` implementing `normalize_notion_database_id(raw: str) -> str` and `NotionSource`. `normalize_notion_database_id()` strips URL query/fragment parts, extracts a 32-hex UUID (hyphenated or compact), and returns canonical lowercase hyphenated UUID or raises `ValueError`. In `NotionSource.poll()`, fail fast with `CONFIGURATION_ERROR` if `database_ids` is empty; otherwise iterate each database ID, paginate `connectors__notion__QUERY_DATABASE_WITH_FILTER` with `page_size`, `sorts`, optional `filter`, `start_cursor`, `max_pages_per_db` (`3`), and duplicate-cursor guard. On any per-database error, record the error, set `last_poll_truncated = True`, and continue polling remaining databases so sibling databases still ingest while vanished-item detection is safely suppressed. Extract title (configured `title_property` or auto-detected `type == "title"`), optional `status_property`, optional `due_property`, and a deterministic 200-char text snippet. Implement `refetch_items()` via `refetch_connector_items()` with `connectors__notion__FETCH_ROW`, mapping `404`/`410`/`NOT_FOUND` to `deleted_ids` and `in_trash` or `archived` rows to `archived=True` and `metadata["status"] = "archived"`.

Register `_build_notion` in `waltz/sources/registry.py`, add `_validate_notion_config` in `waltz/sources/validation/source_configs.py`, and add a cross-field check in `waltz/sources/validation/apply.py` rejecting `"notion"` in `sources` when `source_configs.get("notion", {}).get("database_ids")` is empty. Add offline tests in `tests/waltz/sources/test_notion.py`, `tests/waltz/sources/test_connector_port.py`, and `tests/waltz/sources/test_registry.py`.

### Milestone 5: Dashboard API, Desktop UI, Skill, and Reference Docs

In `dashboard/plugin_api.py`, expand `DEFAULT_AVAILABLE_SOURCES` to `("googlecalendar", "gmail", "googletasks", "linear", "notion")`.

Under `desktop/src/`, update `drafts.mjs` (`initialDraft`), `components/route-card/settingsValidation.mjs` (`validateGoogleTasksSourceConfig`, `validateLinearSourceConfig`, `validateNotionSourceConfig`, and `buildRouteSettingsPayload`), `components/route-card/SourceConfigSection.mjs`, and `components/RouteCard.mjs` to render dedicated configuration panels and validation for `googletasks`, `linear`, and `notion`. Run `node scripts/build_desktop_plugin.mjs` to update `desktop/plugin.js` cleanly with zero hardcoded hex color literals.

Extend `tests/dashboard/test_plugin_api.py`, `desktop/tests/drafts.test.mjs`, and `desktop/tests/routeCardSettingsValidation.test.mjs` with round-trip and validation coverage for all three new connectors. Update `waltz/hermes_adapter/tool_schemas.py`, `skills/hermes-waltz/SKILL.md`, `README.md`, and `docs/design/006-security-model.md` (T3 allowlist count from 4 to 11).

## Concrete Steps

All commands run from the repository root (the active git worktree for each milestone PR).

For M1 (docs-only verification):

    git status
    git diff --stat origin/master

For M2, M3, M4, and M5 (Python lint, format, strict typing, boundary, and unit tests):

    ruff check .
    ruff format --check .
    mypy
    pytest -rs

For M5 (desktop bundle rebuild, drift check, syntax, theme compliance, and unit tests):

    node scripts/build_desktop_plugin.mjs
    node scripts/build_desktop_plugin.mjs --check
    node --input-type=module --check < desktop/plugin.js
    node --test desktop/tests/*.test.mjs

Expected outcome: `ruff check .` and `ruff format --check .` exit `0`, `mypy` reports `Success: no issues found`, `pytest -rs` passes with zero failures and no unexpected skips, and all desktop checks exit `0`.

## Validation and Acceptance

Acceptance is verified per milestone:

- M1: All three documents (`docs/prd/004-built-in-connectors.md`, `docs/design/007-built-in-connectors-expansion.md`, `docs/exec-plans/active/built-in-connectors-expansion.md`) exist, every relative markdown link resolves to a real file in the repository, and no stale references to removed paths (such as `weather` or monolithic `waltz/sources/validation.py`) remain.
- M2: `pytest -rs tests/waltz/sources/test_googletasks.py` passes, demonstrating baseline normalization (`kind="google_task"`, composite `tasklist_id/task_id`), `dueMax` calculation when `due_lookahead_days` is set, `tasklist_filter`, truncation signaling, and `refetch_items` handling completed, `deleted: true`, `404`, and malformed IDs.
- M3: `pytest -rs tests/waltz/sources/test_linear.py` passes, demonstrating cached `"me"` resolution (one `GET_CURRENT_USER` call across multiple polls), fail-closed behavior when `"me"` resolution fails, cursor pagination with cycle guard, `exclude_completed` during poll vs. bypass during refetch, and `data.issue is None` mapped to `deleted_ids`.
- M4: `pytest -rs tests/waltz/sources/test_notion.py` passes, demonstrating URL and compact UUID normalization, multi-database polling with partial-failure `last_poll_truncated = True`, title auto-detection, status/due extraction, `refetch_items` for `404` and `in_trash`/`archived`, and `apply_route_update()` rejecting `"notion"` without `database_ids`.
- M5: `GET /api/plugins/hermes-waltz/overview` returns `["googlecalendar", "gmail", "googletasks", "linear", "notion"]` in `available_sources`; `PUT /api/plugins/hermes-waltz/routes/{route_id}` round-trips valid configs and rejects invalid ones with HTTP 400; `desktop/tests/*.test.mjs` and `node scripts/build_desktop_plugin.mjs --check` pass; `tests/waltz/kernel/test_import_graph.py` confirms zero forbidden imports in `waltz/kernel/`.

## Idempotence and Recovery

All changes in this plan are additive and require no destructive SQLite migrations. Existing routes with `googlecalendar` and `gmail` continue working unchanged because `source_configs` keys are optional and additive. If a milestone PR needs rework, reverting or amending that milestone branch leaves `master` and existing routes unaffected. Re-running `node scripts/build_desktop_plugin.mjs` is deterministic and idempotent.

## Artifacts and Notes

Reference PR: `https://github.com/HatsuneMiku3939/hermes-waltz/pull/89` (branch `docs/built-in-connectors`).

After M5 merges, record final test counts and move this ExecPlan to `docs/exec-plans/completed/YYYY-MM-built-in-connectors-expansion.md`.

## Interfaces and Dependencies

All new code uses Python 3.11+ standard library modules plus existing repository types (`waltz.kernel.models.InboxItem`, `RefetchResult`, `compute_snapshot_hash`, `DEFAULT_MAX_REFETCH_PER_POLL`, `waltz.kernel.ports.Clock`, `SystemClock`, `SourceAdapter`). No new third-party Python or Node dependencies are introduced.

In `waltz/sources/connector_helpers.py`, extend `refetch_connector_items` with backward-compatible optional keyword arguments:

    def refetch_connector_items(
        *,
        connector: ConnectorPort,
        tool: str,
        item_ids: list[str],
        call_id_prefix: str,
        build_arguments: Callable[[str], dict[str, Any]],
        extract_single: Callable[[Any], dict[str, Any] | None],
        normalize_raw: Callable[[dict[str, Any]], InboxItem | None],
        missing_payload_error: str,
        now_ts: int,
        is_deleted_response: Callable[[Any], bool] | None = None,
        is_deleted_item: Callable[[dict[str, Any]], bool] | None = None,
    ) -> RefetchResult: ...

In `waltz/sources/googletasks.py`, define:

    class GoogleTasksSource:
        name: str
        track_vanished: bool
        max_refetch_per_poll: int
        last_poll_truncated: bool
        def poll(self) -> tuple[list[InboxItem], str | None]: ...
        def refetch_items(self, item_ids: list[str]) -> RefetchResult: ...

In `waltz/sources/linear.py`, define:

    class LinearSource:
        name: str
        track_vanished: bool
        max_refetch_per_poll: int
        last_poll_truncated: bool
        def poll(self) -> tuple[list[InboxItem], str | None]: ...
        def refetch_items(self, item_ids: list[str]) -> RefetchResult: ...

In `waltz/sources/notion.py`, define:

    def normalize_notion_database_id(raw: str) -> str: ...

    class NotionSource:
        name: str
        track_vanished: bool
        max_refetch_per_poll: int
        last_poll_truncated: bool
        def poll(self) -> tuple[list[InboxItem], str | None]: ...
        def refetch_items(self, item_ids: list[str]) -> RefetchResult: ...
