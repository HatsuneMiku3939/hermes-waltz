# 013 — Zero-LLM Deterministic Health Check (`waltz_health`)

> **Status**: Implemented (v0.19.0)  
> **Related PRD**: [`docs/prd/002-settings-ui.md`](../prd/002-settings-ui.md)  
> **Related Designs**: [`000-principles.md`](000-principles.md), [`001-architecture.md`](001-architecture.md), [`005-unreachable-channel-and-rebind.md`](005-unreachable-channel-and-rebind.md)

## 1. Context & Goal

Waltz already tracks `delivery_health` (unreachable channel warnings) and per-run `source_errors`, but has no single deterministic diagnostic surface that checks all operational invariants at once. Silent failures—such as a stalled scheduler loop, a missing `workspace_dir` causing `full` triage failures, a growing `pending` outbox queue, repeated `TRIAGE_ERROR` loops, or a source failing consecutively—can go unnoticed until the operator manually inspects Run Traces.

This design adds a **zero-LLM, zero-subprocess deterministic health check** with:

1. A dedicated read-only chat tool **`waltz_health`** returning structured per-route checks.
2. A compact **`health` summary** embedded in **`waltz_status`** and `GET /overview` for at-a-glance status.
3. A **Desktop / Webapp UI health badge** on each route card header with expandable check details.
4. **One-shot transition alerting** (healthy → degraded/unhealthy, or active alert-set change) to catch silent failures without nagging on every tick.

---

## 2. Diagnostic Checks & Thresholds

All checks run deterministically over SQLite state + runtime heartbeat metadata + local `workspace_dir` existence check. Zero model calls, zero external connector/MCP calls.

### Status Rollup

Each check reports `status: "ok" | "warning" | "error"` with a stable `code`, human-readable `message`, and structured `details`. Route overall status is the worst check status (`error` > `warning` > `ok`, mapped to `"unhealthy"` / `"degraded"` / `"healthy"`).

### Check Catalog (Concrete Failure Signals Only)

To avoid false positives on legitimately quiet sources (e.g., narrow Gmail or Linear queries that often return 0 items), "sustained zero items returned" is intentionally **excluded** from v0.19.0.

| Check Code | Trigger Condition | Severity | Data Source |
| --- | --- | --- | --- |
| `SCHEDULER_STALLED` | **With runtime heartbeat (`last_tick_at` provided)**: not paused/ESTOP and `now - last_tick_at > max(3 * tick_interval_sec, 300s)`. **Fallback without runtime heartbeat** (e.g., standalone Dashboard process): `poll_interval_sec > 0`, route is already seeded (`seeded_at` is set and older than `max(3 * poll_interval_sec, 900s)`), route is NOT currently inside active `quiet_hours`, and the latest poll run (`trigger != "outbox_retry"`) is older than `max(3 * poll_interval_sec, 900s)`. | `error` | Runtime scheduler heartbeat + `runs.started_at` |
| `WORKSPACE_DIR_MISSING` | `triage_enabled == true`, `triage_mode == "full"`, `workspace_dir` is non-empty, and `not Path(workspace_dir).is_dir()`. | `error` | `RouteConfig.settings` + local filesystem `is_dir()` |
| `DELIVERY_UNREACHABLE` | Existing `delivery_health.warning == true` (`consecutive_delivery_failures >= 3` or `expired_outbox_since_last_delivery >= 1`). | `error` | `routes` delivery health columns |
| `OUTBOX_BACKLOG` | `pending` outbox rows `>= 3` OR oldest `pending` outbox row age `>= 30 min`. Reported independently even when `DELIVERY_UNREACHABLE` is also active so backlog size remains visible. | `warning` | `outbox` table (`status = 'pending'`) |
| `TRIAGE_ERROR_LOOP` | The last `3` consecutive runs where triage actually ran (`trace.triage.ran == true`) all ended with `decision == "TRIAGE_ERROR"`. | `error` | Recent `runs` (`decision`, `trace_json`) |
| `SOURCE_CONSECUTIVE_ERRORS` | For any currently enabled built-in or custom source: `source_state.last_error_at` is newer than `last_ok_at` (or `last_ok_at` is null) AND the last `3` consecutive polling runs that polled that source (`source in trace.sources_polled`, excluding `outbox_retry`) recorded a `source_errors` entry for it. | `warning` (`error` if all enabled sources are failing) | `source_state` + recent `runs.source_errors_json` & `trace.sources_polled` |

### Heartbeat & Paused/ESTOP Semantics

- In `waltz/hermes_adapter/scheduler_runner.py`, `last_tick_at` MUST be updated on **every active scheduler tick before the `if not tasks: return []` early return**, so idle ticks (when no route poll/timer is due) never trigger false `SCHEDULER_STALLED` alerts.
- When the Hermes gateway is paused/ESTOP, `SCHEDULER_STALLED` reports `status: "ok"` with `details.paused = true` rather than a false alarm.

---

## 3. One-Shot Transition Alerting (No Repeated Nagging)

### State Persistence (Minimal Additive Schema)

Add two nullable columns to `routes` via `_migrate_schema()` in `waltz/kernel/store/schema.py`:

- `last_health_alert_fingerprint TEXT` — canonical sorted JSON string of active degraded/unhealthy check codes + affected sources (for example, `["SOURCE_CONSECUTIVE_ERRORS:gmail", "WORKSPACE_DIR_MISSING"]`), or `NULL` when healthy.
- `last_health_alert_at TEXT` — UTC ISO-8601 timestamp of the last transition alert.

### Transition & Delivery Rules

Evaluated on every active scheduler tick (after updating `last_tick_at` and running any due route tasks, zero LLM cost):

1. Compute current `alert_fingerprint` from all checks whose `status in ("warning", "error")`, **excluding `DELIVERY_UNREACHABLE`** (when the channel itself is unreachable, injecting another message to the dead channel would fail; unreachable channels are surfaced via the Webapp UI banner and `waltz_status` / `waltz_health`).
2. **Healthy (`alert_fingerprint is None`)**:
   - If `last_health_alert_fingerprint` was non-null, clear it to `NULL` so a future regression can alert again. Do not send a noisy recovery message.
3. **Degraded / Unhealthy (`alert_fingerprint` non-empty)**:
   - If `alert_fingerprint == last_health_alert_fingerprint`: **skip** (already alerted for this exact alert set).
   - If route is currently inside active `quiet_hours`: **defer** until quiet hours end (health alerts always respect `quiet_hours`; the Webapp UI badge remains live immediately).
   - Otherwise (healthy → degraded/unhealthy, or active alert set changed):
     - Deliver a compact, **pointer-only** deterministic message directly via `delivery_adapter.deliver()` (bypassing `outbox` so health alerts never inflate `OUTBOX_BACKLOG`):
       - Contains only `route_id`, `status`, and failing check codes (`[hermes-waltz] route=<id> trigger=health_alert status=<status> codes=<...> — Call waltz_health(route_id="<id>") for details.`). Never embeds raw `source_errors` or external text, preserving `[SEC-001]`.
     - If delivery succeeds: update `last_health_alert_fingerprint` and `last_health_alert_at`.
     - If delivery fails: increment the route's `consecutive_delivery_failures` (recording `last_delivery_error_at` / `last_delivery_error`) without updating `last_health_alert_fingerprint`. Once failures reach the `DELIVERY_UNREACHABLE` threshold (`>= 3`), `DELIVERY_UNREACHABLE` activates and stops further channel alert attempts until the operator re-binds the route, preventing infinite tick-by-tick retry storms.

---

## 4. Interfaces

### 4.1 Pure Kernel Evaluator (`waltz/kernel/health.py`)

Zero imports from `waltz.sources`, `waltz.hermes_adapter`, `hermes_cli`, or `gateway`:

- `evaluate_route_health(store: WaltzStore, route: RouteConfig, *, now: datetime, last_tick_at: datetime | None = None, tick_interval_sec: int = 60, paused: bool = False, dir_exists: Callable[[str], bool] | None = None) -> RouteHealthReport`
- `RouteHealthReport.to_dict()` returns:
  - `route_id`: `str`
  - `status`: `"healthy" | "degraded" | "unhealthy"`
  - `summary`: compact one-line string (e.g., `"All 6 checks passing"` or `"1 error, 1 warning: WORKSPACE_DIR_MISSING, SOURCE_CONSECUTIVE_ERRORS"`)
  - `alert_fingerprint`: `str | None`
  - `checked_at`: UTC ISO string
  - `checks`: list of `{code, status, message, details}`
- `RouteHealthReport.to_summary_dict()` returns `{status, summary, error_count, warning_count, failing_codes}` for `waltz_status` and compact card headers.

### 4.2 Chat Tools (`waltz/hermes_adapter/`)

1. **New tool `waltz_health(route_id?: str)`**:
   - Read-only, zero-LLM, zero-subprocess, profile-scoped via `self._profile_scope_cm()`.
   - Matches `waltz_status`: omitting `route_id` checks all bound routes in the active profile; supplying `route_id` checks that single route.
   - Tool description includes `"Never call during Full Triage background runs."` matching `waltz_list_inbox` / `waltz_preview_triage`.
   - Registered in `plugin.yaml` (`provides_tools`), `waltz/hermes_adapter/tool_schemas.py`, and `waltz/hermes_adapter/tools.py`.
2. **`waltz_status` extension**:
   - Embeds `health: report.to_summary_dict()` on each route entry so routine status checks immediately reveal degraded routes without an extra tool call.

### 4.3 Dashboard API & Desktop UI

- **`GET /overview`**: Includes `health` (full `RouteHealthReport.to_dict()`) on each route object, so the Webapp loads route health with zero extra round-trips.
- **`GET /routes/{route_id}/health`**: Dedicated endpoint for on-demand refresh.
- **Desktop UI (`desktop/src/`)**:
  - Route card header displays a clickable health pill: `Healthy` (muted/green), `Degraded (N)` (amber), or `Unhealthy (N)` (red).
  - Clicking the pill expands a compact inline diagnostics drawer listing each check's status, message, and key details (with a `Refresh` button calling `GET /routes/{route_id}/health`).

---

## 5. Security & Isolation Boundaries

| Boundary | Control Type | Enforcement |
| --- | --- | --- |
| **Zero LLM & zero external calls** | **Hard Control** | `waltz/kernel/health.py` reads only local SQLite tables, in-memory scheduler heartbeat, and `Path.is_dir()`. |
| **Read-only tool surface** | **Hard Control** | `waltz_health` never mutates SQLite, never triggers polls, and never calls `ctx.inject_message`. |
| **Untrusted data & redacted errors (`[SEC-001]`)** | **Hard Control** | Transition alert pointers contain only route ID, status, and check codes—never raw external error text. Diagnostic messages reuse redacted SQLite error fields and never read `.env`. |
| **No alert or retry storms** | **Hard Control** | `last_health_alert_fingerprint` deduplicates identical alert sets across ticks/restarts; `quiet_hours` defers alerts; failed deliveries increment `consecutive_delivery_failures` so dead channels trip `DELIVERY_UNREACHABLE` and stop retrying. |

---

## 6. Planned Verification & Acceptance Criteria

- **L1 Kernel (`tests/waltz/kernel/test_health.py`)**: Unit tests for all 6 checks (healthy, warning, error boundaries), paused/ESTOP and `quiet_hours`/unseeded fallback suppression of `SCHEDULER_STALLED`, `outbox_retry` exclusion in `SOURCE_CONSECUTIVE_ERRORS`, `trace.triage.ran == true` filtering in `TRIAGE_ERROR_LOOP`, `alert_fingerprint` transition deduplication, and import-graph purity check.
- **L1 Adapter (`tests/waltz/hermes_adapter/test_tools.py`, `test_tool_schemas.py`, `test_plugin.py`, `test_scheduler_runner.py`)**: `waltz_health` registration, profile scoping, read-only behavior, `waltz_status` embedded `health` summary, idle-tick `last_tick_at` update before early return, pointer-only transition alert delivery, and delivery-failure counter escalation.
- **L1 Dashboard & Desktop UI (`tests/dashboard/test_plugin_api.py`, `desktop/tests/**/*.test.mjs`)**: `GET /overview` health payload, `GET /routes/{route_id}/health`, header badge rendering and expandable diagnostic drawer.
- **L2 Lifecycle (`compat/test_01_plugin_lifecycle.py`, `plugin.yaml`)**: Update `provides_tools` and registered tool count check, verify `hermes plugins validate` passes cleanly.
