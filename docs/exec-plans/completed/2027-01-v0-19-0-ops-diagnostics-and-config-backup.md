# v0.19.0 Operational Diagnostics, Item "Why" Replay, and Route Config Backup/Restore

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds. This document must be maintained in accordance with `.agents/PLANS.md`.

## Purpose / Big Picture

After completing this plan, Hermes Waltz operators gain three deterministic, zero-LLM operational capabilities without changing the plugin's architectural boundary or introducing new external dependencies. First, operators can run a deterministic health check (`waltz_health`, summarized in `waltz_status` and surfaced as a header badge in the Webapp UI) that detects concrete failure conditions—stalled scheduler ticks, missing `workspace_dir` for `full` triage, unreachable channels, growing `pending` outbox backlogs, repeated `TRIAGE_ERROR` loops, and consecutive per-source polling errors—and emits a single pointer-only transition alert when the active failure set changes. Second, operators can ask *why* a specific tracked email, calendar event, task, or issue was notified, muted, or reminded by running `waltz_explain_item` in chat or clicking an item in the Webapp Run Trace Inspector, receiving a chronological timeline assembled directly from existing SQLite records. Third, operators can export any route's portable configuration as a versioned JSON file (`schema_version: 1`) from the Webapp UI and safely restore it onto an existing bound route with a pre-apply diff preview, strict validation parity, and environment-mismatch protection for `workspace_dir` and pinned `connector_alias` values, while leaving channel bindings and runtime state untouched.

## Progress

- [x] (2027-01-02 02:55Z) Updated `docs/prd/002-settings-ui.md`, `docs/prd/003-sources-triage-automation.md`, and `docs/prd/README.md` with v0.19.0 UI-only export/import, route health badge, and `waltz_explain_item` requirements.
- [x] (2027-01-02 03:00Z) Authored `docs/design/012-route-config-export-import.md`, `docs/design/013-deterministic-health-check.md`, and Section 7 of `docs/design/011-triage-sandbox.md`; updated `docs/design/README.md`.
- [x] (2027-01-02 03:05Z) Authored this ExecPlan (`docs/exec-plans/active/v0-19-0-ops-diagnostics-and-config-backup.md`) and incorporated advisor design review fixes (layer placement, exact schema keys, trace/outbox join rules, query-param explain route, and scheduler heartbeat/retry edge cases).
- [x] (2027-01-02 03:45Z) Milestone 1 (PR 1): Implement zero-LLM deterministic health check (`waltz/kernel/health.py`, additive `routes` alert columns, `waltz_health`, `waltz_status` health summary, pointer-only transition alerting, Dashboard API, Desktop UI header badge, kernel import-graph prefix guard, L1/L2 tests).
- [x] (2027-01-02 04:15Z) Milestone 2 (PR 2): Implement item-level "Why" replay (`matched_triage_rules` & priority-ordered trace enrichment, store read helpers, `waltz/kernel/explain.py`, `waltz_explain_item`, Dashboard API query-param explain endpoint, Run Trace Inspector item click drawer, L1/L2 tests).
- [x] (2027-01-02 04:30Z) Milestone 3 (PR #236): Implement UI-only route config export/import (`waltz/sources/validation/backup.py`, Dashboard API `/export`, `/import/preview`, `/import` with `512 KiB` body cap, Desktop UI backup/restore modal with diff & mismatch warnings, L1 tests).
- [x] (2027-01-02 04:45Z) Milestone 4 (PR 4): Updated `README.md` (11 tools + UI diagnostics/backup), `skills/hermes-waltz/SKILL.md`, `docs/testing/acceptance-criteria.md`, Design 012/013 status headers, verified full `make check` and `hermes plugins validate .`, and archived this ExecPlan to `docs/exec-plans/completed/`.

## Surprises & Discoveries

- Observation: `runs.trace_json` (assembled in `waltz/kernel/wake_trace.py`) already records per-item `source`, `item_id`, `status`, `snapshot_hash`, `timestamp`, `unread`, and reminder metadata alongside `triage` decisions and `delivery.outbox_id` / `delivery.digest_hash`. However, `build_initial_wake_trace()` currently truncates `polled_items[:50]` without prioritizing changed items and does not record `item.metadata["status"]` (`"vanished"` / `"deleted"`), and `build_triage_ran_trace()` omits `matched_triage_rules`.
  Evidence: Inspected `waltz/kernel/wake_trace.py` lines 18 and 111–205.
- Observation: `apply_route_update()`, `HOSTED_CONNECTOR_SOURCES`, and `extract_connector_alias()` live in `waltz/sources/validation/`, and `tests/waltz/kernel/test_import_graph.py` currently checks strongly connected components (cycles) while `tests/waltz/kernel/test_sandbox.py` enforces forbidden import prefixes per module. Putting config backup/restore in `waltz/sources/validation/backup.py` keeps `waltz/kernel/` strictly free of `waltz.sources` imports.
  Evidence: Advisor code review against `waltz/sources/validation/apply.py` line 38, `waltz/sources/validation/source_configs.py` lines 81–114, and `tests/waltz/kernel/test_import_graph.py`.
- Observation: `waltz/hermes_adapter/scheduler_runner.py` line 190 returns early when `not tasks`, so updating `last_tick_at` only after route evaluation would cause false `SCHEDULER_STALLED` alerts on idle ticks.
  Evidence: Advisor code review of `waltz/hermes_adapter/scheduler_runner.py`.

## Decision Log

- Decision: Expose Route Configuration Export and Import exclusively via the Webapp UI and Dashboard API, with zero chat tools.
  Rationale: Keeps large JSON configuration blobs out of LLM chat context and eliminates any write surface from `full` triage subprocesses or chat prompt injection.
  Date/Author: 2027-01-02 / HatsuneMiku3939 & Miku.
- Decision: Place portable config backup/restore logic in `waltz/sources/validation/backup.py` instead of `waltz/kernel/`.
  Rationale: Backup/restore depends on `apply_route_update()`, `HOSTED_CONNECTOR_SOURCES`, and `extract_connector_alias()` and performs zero SQLite I/O; placing it in `waltz/sources/validation/` preserves the zero-`waltz.sources`-import boundary of `waltz/kernel/` cleanly without callback indirection.
  Date/Author: 2027-01-02 / HatsuneMiku3939 & Miku.
- Decision: Exclude "sustained zero items returned" from v0.19.0 health checks and focus strictly on concrete failure signals (`SCHEDULER_STALLED`, `WORKSPACE_DIR_MISSING`, `DELIVERY_UNREACHABLE`, `OUTBOX_BACKLOG`, `TRIAGE_ERROR_LOOP`, `SOURCE_CONSECUTIVE_ERRORS`).
  Rationale: Narrowly filtered sources (such as specific Gmail or Linear queries) legitimately return zero items for long stretches; excluding this check prevents noisy false positives.
  Date/Author: 2027-01-02 / HatsuneMiku3939 & Miku.
- Decision: Deliver health transition alerts as pointer-only direct channel injections (without raw error text and bypassing `outbox`), incrementing `consecutive_delivery_failures` on send failure so dead channels escalate to `DELIVERY_UNREACHABLE` and stop retrying.
  Rationale: Prevents prompt injection from external error strings (`[SEC-001]`), avoids polluting `OUTBOX_BACKLOG`, and guarantees bounded retries.
  Date/Author: 2027-01-02 / HatsuneMiku3939 & Miku.
- Decision: Use query parameters (`GET /routes/{route_id}/items/explain?source=...&item_id=...`) rather than path parameters for the Dashboard explain endpoint.
  Rationale: External `item_id` values may contain `/`, `%2F`, `#`, or `?`, which break path-segment routing in FastAPI and reverse proxies.
  Date/Author: 2027-01-02 / HatsuneMiku3939 & Miku.

## Outcomes & Retrospective

All four milestones of the v0.19.0 plan landed cleanly in four PR-sized increments (`PR #234`, `PR #235`, `PR #236`, and the Milestone 4 docs/skill/AC PR) on top of the initial PRD/Design/ExecPlan PR (`PR #233`). Every PR passed full CI (`ruff`, `mypy --strict`, Desktop JS bundle/tests, Python 3.11–3.13 pytest, `plugin.yaml` sanity, CodeQL, and `Hermes Compat & Fake-LLM E2E` across `v1.0.8` and `v1.1.0`) as well as independent code review and `waltz-smell-audit`. Key lessons: running an `advisor` pass before implementation prevented a kernel-layer boundary violation (`waltz/sources/validation/backup.py` instead of `waltz/kernel/`), query-parameter explain routing avoided `/` ID breakage, and independent `reviewer` + `waltz-smell-audit` passes caught real defects before merge (duplicate `RouteHealthDrawer` rendering in Milestone 1 and unselected multi-item delivery attribution in Milestone 2).

## Context and Orientation

Hermes Waltz is a standalone Hermes Agent plugin organized into four strict layers. The pure kernel lives under `waltz/kernel/` and must contain zero imports from `waltz.sources`, `waltz.hermes_adapter`, `hermes_cli`, or `gateway`. SQLite persistence lives under `waltz/kernel/store/` (`schema.py`, `routes.py`, `inbox.py`, `runs.py`, `outbox.py`, `timers.py`); kernel helpers must use `WaltzStore` methods rather than accessing `store._conn` directly. Inbox source adapters and route-update validation live under `waltz/sources/` (notably `apply_route_update` in `waltz/sources/validation/apply.py`, `source_configs.py`, and read-only `tool_policy.py`). Hermes runtime integration, tool schemas, tool handlers, and scheduler execution live under `waltz/hermes_adapter/` (`plugin.py`, `tool_schemas.py`, `tools.py`, `sandbox_tools.py`, `scheduler_runner.py`). The FastAPI dashboard backend lives in `dashboard/plugin_api.py`, and the zero-build Webapp UI lives under `desktop/src/`, bundled into `desktop/plugin.js` via `node scripts/build_desktop_plugin.mjs` (new modules under `desktop/src/` must be registered in `MODULE_ORDER` inside `scripts/build_desktop_plugin.mjs`) and tested via `node --test 'desktop/tests/**/*.test.mjs'`.

The repository currently ships `v0.18.0` with 9 registered chat tools in `plugin.yaml`: `waltz_bind`, `waltz_configure`, `waltz_status`, `waltz_followup`, `waltz_wake_now`, `waltz_record_triage`, `waltz_get_wake_payload`, `waltz_list_inbox`, and `waltz_preview_triage`. Milestones 1 and 2 each add one read-only chat tool (`waltz_health` and `waltz_explain_item`, bringing the total to 10 then 11); each milestone must update `plugin.yaml`, `waltz/hermes_adapter/tool_schemas.py`, `tests/waltz/hermes_adapter/test_plugin.py`, and `compat/test_01_plugin_lifecycle.py` in the same PR so CI stays green at every step.

## Plan of Work

Work proceeds in four PR-sized milestones. Each milestone is executed in its own task worktree branched from the default branch (`master`), verified independently with `make check`, merged via merge commit (`gh pr merge --merge`), and followed by fast-forwarding the default branch checkout before starting the next milestone.

### Milestone 1 (PR 1): Zero-LLM Deterministic Health Check (`waltz_health`)

Goal: Detect silent operational failures deterministically with zero LLM calls, expose full checks in `waltz_health` and `GET /routes/{route_id}/health`, embed summaries in `waltz_status` and `GET /overview`, render a clickable header health badge in the Webapp UI, emit pointer-only one-shot transition alerts when the active alert set changes, and harden `tests/waltz/kernel/test_import_graph.py` to enforce all four forbidden import prefixes across `waltz/kernel/**/*.py`.

Edit `waltz/kernel/store/schema.py` to add nullable columns `last_health_alert_fingerprint TEXT` and `last_health_alert_at TEXT` to `routes` via `_migrate_schema()`, and add read/write helpers in `waltz/kernel/store/routes.py` (`get_health_alert_state`, `set_health_alert_state`, `clear_health_alert_state`, and a helper to record a direct delivery failure on `consecutive_delivery_failures` / `last_delivery_error_at` / `last_delivery_error`). Add a read helper in `waltz/kernel/store/outbox.py` to count `pending` outbox rows and return the oldest `pending` row's `created_at` timestamp, plus a helper in `waltz/kernel/store/runs.py` to fetch recent run summaries (`trigger`, `decision`, `started_at`, `source_errors`, `trace.triage.ran`, `trace.sources_polled`) needed by the health evaluator.

Create `waltz/kernel/health.py` (pure Python + SQLite only, zero forbidden imports) implementing `evaluate_route_health(...)` and `RouteHealthReport` as specified in `docs/design/013-deterministic-health-check.md`. Implement all six checks: `SCHEDULER_STALLED` (suppressed when `paused=True`, and in no-heartbeat fallback suppressed during active `quiet_hours`, unseeded/newly-bound routes, or `poll_interval_sec == 0`), `WORKSPACE_DIR_MISSING`, `DELIVERY_UNREACHABLE`, `OUTBOX_BACKLOG` (reported independently alongside `DELIVERY_UNREACHABLE`), `TRIAGE_ERROR_LOOP` (last 3 consecutive `trace.triage.ran == true` runs ended in `TRIAGE_ERROR`), and `SOURCE_CONSECUTIVE_ERRORS` (last 3 consecutive polling runs with `source in trace.sources_polled`, excluding `outbox_retry`). Compute a deterministic `alert_fingerprint` from active `warning`/`error` check codes excluding `DELIVERY_UNREACHABLE`.

In `waltz/hermes_adapter/scheduler_runner.py`, update `last_tick_at` on **every active tick before the `if not tasks: return []` early return**, expose `last_tick_at` to tool handlers, and evaluate one-shot transition alerts for bound routes on every active tick: clear `last_health_alert_fingerprint` on recovery, skip when unchanged or inside `quiet_hours`, and deliver a compact pointer-only `[hermes-waltz] route=<id> trigger=health_alert ...` message directly via `delivery_adapter.deliver()` when the fingerprint changes—updating `last_health_alert_fingerprint` and `last_health_alert_at` on success, or recording a delivery failure on failure so dead channels escalate to `DELIVERY_UNREACHABLE` and stop retrying.

In `waltz/hermes_adapter/tool_schemas.py`, `waltz/hermes_adapter/tools.py`, and `waltz/hermes_adapter/plugin.py`, add and register read-only `waltz_health(route_id?: str)` wrapped in `self._profile_scope_cm()` with `"Never call during Full Triage background runs."` in its description, and embed `health: report.to_summary_dict()` in `waltz_status`. Update `plugin.yaml` (`provides_tools` -> 10 tools) and `compat/test_01_plugin_lifecycle.py`.

In `dashboard/plugin_api.py`, include `health` in `overview()` per route and add `GET /routes/{route_id}/health`. In `desktop/src/`, render a clickable route header health pill (`Healthy`, `Degraded (N)`, `Unhealthy (N)`) that toggles a compact diagnostics drawer listing checks and a `Refresh` button, register any new `.mjs` module in `scripts/build_desktop_plugin.mjs` (`MODULE_ORDER`), and rebuild `desktop/plugin.js`.

Add unit and contract tests in `tests/waltz/kernel/test_health.py`, `tests/waltz/kernel/test_import_graph.py`, `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/hermes_adapter/test_tool_schemas.py`, `tests/waltz/hermes_adapter/test_plugin.py`, `tests/waltz/hermes_adapter/test_scheduler_runner.py`, `tests/dashboard/test_plugin_api.py`, and `desktop/tests/`.

### Milestone 2 (PR 2): Item-Level "Why" Replay (`waltz_explain_item`)

Goal: Let operators inspect the full chronological history of a single tracked item—ingestion, `snapshot_hash` transitions, matched `triage_rules`, triage reasoning, `remind_before` scheduling/firing, linked timers, and `outbox` delivery/retry outcomes—via chat (`waltz_explain_item`) and the Webapp Run Trace Inspector, with zero LLM calls and zero new SQLite tables.

In `waltz/kernel/wake_trace.py` and `waltz/kernel/engine.py`, extend `build_triage_ran_trace(...)` with additive `matched_triage_rules: list[dict[str, str]]` (`[{"id": ..., "title": ...}]`) captured from enabled `triage_rules` matched during Stage 3 triage. In `build_initial_wake_trace(...)`, prioritize non-`unchanged` items (`changed`, `remind_due`, `seeded`, `historical_absorbed`) before `unchanged` items under `MAX_TRACE_ITEMS = 50`, and record optional `item_status` (`item.metadata.get("status")`, e.g., `"vanished"` / `"deleted"`) when present.

Add read-only store helpers in `waltz/kernel/store/inbox.py` (`get_inbox_event_state`, `find_inbox_events_by_item_id`) and `waltz/kernel/store/outbox.py` (`get_outbox_by_digest_hash`) so `explain.py` never accesses `store._conn` directly.

Create `waltz/kernel/explain.py` (pure Python + SQLite only) implementing `explain_item(store, route_id, *, item_id=None, source=None, query=None, max_runs_scan=200)` as specified in Section 7 of `docs/design/011-triage-sandbox.md`. Resolve targets by `item_id` (returning an ambiguity candidate list if multiple sources share the same `item_id`) or by `query` via `store.list_recent_inbox_events(..., limit=5)`. Assemble the current `inbox_events` state snapshot plus an oldest-to-newest timeline combining matching `runs` (`trace_json`), `outbox` rows resolved primarily via `trace.delivery.outbox_id` (`get_outbox_by_id`) with legacy `digest_hash` fallback (`get_outbox_by_digest_hash`), `outbox_retry` runs matching that outbox entry, and `timers` linked by `(item_source, item_id)`. Wrap all external text fields (`title`, `status`, snippets) via `<untrusted_external_excerpt>` (`[SEC-001]`).

In `waltz/hermes_adapter/tool_schemas.py`, `waltz/hermes_adapter/sandbox_tools.py`, and `waltz/hermes_adapter/plugin.py`, add and register read-only `waltz_explain_item(item_id?: str, source?: str, query?: str, route_id?: str)` wrapped in `self._profile_scope_cm()` with `"Never call during Full Triage background runs."` in its description. Update `plugin.yaml` (`provides_tools` -> 11 tools) and `compat/test_01_plugin_lifecycle.py`.

In `dashboard/plugin_api.py`, add `GET /routes/{route_id}/items/explain?source=<source>&item_id=<item_id>` (query parameters so external IDs containing `/`, `%2F`, `#`, or `?` never break routing). In `desktop/src/`, make fetched items inside the Run Trace Inspector clickable to open an inline/drawer chronological "Why" timeline panel powered by that endpoint, register any new `.mjs` module in `MODULE_ORDER`, and rebuild `desktop/plugin.js`.

Add tests in `tests/waltz/kernel/test_explain.py`, `tests/waltz/hermes_adapter/test_sandbox_tools.py`, `tests/waltz/hermes_adapter/test_tool_schemas.py`, `tests/waltz/hermes_adapter/test_plugin.py`, `tests/dashboard/test_plugin_api.py`, and `desktop/tests/`.

### Milestone 3 (PR 3): UI-Only Route Configuration Export & Import

Goal: Allow operators to export any route's portable configuration as a versioned JSON file (`schema_version: 1`) from the Webapp UI and restore it onto an existing bound route with a pre-apply diff preview, strict validation parity, and safe environment-mismatch handling—with zero chat tool exposure and zero runtime-state corruption.

Create `waltz/sources/validation/backup.py` implementing `export_route_config(...)` and `prepare_route_import(...)` as specified in `docs/design/012-route-config-export-import.md`. Export all 15 canonical `default_route_settings()` keys (including `triage_model` and `triage_provider`) while excluding `session_key` and all runtime/health columns. On import, enforce `schema_version == 1`, `MAX_CONFIG_BACKUP_BYTES = 512 * 1024`, and strict key allowlists (rejecting unknown or runtime keys with `ValueError`). Resolve `workspace_dir` (preserve existing by default with `WORKSPACE_DIR_MISMATCH` warning; allow opt-in `apply_workspace_dir=True` plus `WORKSPACE_DIR_MISSING` check) and `connector_alias` (preserve every pinned alias on `existing`—including disabled sources—and clean up legacy `extra_params.connector_alias` before calling `apply_route_update`, emitting `CONNECTOR_ALIAS_PRESERVED` / `CONNECTOR_ALIAS_ADOPTED`). Delegate final validation to `apply_route_update(existing, resolved_payload, available_types, merge_source_configs=False)` and compute a compact structured `diff`.

In `dashboard/plugin_api.py`, add `export_route_config`, `preview_route_import`, and `import_route_config` service methods and wire `GET /routes/{route_id}/export`, `POST /routes/{route_id}/import/preview`, and `POST /routes/{route_id}/import` with a raw request body `512 KiB` size guard (`413`/`400`) before JSON parsing. Verify that `/import/preview` performs zero DB writes and `/import` writes only through `store.upsert_route(updated, now_iso)` while preserving `session_key`, `seeded_at`, `last_daily_brief_date`, delivery/health alert state, and all operational tables.

In `desktop/src/`, add `Export JSON` and `Import JSON` controls to the route card header, implement file download (`waltz-<route_id>-config-YYYYMMDD.json`) and an inline import modal/panel supporting file upload or JSON paste, live `/import/preview` diff & warning display, the unchecked-by-default `Overwrite local workspace_dir` option when a mismatch exists, and `Apply Backup` confirmation that refreshes card state and clears unsaved draft flags. Register any new `.mjs` module in `MODULE_ORDER` and rebuild `desktop/plugin.js`.

Add tests in `tests/waltz/sources/test_config_backup.py`, `tests/dashboard/test_plugin_api.py`, and `desktop/tests/`.

### Milestone 4 (PR 4): Operator Skill, AC Map, Docs & v0.19.0 Release Readiness

Goal: Align operator documentation, acceptance criteria, and release artifacts with the three shipped features, then verify all L1/L2/L3 gates cleanly.

Update `skills/hermes-waltz/SKILL.md` to document `waltz_health` (and the embedded `health` summary in `waltz_status`), `waltz_explain_item` (paired with `waltz_list_inbox` and `waltz_preview_triage`), and the Webapp UI JSON export/import workflow (noting that backup/restore is UI-only). Update `docs/testing/acceptance-criteria.md` with concise L1/L2 AC rows for deterministic health check, item "Why" replay, and UI-only config export/import. Update `docs/design/012-route-config-export-import.md` and `docs/design/013-deterministic-health-check.md` status headers from `Proposed` to `Implemented (v0.19.0)`, and update `README.md` / `site/` user-facing copy only if needed without exposing internal tool names in `site/`.

Run full verification (`make check`, `hermes plugins validate .`, and `compat-e2e` if local Hermes compat env is available), update this ExecPlan's living sections, and move the plan to `docs/exec-plans/completed/2027-01-v0-19-0-ops-diagnostics-and-config-backup.md` once all milestones are merged and verified.

## Concrete Steps

All commands run from the repository checkout root (`<repo-root>`):

    # 1. Run full lint, format check, strict mypy, Desktop JS checks/tests, and pytest
    make check

    # 2. Run pytest with skip visibility to confirm no unintended skips
    python3 -m pytest -rs

    # 3. Rebuild Desktop Webapp bundle after editing desktop/src/* and verify zero drift
    node scripts/build_desktop_plugin.mjs
    node scripts/build_desktop_plugin.mjs --check

    # 4. Validate Hermes plugin manifest & public API imports
    hermes plugins validate .

Expected result: `make check` exits `0` with zero ruff, mypy, or Node test failures; `python3 -m pytest -rs` reports all tests passing with no unexpected skips; `hermes plugins validate .` exits `0` with zero errors or private-import warnings.

## Validation and Acceptance

Each milestone is accepted only when its observable behaviors are proven by automated tests and zero regressions occur:

- Milestone 1 acceptance: Calling `waltz_health` on a healthy route returns `status: "healthy"` with all 6 checks passing; introducing a missing `workspace_dir`, 3 consecutive `trace.triage.ran == true` `TRIAGE_ERROR` runs, an old `pending` outbox item, or 3 consecutive polling-run source errors transitions the report to `degraded`/`unhealthy`; idle scheduler ticks update `last_tick_at` before early return so no false `SCHEDULER_STALLED` occurs; no-heartbeat fallback suppresses `SCHEDULER_STALLED` during active `quiet_hours`, unseeded routes, or `poll_interval_sec == 0`; scheduler ticks emit a pointer-only transition alert exactly once per unique `alert_fingerprint`, respect `quiet_hours`, increment `consecutive_delivery_failures` on send failure, stay silent on steady-state repeats, and reset on recovery; `DELIVERY_UNREACHABLE` never injects a channel alert; `waltz_status` and `GET /overview` include the health summary; the Webapp renders the health badge and expandable checks.
- Milestone 2 acceptance: Calling `waltz_explain_item` with an `item_id` or `query` returns the item's current `inbox_events` state plus an oldest-to-newest timeline covering ingestion (`seeded`, `changed`, `unchanged`, `historical_absorbed`, `remind_due`, optional `item_status`), `snapshot_hash` changes, `matched_triage_rules` (or `null` for legacy traces), triage verdict/reason, `remind_before`/linked timers, and `outbox` delivery plus `outbox_retry` outcomes with all external text wrapped in `<untrusted_external_excerpt>` and zero DB mutations; `GET /routes/{route_id}/items/explain?source=...&item_id=...` handles IDs containing `/` and `?` cleanly; clicking an item in the Webapp Run Trace Inspector displays the same timeline.
- Milestone 3 acceptance: `GET /routes/{route_id}/export` returns a `schema_version: 1` JSON bundle containing all 15 canonical settings keys and no `session_key` or runtime/health columns; `POST /routes/{route_id}/import/preview` returns a structured diff and mismatch warnings without mutating SQLite; `POST /routes/{route_id}/import` rejects oversized (`> 512 KiB`), unknown-key, write-capable `custom_sources`, or invalid-schema payloads with HTTP `400`/`413`, preserves pinned `connector_alias` (including disabled sources), `session_key`, `seeded_at`, `inbox_events`, `timers`, `runs`, and `outbox`, and applies portable settings cleanly; zero chat tools exist for export/import.
- Milestone 4 acceptance: `skills/hermes-waltz/SKILL.md`, `docs/testing/acceptance-criteria.md`, `plugin.yaml` (11 tools), `make check`, and `hermes plugins validate .` all pass cleanly.

## Idempotence and Recovery

All schema changes in this plan are strictly additive (`ALTER TABLE routes ADD COLUMN ...` guarded by `PRAGMA table_info(routes)` in `_migrate_schema()`), making migrations safe to run repeatedly across restarts. Read-only tools (`waltz_health`, `waltz_explain_item`) and `/import/preview` never write to SQLite. If an import fails validation at any step, `prepare_route_import()` raises `ValueError` before `store.upsert_route()` is called, leaving the existing route configuration completely intact.

## Artifacts and Notes

- Milestone 1 (PR #234): Implemented per-route health diagnostics (`waltz/kernel/health.py`, `waltz_health`, `GET /routes/{route_id}/health`, `RouteHealthSection`, and transition alerting).
- Milestone 2 (PR #235): Implemented item-level "Why" replay (`waltz/kernel/explain.py`, `waltz_explain_item`, priority-ordered trace enrichment with `matched_triage_rules` and `item_status`, read-only store helpers, `GET /routes/{route_id}/items/explain`, and clickable Run Trace Inspector `ItemExplainDrawer`). Verified with `node scripts/build_desktop_plugin.mjs --check`, `make check`, and `pytest -rs`.
- Milestone 3 (PR #236): Implemented UI-only route configuration export/import (`waltz/sources/validation/backup.py`, Dashboard API `GET /routes/{route_id}/export`, `POST /routes/{route_id}/import/preview`, `POST /routes/{route_id}/import` with `512 KiB` body cap, Desktop UI `RouteBackupModal` with file upload/paste, live diff preview, and `workspace_dir`/`connector_alias` mismatch warnings). Verified with `node scripts/build_desktop_plugin.mjs --check`, `make check`, and `pytest -rs` (655 passed, 2 skipped; 40/40 Desktop JS tests).
- Milestone 4: Updated `README.md`, `skills/hermes-waltz/SKILL.md`, `docs/testing/acceptance-criteria.md`, and Design `012`/`013` status headers to `Implemented (v0.19.0)`; archived this ExecPlan to `docs/exec-plans/completed/2027-01-v0-19-0-ops-diagnostics-and-config-backup.md`.

## Interfaces and Dependencies

No new third-party Python or JavaScript packages are introduced. All modules use Python standard library, SQLite3, existing FastAPI Dashboard router (`dashboard/plugin_api.py`), and the existing zero-build ESM Desktop UI (`desktop/src/` -> `desktop/plugin.js`).

In `waltz/kernel/health.py`, define:

    @dataclass(frozen=True)
    class HealthCheckItem:
        code: str
        status: Literal["ok", "warning", "error"]
        message: str
        details: dict[str, Any] = field(default_factory=dict)

    @dataclass(frozen=True)
    class RouteHealthReport:
        route_id: str
        status: Literal["healthy", "degraded", "unhealthy"]
        summary: str
        alert_fingerprint: str | None
        checked_at: str
        checks: tuple[HealthCheckItem, ...]

        def to_dict(self) -> dict[str, Any]: ...
        def to_summary_dict(self) -> dict[str, Any]: ...

    def evaluate_route_health(
        store: WaltzStore,
        route: RouteConfig,
        *,
        now: datetime,
        last_tick_at: datetime | None = None,
        tick_interval_sec: int = 60,
        paused: bool = False,
        dir_exists: Callable[[str], bool] | None = None,
    ) -> RouteHealthReport: ...

In `waltz/kernel/explain.py`, define:

    def explain_item(
        store: WaltzStore,
        route_id: str,
        *,
        item_id: str | None = None,
        source: str | None = None,
        query: str | None = None,
        max_runs_scan: int = 200,
    ) -> dict[str, Any]: ...

In `waltz/sources/validation/backup.py`, define:

    CONFIG_BACKUP_SCHEMA_VERSION = 1
    MAX_CONFIG_BACKUP_BYTES = 512 * 1024

    @dataclass(frozen=True)
    class ImportPreviewResult:
        updated: RouteConfig
        has_changes: bool
        diff: dict[str, Any]
        warnings: tuple[dict[str, str], ...]

    def export_route_config(route: RouteConfig, *, exported_at: str) -> dict[str, Any]: ...

    def prepare_route_import(
        existing: RouteConfig,
        bundle: dict[str, Any],
        available_types: tuple[str, ...],
        *,
        apply_workspace_dir: bool = False,
        path_exists: Callable[[str], bool] | None = None,
    ) -> ImportPreviewResult: ...
