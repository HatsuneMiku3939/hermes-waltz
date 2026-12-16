# Batch 4: Multi-Route Parallel Isolation, History Retention/Pruning, SQLite Summary Stats & v0.13.0 Release

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This repository checks in `.agents/PLANS.md`, and this document must be maintained in accordance with `.agents/PLANS.md`. All repository documentation, code comments, and commit messages in `hermes-waltz` must remain in English, and `waltz/kernel/` must remain pure Python stdlib plus SQLite with zero imports from `hermes_cli` or `gateway`.

GitHub issues covered by this plan: [#67](https://github.com/HatsuneMiku3939/hermes-waltz/issues/67) (Isolate multi-route scheduler execution with bounded `ThreadPoolExecutor` concurrency) and [#68](https://github.com/HatsuneMiku3939/hermes-waltz/issues/68) (Add SQLite history retention/pruning and compact 24h/7d summary statistics), followed by Milestone 3 (`v0.13.0` version bump and changelog).

## Purpose / Big Picture

After completing this plan, Hermes Waltz will execute due wakes across multiple routes concurrently using a bounded worker pool so a slow Full Triage run on one route never blocks scheduled briefs, follow-ups, or polls on sibling routes; automatically prune aged `runs`, `triage_results`, and terminal `outbox` records according to a configurable retention window (`retention_days`, default 30) to bound SQLite growth and personal data retention; and surface compact 24h/7d SQLite summary statistics in `route_status()`, Dashboard API `/overview`, and `desktop/plugin.js`. Finally, plugin manifests and `CHANGELOG.md` will be bumped to `v0.13.0`.

## Progress

- [x] (2026-12-16 09:40Z) Migrated Batch 4 tracking issues to public GitHub Issues (`#67`, `#68`) and authored this ExecPlan with Milestones 1 through 3.
- [x] (2026-12-16 09:35Z) Milestone 1 (`#67`): Bounded `ThreadPoolExecutor` multi-route execution isolation in `WaltzPluginRuntime.run_scheduler_tick_sync()` with `max_concurrent_routes` config and concurrent regression tests.
- [x] (2026-12-16 09:40Z) Milestone 2 (`#68`): `WaltzStore.prune_history()` + periodic throttled pruning (`retention_days` config) and `WaltzStore.route_summary_stats()` (24h / 7d) exposed in `route_status()`, Dashboard `/overview`, and `desktop/plugin.js`.
- [x] (2026-12-16 09:50Z) Milestone 3 (`v0.13.0` release): Bumped version to `0.13.0` in `plugin.yaml`, `pyproject.toml`, and `dashboard/manifest.json`, and added `[0.13.0]` release notes to `CHANGELOG.md`.

## Surprises & Discoveries

- Observation: `WaltzKernel` already guards each route with a per-route `threading.Lock` (`_route_locks`) and `WaltzStore` guards all SQLite operations with `self._lock = threading.RLock()`, providing a clean thread-safety foundation for bounded multi-route execution in `plugin.py`.
  Evidence: `waltz/kernel/engine.py` Stage 1 claim lock and `waltz/kernel/store.py` `RLock`.

## Decision Log

- Decision: Exclude webhook-based event-driven wakes (`#67`) and external OpenTelemetry SDK dependencies (`#68`).
  Rationale: Webhook endpoints require public HTTPS ingress and provider watch management beyond a lightweight polling plugin; SQLite retention and local 24h/7d rollups cover operational needs while keeping `waltz/kernel/` zero-dependency.
  Date/Author: 2026-12-16 / Master & Miku

- Decision: Keep `prune_history()` strictly scoped to aged `runs`, `triage_results`, and terminal (`sent` / `expired`) `outbox` rows, never deleting `routes`, `inbox_events`, `source_state`, `pending`/`delivering` `timers`, or `pending` `outbox` rows.
  Rationale: Deleting `inbox_events` would trigger spurious re-notifications of existing items on the next poll; pruning only historical logs and terminal outbox records bounds DB size safely.
  Date/Author: 2026-12-16 / Miku

## Outcomes & Retrospective

- **Milestone 1 (`#67`)**: Added `max_concurrent_routes` (`1..16`, default `4`) to `plugin.yaml` and `WaltzPluginRuntime`, extracted per-route error-isolated `_execute_route_wake()`, and updated `run_scheduler_tick_sync()` to execute multi-route ticks via a bounded `ThreadPoolExecutor(thread_name_prefix="waltz-route")` while preserving inline execution for single-route or `max_concurrent_routes=1` ticks. Verified with `ruff check .`, `ruff format --check .`, and `pytest -ra` (`167 passed`), including concurrent `threading.Event` isolation, sibling exception isolation, and config clamping tests in `tests/test_hermes_adapter.py`.
- **Milestone 2 (`#68`)**: Added `retention_days` (`int`, default `30`, `0` disables pruning) to `plugin.yaml` and `WaltzPluginRuntime`; implemented `WaltzStore.prune_history()` (strictly scoped to aged `runs`, `triage_results`, and terminal `sent`/`expired` `outbox` rows while preserving `routes`, `inbox_events`, `source_state`, `timers`, and `pending` `outbox` rows) and `WaltzStore.route_summary_stats()` (24h/7d windows exposed via `route_status()` and Dashboard `/overview`); wired hourly throttled pruning (`3600s`, error-isolated) into `WaltzPluginRuntime.run_scheduler_tick_sync()`; and added a compact 24h/7d summary stats strip to each route card in `desktop/plugin.js`. Verified with `ruff check .`, `ruff format --check .`, `pytest -ra` (`173 passed`), `node --check desktop/plugin.js`, `hermes plugins validate .`, and kernel isolation AST checks.
- **Milestone 3**: Version metadata and changelog for `0.13.0` merged in [PR #72](https://github.com/HatsuneMiku3939/hermes-waltz/pull/72) after all six CI checks passed. GitHub release publication and deployment to the live Hermes instance are outside this plan.

## Context and Orientation

- `waltz/hermes_adapter/plugin.py`: `WaltzPluginRuntime.run_scheduler_tick_sync()` currently iterates manual wakes and `scheduler.due_wakes()` sequentially on a single thread.
- `waltz/kernel/store.py`: Manages SQLite tables `routes`, `inbox_events`, `source_state`, `timers`, `outbox`, `runs`, and `triage_results`, plus `route_status()`.
- `dashboard/plugin_api.py` & `desktop/plugin.js`: Dashboard `/overview` API and Gateway Webapp UI.
- `plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, `CHANGELOG.md`: Plugin config schema and version metadata.

## Plan of Work

### Milestone 1: Multi-Route Parallel Execution Isolation (`#67`)

- Add `max_concurrent_routes` to `plugin.yaml` `config_schema` (`type: int`, `default: 4`, clamped to `1..16` in `WaltzPluginRuntime`).
- In `waltz/hermes_adapter/plugin.py`:
  - Collect all due tasks for the tick (manual wakes first, then scheduled `due_wakes` excluding already-manual-woken routes).
  - When `len(tasks) <= 1` or `max_concurrent_routes <= 1`, execute directly inline (zero thread-pool overhead for single-route setups).
  - When `len(tasks) > 1`, submit per-route wake callables to `concurrent.futures.ThreadPoolExecutor(max_workers=min(max_concurrent_routes, len(tasks)))` and collect results in order, isolating any exception per route so sibling routes and the scheduler loop never abort.
- Add regression tests in `tests/test_hermes_adapter.py`:
  - Two-route barrier/event test proving Route B runs concurrently while Route A is blocked inside a slow wake/triage call.
  - Exception in Route A does not prevent Route B from completing cleanly.

### Milestone 2: History Retention/Pruning & 24h/7d SQLite Summary Stats (`#68`)

- Add `retention_days` to `plugin.yaml` `config_schema` (`type: int`, `default: 30`, `0` disables automatic pruning).
- In `waltz/kernel/store.py`:
  - Add `prune_history(self, *, retention_days: int, now_utc: datetime | None = None) -> dict[str, int]`:
    - If `retention_days <= 0`, return `{"runs": 0, "triage_results": 0, "outbox": 0}` immediately.
    - Compute cutoff ISO timestamp (`now_utc - timedelta(days=retention_days)`).
    - Atomically delete: `runs WHERE started_at < cutoff`, `triage_results WHERE created_at < cutoff`, and `outbox WHERE status IN ('sent', 'expired') AND COALESCE(updated_at, created_at) < cutoff`.
    - Return exact deleted row counts per table.
  - Add `route_summary_stats(self, route_id: str, *, now_utc: datetime | None = None) -> dict[str, dict[str, int]]`:
    - Computes `"24h"` and `"7d"` windows over `runs` for `route_id`: `total_runs`, `delivered`, `silent` (`SILENT`, `TRIAGED_SILENT`, `SILENT_DUPLICATE_DIGEST`), `errors` (`DELIVERY_FAILED`, `TRIAGE_ERROR`, `OUTBOX_EXPIRED`), and `source_error_runs` (`source_errors_json != '[]'`), plus current `pending_outbox` count.
  - Include `"summary_stats": self.route_summary_stats(route_id)` in `route_status(route_id)`.
- In `waltz/hermes_adapter/plugin.py`:
  - Call `self.store.prune_history(retention_days=self._retention_days)` periodically inside `run_scheduler_tick_sync()` throttled to at most once per hour (e.g., `3600s` interval tracked on `self._last_prune_monotonic`), wrapped in exception handling so pruning never interrupts waking.
- In `desktop/plugin.js`:
  - Render a compact, unobtrusive 24h / 7d summary stats strip per route card (using existing `.hw-*` theme classes and zero hardcoded colors) when `summary_stats` is present in `/overview`.
- Add unit tests in `tests/test_kernel_store.py`, `tests/test_dashboard_api.py`, and `tests/test_hermes_adapter.py`, plus `node --check desktop/plugin.js`.

### Milestone 3: Release `v0.13.0` Version Bump and Changelog

- Update `plugin.yaml`, `pyproject.toml`, and `dashboard/manifest.json` to `0.13.0`.
- Add `[0.13.0] — 2026-12-16` entry to `CHANGELOG.md` summarizing `#67`, `#68`, and the Triage Provider/Model dropdown UI (`#66`).

## Concrete Steps & Validation

- Each milestone runs in a dedicated task worktree verified with `$TMPDIR/waltz-b2-runtime-checks/bin/ruff check .`, `ruff format --check .`, `pytest -ra`, `node --check desktop/plugin.js`, kernel isolation AST check, and hosted GitHub Actions CI (6/6) before merging and cleaning up with `clean-merged-worktrees`.

## Idempotence and Recovery

No destructive SQLite schema changes are introduced. `prune_history()` is idempotent and preserves all active route and deduplication state (`routes`, `inbox_events`, `source_state`, `pending`/`delivering` `timers`, `pending` `outbox`).

## Artifacts and Notes

Planned file touch list:

    plugin.yaml
    pyproject.toml
    dashboard/manifest.json
    CHANGELOG.md
    waltz/kernel/store.py
    waltz/hermes_adapter/plugin.py
    desktop/plugin.js
    tests/test_kernel_store.py
    tests/test_hermes_adapter.py
    tests/test_dashboard_api.py

## Interfaces and Dependencies

No new third-party dependencies. `waltz/kernel/` remains stdlib + SQLite only.
