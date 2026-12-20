# 005 - Unreachable Channel Warnings and Clean Route Re-binding

## Purpose & Problem Statement

A Waltz route delivers proactive wakes to a bound chat identified by `session_key` through `DeliveryAdapter.deliver` (`ctx.inject_message`). Over time, that channel or chat can be deleted, archived, retired, or revoked on any platform (Discord, Telegram, Slack, IRC, or the Hermes Webapp and mobile apps).

Today, failed deliveries retry in the durable `outbox` with exponential backoff and expire after `OUTBOX_MAX_ATTEMPTS` (8) or `OUTBOX_DEFAULT_TTL_SEC` (6 hours), recording `DELIVERY_FAILED` and `OUTBOX_EXPIRED` runs. Operators still face three gaps:

- Neither `waltz_status` nor the Settings UI surfaces a clear per-route warning when a bound channel stops accepting deliveries.
- Calling `waltz_bind` from a new chat for an existing `route_id` has configuration-preservation bugs: static `route_defaults` override existing SQLite route settings, `ctx.session_cwd()` overwrites an existing `workspace_dir`, and `seed` defaults to `True`, which overwrites `seeded_at` and can swallow missed alerts.
- While a route's channel is unreachable at `daily_brief_time`, `last_daily_brief_date` never advances, causing `WaltzScheduler.is_daily_brief_due` to fire on every scheduler tick for the rest of the day and poll all sources repeatedly.

This design for [issue #99](https://github.com/HatsuneMiku3939/hermes-waltz/issues/99) defines per-route delivery health tracking, lossless chat-initiated route re-binding through `waltz_bind`, daily-brief retry loop protection, and Settings UI warning banners.

---

## Scope & Non-Goals

### In Scope

- Durable per-route delivery health state stored on the `routes` SQLite table via additive `ALTER TABLE` migration, updated atomically inside existing outbox transitions.
- A canonical `delivery_health` object returned by `WaltzStore.route_status(route_id)` and shared by both `waltz_status` and `GET /api/plugins/hermes-waltz/overview`.
- Guarding `WaltzScheduler.is_daily_brief_due` against repeated polling while today's `daily_brief` outbox row is already `pending` or `expired`.
- Re-fetching the route before Stage 4/5 delivery in `WaltzKernel._run_wake` so an in-flight wake does not deliver to a stale `session_key` after a concurrent re-bind or route deletion.
- Lossless route re-binding in `WaltzStore`, `WaltzKernel`, and `waltz_bind` (preserving `sources`, `source_configs`, `custom_sources`, `triage_rules`, `auto_actions`, schedule settings, `workspace_dir`, `inbox_events`, `source_state`, `seeded_at`, `last_daily_brief_date`, and active timers), with an optional `must_exist` guard and dynamic `seed` default.
- Prompt-injection boundary hardening preventing delegated wake subagents (`ctx.in_delegated_child()`) and Full Triage runs from calling `waltz_bind`.
- Settings UI per-route unreachable-channel warning banner, post-rebind verification state, and one-click copyable chat re-bind prompt in `desktop/src/components/RouteCard.mjs`.

### Out of Scope

- **Client-specific chat creation or pinning**: Waltz stays channel-agnostic and does not call client-specific session creation or sidebar pinning APIs.
- **Manual `session_key` editing in Settings UI or REST API**: `session_key` remains read-only in the Webapp, and no `POST /routes/{route_id}/rebind` endpoint is added. See [Security and Hermes Runtime Boundaries](#security-and-hermes-runtime-boundaries) for why chat-initiated `waltz_bind` is required.
- **An eighth `waltz_rebind` tool**: Re-binding reuses `waltz_bind` with `must_exist: true` and lossless existing-route defaults to keep tool schema overhead low and match natural model tool selection.
- **Changes to `DeliveryAdapter` Protocol**: `DeliveryAdapter.deliver(session_key, content) -> bool` remains unchanged.

---

## Delivery Health State Model (`waltz/kernel/`)

### SQLite Schema Migration (`waltz/kernel/store/schema.py`)

Store delivery health directly on `routes` rather than scanning `runs` or `outbox`. `WaltzStore.prune_history` deletes aged `runs` and terminal `outbox` rows, whereas `routes` persists for the lifetime of the route and matches the existing `source_state` pattern (`last_ok_at`, `last_error_at`, `last_error`).

Add six columns to `routes` in `_SCHEMA_SQL` and `_migrate_schema()`:

```sql
consecutive_delivery_failures INTEGER NOT NULL DEFAULT 0
expired_outbox_since_last_delivery INTEGER NOT NULL DEFAULT 0
last_delivery_ok_at TEXT
last_delivery_error_at TEXT
last_delivery_error TEXT NOT NULL DEFAULT ''
rebound_at TEXT
```

Keep `RouteConfig` (`waltz/kernel/models.py`) purely declarative. Do not add these operational columns to `RouteConfig`; expose them through `get_route_meta()` and `route_status()` just like `seeded_at`, `last_daily_brief_date`, and `pending_manual_wake`.

### Atomic Transitions (`waltz/kernel/store/outbox.py`)

Update the route health columns inside the same SQLite transaction (`with self._lock, self._conn:`) as each outbox transition so delivery state and route health never drift:

1. **Delivery succeeds (`mark_outbox_sent` and legacy `commit_delivery`)**:
   - Call a shared internal helper `_record_route_delivery_ok_locked(route_id, now_iso)`:
     - `consecutive_delivery_failures = 0`
     - `expired_outbox_since_last_delivery = 0`
     - `last_delivery_ok_at = now_iso`
     - `last_delivery_error = ''`
     - `rebound_at = NULL`
   - Any active unreachable-channel warning clears automatically.
2. **Delivery attempt fails (`mark_outbox_retry`)**:
   - Increment `consecutive_delivery_failures = consecutive_delivery_failures + 1`.
   - Set `last_delivery_error_at = now_iso` and `last_delivery_error = last_error`.
   - When `exhausted=True` (attempts reached `OUTBOX_MAX_ATTEMPTS` or `next_retry_dt >= expires_dt`, transitioning the outbox row directly to `expired` without passing through `expire_stale_outbox`), also increment `expired_outbox_since_last_delivery = expired_outbox_since_last_delivery + 1`.
3. **Outbox TTL expires (`expire_stale_outbox`)**:
   - For each row that transitions from `pending` to `expired` (`cursor.rowcount > 0`):
     - Increment `expired_outbox_since_last_delivery = expired_outbox_since_last_delivery + 1`.
     - Set `last_delivery_error_at = now_iso`.
     - Set `last_delivery_error` to `record.last_error or "Outbox delivery expired before reaching bound channel"`.

### Status Evaluation and `route_status` Contract (`waltz/kernel/store/runs.py`)

Define `DELIVERY_UNREACHABLE_FAILURE_THRESHOLD = 3` in `waltz/kernel/models.py`.

Compute `delivery_health` in a single store helper called by `route_status(route_id)`:

| Condition | `status` | `warning` |
| --- | --- | --- |
| `consecutive_delivery_failures >= 3` or `expired_outbox_since_last_delivery >= 1` | `"unreachable"` | `true` |
| `1 <= consecutive_delivery_failures < 3` and `expired_outbox_since_last_delivery == 0` | `"degraded"` | `false` |
| `consecutive_delivery_failures == 0` and `expired_outbox_since_last_delivery == 0` | `"healthy"` | `false` |

Two failed attempts remain `"degraded"` to avoid false alarms during brief gateway restarts. Three consecutive failed attempts span at least 3 minutes of exponential backoff (60s + 120s), and any expired outbox row triggers `"unreachable"` immediately.

Compute `awaiting_verification: bool` as `True` when `warning` is `True`, `rebound_at` is set, and either `last_delivery_error_at` is `None` or `parse_utc_timestamp(rebound_at) >= parse_utc_timestamp(last_delivery_error_at)`. This lets both `waltz_status` and `RouteCard` distinguish an unaddressed dead channel from a route that was just re-bound and is waiting for its first successful delivery on the new channel.

Returned `delivery_health` shape inside `store.route_status(route_id)`:

```json
{
  "status": "unreachable",
  "warning": true,
  "awaiting_verification": false,
  "consecutive_failures": 3,
  "expired_outbox_count": 1,
  "pending_outbox_count": 1,
  "last_ok_at": "2026-12-19T08:00:00+00:00",
  "last_error_at": "2026-12-20T09:55:00+00:00",
  "last_error": "Delivery adapter returned False",
  "rebound_at": null,
  "warning_message": "Deliveries to the bound channel for route 'personal' have repeatedly failed or expired. The channel may have been deleted, archived, or become unreachable.",
  "rebind_hint": "Open a target chat and ask Hermes to run waltz_bind(route_id='personal', must_exist=true)."
}
```

When `awaiting_verification` is `true`, `warning_message` switches to explain that the route was re-bound and the warning will clear automatically once the next delivery succeeds (with a note that the operator can trigger a manual wake to verify immediately). When `warning` is `false`, `warning_message` and `rebind_hint` are `null`.

---

## Daily-Brief Hot-Loop Guard and In-Flight Concurrency

### Guarding `is_daily_brief_due` (`waltz/kernel/scheduler.py`)

`last_daily_brief_date` updates only when `mark_outbox_sent` succeeds. If the bound channel is unreachable when `daily_brief_time` passes, `enqueue_outbox` stores today's brief as `pending`, delivery fails, and `last_daily_brief_date` stays on the prior day. Without a guard, `is_daily_brief_due` returns `True` on every 30-second tick for the rest of the day, taking top priority in `due_wakes` and polling all sources continuously.

Add a lightweight store helper `has_daily_brief_outbox_for_date(route_id, local_date, *, since_iso=None) -> bool` that inspects `outbox` rows for `route_id`:

- Return `True` if any `pending` row has `payload_data.get("daily_brief_date") == local_date`.
- Return `True` if any `expired` row has `payload_data.get("daily_brief_date") == local_date` and (`since_iso` is `None` or the row's `updated_at` is newer than or equal to `since_iso`).

In `WaltzScheduler.is_daily_brief_due`, pass `since_iso=meta.get("rebound_at")`. While today's brief is `pending` in outbox backoff (or already `expired` on the same dead channel), `is_daily_brief_due` returns `False`, allowing `due_wakes` to fall through to `has_due_outbox` (exponential backoff) and normal `is_poll_due` (`poll_interval_sec`). Once the operator re-binds the route (`rebound_at` is newer than the expired row), a missed expired daily brief can fire again on the new channel.

### In-Flight Wake Re-read (`waltz/kernel/engine.py`)

`WaltzKernel._run_wake` loads `route = self._store.get_route(route_id)` at Stage 1, then runs source polling and triage (Full Triage can run for 300 to 1800 seconds). If a re-bind or route deletion occurs during Stage 2 or Stage 3, Stage 5 would deliver to the stale `route.session_key` and poison the newly re-bound route's failure counter.

Re-fetch `latest_route = self._store.get_route(route_id)` immediately before Stage 4/5 synthesis and delivery. If `latest_route is None`, abort the wake cleanly without enqueuing or recording a failure; otherwise use `latest_route` for synthesis and delivery.

---

## Lossless Route Re-binding (`waltz/kernel/` and `waltz/hermes_adapter/`)

### Kernel and Store Re-binding Path

Add `WaltzStore.reset_pending_outbox_for_rebind(route_id, now_iso)` and `WaltzStore.record_route_rebind(route_id, session_key, now_iso)` (or fold the atomic update into `WaltzStore.rebind_route` / `upsert_route` transition):

When `WaltzKernel.bind_route(config, *, seed=True)` runs for an existing route:

1. Acquire `self._get_route_lock(config.route_id)` with a bounded timeout (10 seconds). If the lock is busy (for example, a long Full Triage is in progress), still persist the route update to SQLite so Stage 4/5 picks up the new `session_key` when triage finishes, and skip immediate outbox draining.
2. When the lock is acquired and the route already exists:
   - Run `self._store.expire_stale_outbox(config.route_id, now_dt, now_iso)` first so already-past-TTL rows expire before `rebound_at` is stamped.
   - Persist the updated route via `upsert_route`.
   - If `config.session_key != existing.session_key`, stamp `routes.rebound_at = now_iso`. Keep `consecutive_delivery_failures` and `expired_outbox_since_last_delivery` intact so the warning clears only after an actual delivery succeeds on the new channel.
   - Reset `next_retry_at = NULL` and `attempts = 0` on remaining `status = 'pending'` outbox rows for `route_id` (keeping `expires_at` intact). Apply this reset even when re-binding to the same `session_key` so reopening or resuming a retired local session recovers immediately without waiting up to `OUTBOX_MAX_BACKOFF_SEC` (30 minutes).
   - When `seed=False`, immediately call `self._drain_pending_outbox_locked(config, now_dt, ignore_backoff=True)` so any pending alerts deliver to the new channel right away and clear the warning automatically.

`inbox_events`, `timers`, `source_state`, `routes.seeded_at`, and `routes.last_daily_brief_date` remain untouched when `seed=False`.

### `waltz_bind` Tool Contract (`waltz/hermes_adapter/tools.py`)

Reuse `waltz_bind` instead of adding an eighth tool:

1. **Optional `must_exist` parameter**: Add `"must_exist": {"type": "boolean", "default": false}` to `_WALTZ_BIND_SCHEMA`. When `must_exist` is `True` and `existing is None`, fail closed with `error: "UNKNOWN_ROUTE"` and include `available_routes` in the JSON response so a typo never creates a phantom route.
2. **Existing-route precedence**: When `existing is not None`, resolve `sources`, `poll_interval_sec`, `daily_brief_time`, and `timezone` with precedence `explicit args > existing > route_defaults > plugin defaults`.
3. **Preserve `workspace_dir`**: When `existing is not None` and `"workspace_dir"` is omitted from `args`, preserve non-empty `existing.settings["workspace_dir"]` instead of overwriting it with `ctx.session_cwd()`.
4. **Dynamic `seed` default**: Remove the hardcoded `"default": True` from `"seed"` in `_WALTZ_BIND_SCHEMA`. In `handle_bind`, default `seed` to `existing is None` when `"seed"` is not present in `args`. Re-binding an existing route never forces a fresh baseline seed unless the caller explicitly passes `seed: true`.
5. **Safe source sync on re-bind**: When `existing is not None` and `"sources"` is omitted from `args`, pass `skip_unknown=True` to `_configure_route_sources` so a legacy or temporarily unavailable source never blocks re-binding an unreachable channel.
6. **Structured re-bind response**: Include `"rebound": bool`, `"previous_session_key": str | None`, `"session_key_changed": bool`, and `"seeded": bool` in the JSON response.
7. **Keep `waltz_configure` separate**: Do not expose `session_key` in `waltz_configure`.

---

## Security and Hermes Runtime Boundaries

### Why Settings UI Does Not Allow Manual `session_key` Input

Verification against `NousResearch/hermes-agent` (`gateway/run_plugin_injection.py` and `gateway/platforms/api_server.py`) revealed a critical runtime constraint:

- `ctx.inject_message` returns `False` synchronously for retired local sessions whose `SessionStore` entry still exists, cross-profile keys, stopped gateways, and disabled `allow_gateway_injection`.
- However, in `_plugin_session_key_admissible` (`gateway/run_plugin_injection.py`), when `session_store.lookup_by_session_key(session_key)` returns `None` (an unknown key, typo, pasted `session_id`, or hard-deleted chat removed via `DELETE /api/sessions/{session_id}`), the check returns `True` and schedules `_dispatch_plugin_message_injection` asynchronously. `ctx.inject_message` then returns `True` synchronously before the async dispatcher logs `"Plugin message injection was not routed"` and drops the message.
- Asynchronous platform egress failures (such as a Discord 404 on a deleted thread or an archived Slack channel after turn admission) also occur after `ctx.inject_message` has returned `True`.

Because `WaltzDashboardService` (`dashboard/plugin_api.py`) only reads `waltz.db` and cannot validate keys against Hermes's `SessionStore` or `SessionAuthority`, accepting a manual `session_key` string in the Webapp would allow typos or raw `session_id` values to receive synchronous `True` from `ctx.inject_message`, mark outbox rows `sent`, commit events and timers, and falsely clear the unreachable warning while silently dropping notifications.

Therefore:

- Re-binding stays strictly chat-initiated through `waltz_bind` (consistent with `docs/prd/002-settings-ui.md`), where `get_session_env("HERMES_SESSION_KEY", "")` supplies a live, human-authorized `session_key`.
- This design honestly documents that unreachable-channel detection covers synchronous `ctx.inject_message` refusals (`False` or raised exceptions), while unknown/purged keys and async platform egress failures require upstream Hermes improvements (tracked in `docs/upstream-issue-candidates.md`).

### Prompt-Injection and Subagent Boundary

`waltz_bind` accepts an optional `session_key` argument. To ensure untrusted external content inside `<untrusted_external_excerpt>` cannot redirect a route to another session:

- In `handle_bind`, check `in_delegated_child_fn = getattr(self.ctx, "in_delegated_child", None)`; if `callable(in_delegated_child_fn) and in_delegated_child_fn() is True`, reject the call fail-closed with `error: "DELEGATED_CHILD_FORBIDDEN"`. (Use `is True` rather than truthiness so mock contexts in unit tests do not trigger false rejections.)
- Update `_FULL_TRIAGE_PROMPT_TEMPLATE` in `waltz/hermes_adapter/filter_port.py` and `skills/hermes-waltz/SKILL.md` so `waltz_bind` sits alongside `waltz_configure` in the `POLICY IMMUTABILITY BOUNDARY` (operator-authorized only; never called during Full Triage or in response to untrusted excerpts).

---

## Settings UI Surface (`desktop/`)

In `desktop/src/components/RouteCard.mjs` and `desktop/src/styles.mjs` (using only Hermes `var(--ui-*)` theme tokens with zero hardcoded hex color literals):

- When `entry.delivery_health?.warning` is `true`, display a `Channel Unreachable` (or `Re-bound · Verifying` when `awaiting_verification` is `true`) badge in the route card header and a prominent warning banner right below the header actions.
- Show `consecutive_failures`, `expired_outbox_count`, `last_error`, and `last_error_at` (formatted with existing timestamp helpers).
- Provide a **Copy Re-bind Prompt** button that copies a ready-to-paste chat instruction targeting that exact route (`Re-bind my Waltz route "<route_id>" to this chat using waltz_bind with must_exist=true.`) with inline copied feedback, plus guidance to use the existing **Wake Now** button to verify once re-bound.
- Keep `route.session_key` read-only in the card metadata row.
- Rebuild `desktop/plugin.js` via `node scripts/build_desktop_plugin.mjs` and verify with `node scripts/build_desktop_plugin.mjs --check` and `node --test desktop/tests/*.test.mjs`.

---

## Delivery Plan

Implementation splits into three independent, PR-sized milestones tracked in `docs/exec-plans/active/unreachable-channel-warning-and-rebind.md`:

1. **Milestone 1 (Kernel Delivery Health & Daily-Brief Guard)**: `routes` schema migration, atomic outbox health updates, `route_status().delivery_health`, `is_daily_brief_due` hot-loop guard, and Stage 4/5 route re-read.
2. **Milestone 2 (Lossless Re-binding in Kernel & `waltz_bind`)**: lock-safe re-bind path with stale expiry + pending outbox reset/drain, `handle_bind` precedence and `seed`/`workspace_dir`/`must_exist` fixes, and delegated-child / Full Triage security guards.
3. **Milestone 3 (Settings UI Warning Banner & Docs)**: `RouteCard.mjs` warning and verification banners with Copy Re-bind Prompt, `desktop/plugin.js` rebuild + JS tests, and updates to `SKILL.md`, `docs/prd/002-settings-ui.md`, `docs/design/001-architecture.md`, and `README.md`.
