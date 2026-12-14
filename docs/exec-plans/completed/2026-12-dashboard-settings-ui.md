# Hermes Waltz Dashboard Settings UI and Config Schema

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document must be maintained in accordance with `.agents/PLANS.md` in this repository.

## Purpose / Big Picture

After completing this plan, a Hermes Waltz user can inspect and edit all Waltz settings through two native Hermes surfaces without manually editing SQLite or YAML files:

1. **Hermes Web Dashboard Tab (`Waltz`)**: A dedicated tab inside Hermes Dashboard / Gateway Webapp (`/hermes-waltz`) where the user can view all bound routes (`personal`, `work`, etc.), edit each route's Inbox source list, poll interval (`poll_interval_sec`), daily brief time (`daily_brief_time`), and timezone, inspect and cancel active 1-shot follow-up timers, inspect recent wake runs and source errors, and delete unused routes.
2. **Manifest `config_schema` (`plugin.yaml`)**: Declares plugin-level settings (`tick_interval_sec`, `default_timezone`, `default_poll_interval_sec`) so `hermes plugins config hermes-waltz` and the built-in Plugins settings panel validate and edit them natively.

Changes made in the Dashboard UI persist directly to the canonical SQLite `waltz.db` store and are picked up automatically by the running `waltz-scheduler` on its next tick without requiring a gateway restart.

## Progress

- [x] (2026-12-14 12:30Z) Verified native Hermes Dashboard plugin contract from installed `whiteboard` and `memory-wiki` plugins (`dashboard/manifest.json`, FastAPI `dashboard/plugin_api.py` mounted at `/api/plugins/<name>/`, and `window.__HERMES_PLUGIN_SDK__` + `window.__HERMES_PLUGINS__.register(...)`).
- [x] (2026-12-14 12:40Z) Milestone 1: Add `config_schema` to `plugin.yaml`, add `delete_route` and `cancel_timer` mutations to `WaltzStore` (`waltz/kernel/store.py`), add `waltz/hermes_adapter/db_path.py` pointer/fallback helper, and ensure `WaltzPluginRuntime` dynamically refreshes source adapters from SQLite when route config changes at runtime.
- [x] (2026-12-14 12:44Z) Milestone 2: Implement the FastAPI dashboard backend (`dashboard/manifest.json`, `dashboard/plugin_api.py`) and offline API unit tests (`tests/test_dashboard_api.py`).
- [x] (2026-12-14 12:48Z) Milestone 3: Implemented the zero-build Hermes Dashboard frontend (`dashboard/dist/index.js`) using `window.__HERMES_PLUGIN_SDK__` and `window.__HERMES_PLUGINS__.register("hermes-waltz", WaltzDashboardPage)`, added the `dashboard-js` `node --check` CI job to `.github/workflows/ci.yml`, bumped version to `0.2.0` (`plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`), documented Dashboard UI & `hermes plugins config` in `README.md`, and verified `node --check`, offline unit tests, and `hermes plugins validate .`.

## Surprises & Discoveries

- Observation: Hermes Dashboard plugins mount `dashboard/plugin_api.py`'s FastAPI `router` automatically at `/api/plugins/<name>/` and expose React, hooks, and UI primitives (`Card`, `CardHeader`, `CardTitle`, `CardContent`, `Badge`, `Button`, `Input`, `cn`) via `window.__HERMES_PLUGIN_SDK__`, registering the page component with `window.__HERMES_PLUGINS__.register(name, Component)`.
  Evidence: Inspected `/home/filepang/.hermes/plugins/memory-wiki/dashboard/manifest.json`, `dist/index.js`, and `/home/filepang/.hermes/plugins/whiteboard/dashboard/plugin_api.py`.

- Observation: `WaltzPluginRuntime` stores `waltz.db` under `ctx.state.data_dir` (for example, `$HERMES_HOME/plugin-data/agent-plugin-hermes-waltz-<hash>/waltz.db`), whereas `dashboard/plugin_api.py` runs inside the dashboard web server without receiving `ctx`.
  Evidence: Live gateway created `/home/filepang/.hermes/plugin-data/agent-plugin-hermes-waltz-23f35c25/waltz.db`. To guarantee both the gateway runtime and `dashboard/plugin_api.py` always open the exact same SQLite database without hardcoding a hash, `WaltzPluginRuntime` should record the active DB path (or use a deterministic `$HERMES_HOME/plugin-data/hermes-waltz/waltz.db` / pointer file, with automatic fallback to scanning `agent-plugin-hermes-waltz-*/waltz.db`).

## Decision Log

- Decision: Author `dashboard/dist/index.js` directly in clean vanilla ES/IIFE JavaScript using `window.__HERMES_PLUGIN_SDK__.React.createElement` (no Node/npm/esbuild build pipeline required).
  Rationale: Keeps `hermes-waltz` zero-dependency and trivially auditable for open-source contributors while still rendering with Hermes Dashboard's native React + shadcn-style SDK components.
  Date/Author: 2026-12-14 / HatsuneMiku3939 & Miku

- Decision: Persist all route edits (sources, poll interval, daily brief time, timezone, delete) and timer cancellations into SQLite `waltz.db` rather than mutating `~/.hermes/config.yaml` from the web API.
  Rationale: SQLite is already the single source of truth (`SSOT`) for Waltz routes and timers, supports atomic WAL updates, and allows the live `waltz-scheduler` to pick up edits on the next 30-second tick without risking `config.yaml` corruption or requiring a gateway restart.
  Date/Author: 2026-12-14 / HatsuneMiku3939 & Miku

## Outcomes & Retrospective

All three milestones are complete and verified:

- **Milestone 1:** Added atomic `delete_route` and `cancel_timer` methods to `WaltzStore`, added `waltz/hermes_adapter/db_path.py` for deterministic active `waltz.db` discovery, wired live source reconciliation in `WaltzPluginRuntime` so SQLite route edits take effect on the next scheduler tick without a gateway restart, and declared `config_schema` (`tick_interval_sec`, `default_poll_interval_sec`, `default_timezone`) in `plugin.yaml`.
- **Milestone 2:** Implemented `dashboard/manifest.json` and the FastAPI backend in `dashboard/plugin_api.py` (`GET /overview`, `PUT/DELETE /routes/{route_id}`, `POST /routes/{route_id}/timers`, `DELETE /routes/{route_id}/timers/{timer_id}`) with strict input validation and offline unit test coverage in `tests/test_dashboard_api.py`.
- **Milestone 3:** Implemented the zero-build vanilla JS Dashboard frontend (`dashboard/dist/index.js`) using `window.__HERMES_PLUGIN_SDK__` and `window.__HERMES_PLUGINS__.register`, added `node --check dashboard/dist/index.js` to `.github/workflows/ci.yml`, bumped the release version to `0.2.0`, and updated `README.md`.

### Retrospective

Keeping `dashboard/dist/index.js` as clean zero-build vanilla JS with `React.createElement` avoided introducing Node build tooling into the plugin while matching Hermes Dashboard's native React + shadcn-style component SDK. Persisting all Dashboard mutations directly to SQLite `waltz.db` kept SQLite as the single source of truth and enabled live reload on the next scheduler tick without touching `config.yaml`.

## Context and Orientation

Current repository state (`master@197fceb`, `v0.1.1`):

- `waltz/kernel/store.py`: SQLite SSOT (`routes`, `inbox_events`, `timers`, `outbox`, `runs`). Currently supports `upsert_route`, `get_route`, `list_routes`, `add_timer`, `list_timers`, `complete_timers`, and `route_status`, but does not yet have `delete_route` or `cancel_timer`.
- `waltz/hermes_adapter/plugin.py`: `WaltzPluginRuntime` initializes `self.store` at `Path(ctx.state.data_dir) / "waltz.db"` and wires route sources at startup or on `waltz_bind`. If the Dashboard API edits a route's `sources_json` in SQLite while the gateway is running, `WaltzPluginRuntime.run_scheduler_tick_sync` must reconcile the route's live `SourceAdapter` list with `route.sources` in SQLite so edits take effect immediately without a restart.
- `plugin.yaml`: Currently declares `name`, `version: "0.1.1"`, `provides_tools`, and `skills`, without `config_schema`.
- `.github/workflows/ci.yml`: Runs Ruff, `waltz/kernel/` AST boundary check, `pytest` across Python 3.11–3.13, and `plugin.yaml` sanity.

## Plan of Work

### Milestone 1: Kernel Store Mutations, Dynamic Source Reload & `config_schema`

In `waltz/kernel/store.py`, add two atomic, route-scoped methods:

- `delete_route(self, route_id: str) -> bool`: Deletes the route from `routes` (along with its `inbox_events`, `timers`, `outbox`, and `runs` rows) and returns `True` if a route existed.
- `cancel_timer(self, route_id: str, timer_id: str, cancelled_at: str) -> bool`: Marks a `pending` timer as `status = 'cancelled'` with `completed_at = cancelled_at` and returns `True` if updated.

In `waltz/hermes_adapter/plugin.py`:

- Write a small pointer file `$HERMES_HOME/plugin-data/hermes-waltz-db-path.txt` (or resolve via a shared helper `waltz/hermes_adapter/db_path.py`) recording `str(self.db_path)` on startup so `dashboard/plugin_api.py` always locates the exact live `waltz.db` across profiles.
- Before executing a scheduled wake in `run_scheduler_tick_sync`, compare the route's persisted `route.sources` in SQLite against currently registered source names for that route; if they differ, rebuild the route's `SourceAdapter` list via `self._configure_route_sources(route_id, list(route.sources))` so Dashboard edits take effect on the very next tick without restarting Hermes.
- Read optional defaults (`default_timezone`, `default_poll_interval_sec`) from `ctx.get_config(...)`.

In `plugin.yaml`, add a valid `config_schema` mapping declaring `tick_interval_sec` (`float`, default `30.0`), `default_poll_interval_sec` (`int`, default `600`), and `default_timezone` (`str`, default `"UTC"`). Verify `hermes plugins validate .` reports `✓ config schema`.

Add unit tests in `tests/test_kernel_store.py` and `tests/test_hermes_adapter.py` covering `delete_route`, `cancel_timer`, DB path resolution, and live source refresh after an external SQLite update.

### Milestone 2: Dashboard FastAPI Backend (`dashboard/manifest.json`, `dashboard/plugin_api.py`)

Create `dashboard/manifest.json` declaring the `Waltz` tab (`/hermes-waltz`, `icon: "Music"`, `entry: "dist/index.js"`, `api: "plugin_api.py"`).

Create `dashboard/plugin_api.py` exposing a FastAPI `router = APIRouter()` mounted at `/api/plugins/hermes-waltz/` with these endpoints (read-only + safe SQLite config edits; never exposes secrets or raw email bodies):

- `GET /overview`: Returns `{db_path, available_sources, routes: [...]}` where each route includes `route` metadata (`route_id`, `session_key`, `sources`, `poll_interval_sec`, `daily_brief_time`, `timezone`, `seeded_at`, `last_daily_brief_date`), `active_timers`, `recent_runs` (latest 10), `source_errors`, and `tracked_events_count`.
- `PUT /routes/{route_id}`: Validates and updates `sources` (subset of available source types or valid spec dicts), `poll_interval_sec` (`>= 0`), `daily_brief_time` (`null` or valid `HH:MM`), and `timezone` (valid IANA `ZoneInfo` name) in `WaltzStore`. Returns `{ok: true, route: ...}` or HTTP 400 with a clear error message.
- `DELETE /routes/{route_id}`: Deletes the route and its state via `store.delete_route(route_id)`.
- `POST /routes/{route_id}/timers`: Creates a 1-shot follow-up timer (`title`, `due_at` or `delay_minutes`) in `WaltzStore`.
- `DELETE /routes/{route_id}/timers/{timer_id}`: Cancels a pending timer via `store.cancel_timer(...)`.

Create `tests/test_dashboard_api.py` testing every endpoint (validation errors for bad `HH:MM`, invalid timezone, unknown route, happy-path route update, timer creation/cancellation, route deletion) using FastAPI's `TestClient` or direct handler calls so tests pass cleanly even when `fastapi` is absent in minimal offline environments.

### Milestone 3: Zero-Build Dashboard Frontend (`dashboard/dist/index.js`), CI & Live Verification

Create `dashboard/dist/index.js` using `window.__HERMES_PLUGIN_SDK__` (`React`, `hooks`, `components`: `Card`, `CardHeader`, `CardTitle`, `CardContent`, `Badge`, `Button`, `Input`) and `window.__HERMES_PLUGINS__.register("hermes-waltz", WaltzDashboardPage)`:

- Displays a clean overview header with Refresh button and active DB status badge.
- Renders a card per bound route (`personal`, `work`, etc.) showing:
  - Bound `session_key` (read-only), `seeded_at`, `tracked_events_count`, and source error badges if any.
  - Interactive settings editor: checkboxes for available Inbox sources (`googlecalendar`, `gmail`, `weather`), numeric input for `poll_interval_sec`, text input for `daily_brief_time` (`HH:MM`), text input for `timezone` (e.g. `Asia/Tokyo`), **Save** button (`PUT /routes/{route_id}`), and **Delete Route** confirmation button (`DELETE /routes/{route_id}`).
  - Active 1-shot follow-up timers list with **Add Follow-up** form (`POST /routes/{route_id}/timers`) and per-timer **Cancel** button (`DELETE /routes/{route_id}/timers/{timer_id}`).
  - Recent runs table/list (`trigger`, `decision`, `changed_events`, `due_timers`, `finished_at`).
- Shows a friendly empty state when no routes are bound yet, explaining the one-time `waltz_bind` onboarding command.

Update `.github/workflows/ci.yml` to run `node --check dashboard/dist/index.js` when present. Bump `plugin.yaml`, `pyproject.toml`, and `dashboard/manifest.json` to `0.2.0`, update `README.md` with Dashboard UI usage, run `hermes plugins validate .` + `hermes plugins doctor`, and move this plan to `docs/exec-plans/completed/2026-12-dashboard-settings-ui.md`.

## Concrete Steps

Create a dedicated task worktree per milestone under `/home/filepang/workspaces/39claw/kb/worktrees/hermes-waltz/<task>` and run:

    python3 -m py_compile $(find waltz tests dashboard -name '*.py' 2>/dev/null) __init__.py
    PYTHONPATH=. python3 -m unittest discover -s tests -p "test_*.py" -v
    node --check dashboard/dist/index.js
    hermes plugins validate .

## Validation and Acceptance

1. `hermes plugins validate .` passes with `✓ config schema` and `✓ loadable`.
2. `hermes plugins config hermes-waltz` recognizes `tick_interval_sec`, `default_poll_interval_sec`, and `default_timezone`.
3. `GET /api/plugins/hermes-waltz/overview` returns live routes, timers, and recent runs from `waltz.db`; `PUT /api/plugins/hermes-waltz/routes/{route_id}` persists edited sources, poll interval, daily brief time, and timezone, and rejects invalid `HH:MM` or invalid IANA timezone with HTTP 400.
4. Editing a route's sources in SQLite via the Dashboard API is picked up by `WaltzPluginRuntime` on the next scheduler tick without restarting `hermes-gateway.service`.
5. Opening the `Waltz` tab in Hermes Dashboard renders without console errors and supports viewing/editing routes and cancelling/adding follow-up timers.
6. All GitHub Actions CI checks (`lint`, `python-tests` 3.11/3.12/3.13, `manifest`, and JS syntax check) pass green.

## Idempotence and Recovery

All Dashboard API route edits are idempotent `PUT` operations validated before writing to SQLite WAL. Cancelling an already-completed or missing timer returns `cancelled: false` cleanly without error. If `dashboard/dist/index.js` fails to render, the core `waltz-scheduler` and chat tools (`waltz_bind`, `waltz_status`, `waltz_followup`, `waltz_wake_now`) remain completely unaffected.

## Artifacts and Notes

Dashboard manifest shape (`dashboard/manifest.json`):

    {
      "name": "hermes-waltz",
      "label": "Waltz",
      "description": "View and edit Hermes Waltz routes, Inbox sources, follow-up timers, and recent wake runs",
      "icon": "Music",
      "version": "0.2.0",
      "tab": {
        "path": "/hermes-waltz",
        "position": "after:sessions"
      },
      "entry": "dist/index.js",
      "api": "plugin_api.py"
    }

## Interfaces and Dependencies

`waltz/kernel/` continues to use Python 3.11+ standard library only (zero FastAPI, zero `hermes_cli`/`gateway`). `dashboard/plugin_api.py` uses FastAPI (already installed in Hermes's Python environment) for `APIRouter`, while `tests/test_dashboard_api.py` tests core handler functions directly (and via `TestClient` when `fastapi` is installed). `dashboard/dist/index.js` uses only `window.__HERMES_PLUGIN_SDK__` and `window.__HERMES_PLUGINS__.register`.
