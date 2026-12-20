# Unreachable Channel Warnings and Clean Route Re-binding

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This repository includes `.agents/PLANS.md`. This document must be maintained in accordance with `.agents/PLANS.md`.

## Purpose / Big Picture

A Waltz route binds one or more read-only Inbox sources (such as Google Calendar or Gmail) and follow-up timers to a single Hermes chat identified by `session_key`. When that target chat is archived, closed, deleted, or loses gateway injection access, deliveries fail in the durable outbox and expire without giving the user a clear per-route warning or a safe way to move the route to a new chat.

After this change, an operator will see three concrete improvements. First, when a route experiences three consecutive delivery failures or at least one expired outbox delivery, both `waltz_status` and the Settings UI display a per-route unreachable-channel warning with failure counts, the last error, and a copyable chat prompt to re-bind the route. Second, an operator can open any new chat on any Hermes messaging platform and run `waltz_bind` with `must_exist=true` for that existing `route_id` to swap only `session_key` while keeping all route settings, triage rules, auto-actions, `inbox_events` baseline, and pending timers intact, without triggering a fresh baseline seed unless explicitly requested. Third, pending outbox deliveries retry immediately on the new channel, and the warning clears automatically once delivery succeeds on the new channel.

## Progress

- [x] (2026-12-20 03:55Z) Completed architecture review, verified Hermes Core `ctx.inject_message` admissibility semantics, and published `docs/design/005-unreachable-channel-and-rebind.md` and candidate #7 in `docs/upstream-issue-candidates.md`.
- [x] (2026-12-20 04:55Z) Milestone 1 (PR 1): Implemented kernel delivery-health persistence, `route_status().delivery_health`, daily-brief hot-loop guard, Stage 4/5 route re-read, and kernel/store unit tests.
- [x] (2026-12-20 05:05Z) Milestone 2 (PR 2): Implemented lock-safe lossless route re-binding in `WaltzStore`, `WaltzKernel`, and `waltz_bind` (with `must_exist`, dynamic `seed` default, and delegated-child/Full-Triage prompt-injection guards) plus adapter/kernel tests.
- [x] (2026-12-20 05:10Z) Milestone 3 (PR 3): Implemented Settings UI warning and verification banners with Copy Re-bind Prompt in `desktop/src/components/RouteCard.mjs`, rebuilt `desktop/plugin.js`, added JS unit tests, and updated `SKILL.md` and `docs/prd/002-settings-ui.md`.

## Surprises & Discoveries

- Observation: In upstream `NousResearch/hermes-agent` (`gateway/run_plugin_injection.py`), `_plugin_session_key_admissible` returns `True` when `session_store.lookup_by_session_key(session_key)` is `None`, and `_schedule_plugin_message_injection` returns `True` synchronously before the async dispatcher drops the message. Hard-deleting a session via `DELETE /api/sessions/{session_id}` removes it from `session_store`, so an unknown or typoed `session_key` produces a synchronous `True` return.
  Evidence: Direct inspection of `gateway/run_plugin_injection.py` and `gateway/platforms/api_server.py`. Accepting arbitrary manual `session_key` strings in the Settings UI would allow a typo to return `True`, commit outbox rows as `sent`, and falsely clear the unreachable warning while dropping wakes.

- Observation: `WaltzStore.mark_outbox_retry(..., exhausted=True)` transitions an outbox row directly to `status = 'expired'` without passing through `expire_stale_outbox`.
  Evidence: `waltz/kernel/store/outbox.py` (`mark_outbox_retry`, lines 304-347). Both `mark_outbox_retry(exhausted=True)` and `expire_stale_outbox` must increment `expired_outbox_since_last_delivery`.

- Observation: When a bound channel is unreachable at `daily_brief_time`, `last_daily_brief_date` never updates because delivery never succeeds. `WaltzScheduler.is_daily_brief_due` therefore returns `True` on every 30-second scheduler tick for the rest of the day, taking top priority in `due_wakes` and polling all sources repeatedly.
  Evidence: `waltz/kernel/scheduler.py` (`is_daily_brief_due` and `due_wakes`) and `waltz/kernel/engine.py` (`mark_outbox_sent` updates `last_daily_brief_date`).

- Observation: `handle_bind` in `waltz/hermes_adapter/tools.py` currently lets static `route_defaults` override existing SQLite route values, overwrites existing `workspace_dir` with `ctx.session_cwd()`, and defaults `seed` to `True` even on already-seeded routes.
  Evidence: `waltz/hermes_adapter/tools.py` (`handle_bind`, lines 601-757).

## Decision Log

- Decision: Store per-route delivery health counters directly on the `routes` table (`consecutive_delivery_failures`, `expired_outbox_since_last_delivery`, `last_delivery_ok_at`, `last_delivery_error_at`, `last_delivery_error`, `rebound_at`) rather than deriving them from `runs` or `outbox`.
  Rationale: `WaltzStore.prune_history` deletes aged `runs` and terminal `outbox` rows, while `routes` persists for the lifetime of the route. Keeping these six columns out of `RouteConfig` keeps `RouteConfig` purely declarative and matches `seeded_at`, `last_daily_brief_date`, and `source_state`.
  Date/Author: 2026-12-20 / Antigravity + Carbon review

- Decision: Reuse `waltz_bind` with an optional `must_exist: bool = False` guard and lossless existing-route defaults instead of adding an eighth `waltz_rebind` tool.
  Rationale: Models naturally invoke `waltz_bind` when asked to move or bind a route, so existing-route preservation bugs in `waltz_bind` must be fixed regardless. Avoiding an eighth overlapping tool saves per-turn schema tokens and prevents tool-selection ambiguity while `must_exist=true` provides fail-closed typo protection.
  Date/Author: 2026-12-20 / Antigravity + Carbon review (approved by maintainer)

- Decision: Do not add a manual `session_key` text input or `POST /routes/{route_id}/rebind` endpoint to the Settings UI; provide a warning banner, post-rebind `awaiting_verification` state, and a one-click Copy Re-bind Prompt button instead.
  Rationale: `WaltzDashboardService` cannot verify `SessionStore` or `SessionAuthority`, and `ctx.inject_message` returns `True` synchronously for unknown `session_key` values. Chat-initiated `waltz_bind` guarantees a live, human-authorized `session_key` across all messaging platforms and aligns with `docs/prd/002-settings-ui.md`.
  Date/Author: 2026-12-20 / Antigravity + Carbon review (approved by maintainer)

- Decision: Keep delivery failure/expiry counters intact across a re-bind and clear them only when a delivery succeeds on the new channel, exposing `awaiting_verification: bool` in `delivery_health` while waiting.
  Rationale: Satisfies issue #99 acceptance criterion #3 (warning clears automatically once delivery succeeds on the new channel) without confusing operators on quiet routes that have zero pending outbox rows immediately after re-binding.
  Date/Author: 2026-12-20 / Antigravity + Carbon review

- Decision: Suppress `is_daily_brief_due` whenever `outbox` already has a `pending` or `expired` `daily_brief` row for `local_date` (without re-enabling expired briefs on `rebound_at`), and clear `rebound_at` inside `mark_outbox_retry` if a post-rebind delivery fails.
  Rationale: Milestone 1 code review caught that re-enabling `is_daily_brief_due` after `rebound_at` for an already-expired brief collides with `UNIQUE(route_id, digest_hash)` in `outbox`, causing a permanent `SILENT_DUPLICATE_DIGEST` hot-loop. Suppressing for the rest of the day avoids duplicate digest loops while still delivering `pending` briefs immediately on re-bind and letting operators trigger `waltz_wake_now(force_brief=true)` if desired.
  Date/Author: 2026-12-20 / Antigravity (Milestone 1 review)

## Outcomes & Retrospective

All three milestones for issue #99 are implemented and verified:

- Design & ExecPlan: PR #144 (`docs/design/005-unreachable-channel-and-rebind.md`, `docs/upstream-issue-candidates.md` Candidate #7).
- Milestone 1 (PR #145): Added 6 delivery-health columns on `routes`, atomic outbox transitions, `route_status().delivery_health`, daily-brief hot-loop suppression, and Stage 4/5 route re-read. Independent review caught a potential post-rebind `SILENT_DUPLICATE_DIGEST` hot-loop on expired daily briefs, leading to the simpler same-day suppression rule and clearing `rebound_at` on post-rebind retry failures.
- Milestone 2 (PR #146): Added lock-safe lossless re-binding in `WaltzStore`/`WaltzKernel`/`waltz_bind` (`must_exist`, dynamic `seed` default, existing-route precedence, immediate pending outbox drain, `in_delegated_child` and Full Triage guards). Independent review caught that `skip_unknown=True` without `persisted_sources` would drop temporarily unavailable sources from SQLite, which was fixed and covered by unit tests.
- Milestone 3: Added per-route unreachable-channel and `awaiting_verification` banners with one-click Copy Re-bind Prompt in `RouteCard.mjs` (keeping `session_key` read-only), rebuilt `desktop/plugin.js`, added JS formatter tests, and updated `SKILL.md` and `docs/prd/002-settings-ui.md`.

## Context and Orientation

Hermes Waltz separates pure deterministic state and scheduling logic from Hermes runtime coupling. Everything under `waltz/kernel/` must stay pure Python and SQLite with zero imports from `hermes_cli` or `gateway` (enforced by CI).

Key files involved in this plan:

- `waltz/kernel/models.py`: Defines `RouteConfig`, `OutboxRecord`, `WakeResult`, and outbox retry constants (`OUTBOX_INITIAL_BACKOFF_SEC`, `OUTBOX_MAX_BACKOFF_SEC`, `OUTBOX_MAX_ATTEMPTS`, `OUTBOX_DEFAULT_TTL_SEC`).
- `waltz/kernel/store/schema.py`: Defines `_SCHEMA_SQL` and `_migrate_schema()` for SQLite tables (`routes`, `inbox_events`, `timers`, `outbox`, `runs`, `triage_results`, `source_state`).
- `waltz/kernel/store/routes.py`: Persists route configurations (`upsert_route`, `get_route`, `get_route_meta`, `list_routes`, `delete_route`) and `source_state`.
- `waltz/kernel/store/outbox.py`: Manages durable outbox enqueueing (`enqueue_outbox`), retry/expiry transitions (`mark_outbox_retry`, `expire_stale_outbox`), and delivery commits (`mark_outbox_sent`, `commit_delivery`).
- `waltz/kernel/store/runs.py`: Records wake runs, prunes aged history (`prune_history`), and builds the canonical per-route status payload in `route_status(route_id)`.
- `waltz/kernel/scheduler.py`: Computes due wakes (`is_daily_brief_due`, `is_poll_due`, `due_wakes`).
- `waltz/kernel/engine.py`: Runs the five-stage wake pipeline (`_run_wake`), outbox retry draining (`_drain_pending_outbox_locked`), and route binding (`bind_route`).
- `waltz/hermes_adapter/tools.py`: Registers the seven `waltz_*` tools, including `waltz_bind` (`_WALTZ_BIND_SCHEMA`, `handle_bind`) and `waltz_status` (`handle_status`).
- `waltz/hermes_adapter/filter_port.py`: Contains `_FULL_TRIAGE_PROMPT_TEMPLATE`, which defines the policy immutability boundary for Full Triage runs.
- `dashboard/plugin_api.py`: FastAPI backend (`WaltzDashboardService.overview`) that calls `store.route_status(route.route_id)` for every route.
- `desktop/src/components/RouteCard.mjs` and `desktop/src/styles.mjs`: Source modules bundled into `desktop/plugin.js` via `node scripts/build_desktop_plugin.mjs`. All CSS must use Hermes `var(--ui-*)` tokens with zero hardcoded hex color literals (enforced by CI).
- `skills/hermes-waltz/SKILL.md`: Operator skill instructions bundled with the plugin and rendered in the Webapp.

## Plan of Work

Work is divided into three sequential, PR-sized milestones. Each milestone produces a working, independently tested increment.

### Milestone 1: Kernel Delivery Health and Daily-Brief Retry Guard

Goal: Persist per-route delivery health atomically on every outbox delivery transition, expose `delivery_health` in `route_status()`, prevent `is_daily_brief_due` from hot-looping while a channel is unreachable, and guard Stage 4/5 delivery against stale in-flight route snapshots.

In `waltz/kernel/models.py`, define `DELIVERY_UNREACHABLE_FAILURE_THRESHOLD = 3`. Leave `RouteConfig` unchanged.

In `waltz/kernel/store/schema.py`, add six columns to the `routes` table definition in `_SCHEMA_SQL` and add idempotent `ALTER TABLE routes ADD COLUMN ...` statements in `_migrate_schema()`: `consecutive_delivery_failures INTEGER NOT NULL DEFAULT 0`, `expired_outbox_since_last_delivery INTEGER NOT NULL DEFAULT 0`, `last_delivery_ok_at TEXT`, `last_delivery_error_at TEXT`, `last_delivery_error TEXT NOT NULL DEFAULT ''`, and `rebound_at TEXT`.

In `waltz/kernel/store/routes.py`, include these six fields in `get_route_meta(route_id)` (or expose them through a dedicated helper used by `route_status`) and add a canonical `build_delivery_health(route_id, pending_outbox_count)` helper. The helper computes `status` as `"unreachable"` when `consecutive_delivery_failures >= DELIVERY_UNREACHABLE_FAILURE_THRESHOLD` or `expired_outbox_since_last_delivery >= 1`, `"degraded"` when `consecutive_delivery_failures >= 1` and expired count is `0`, and `"healthy"` otherwise. Set `warning` to `status == "unreachable"`. Set `awaiting_verification` to `True` when `warning` is `True`, `rebound_at` is non-empty, and either `last_delivery_error_at` is `None` or `parse_utc_timestamp(rebound_at) >= parse_utc_timestamp(last_delivery_error_at)`. Populate plain-English `warning_message` and `rebind_hint` strings when `warning` is `True` (switching `warning_message` to verification guidance when `awaiting_verification` is `True`), and set both to `None` when `warning` is `False`.

In `waltz/kernel/store/outbox.py`, add an internal `_record_route_delivery_ok_locked(route_id, now_iso)` helper that resets `consecutive_delivery_failures = 0`, `expired_outbox_since_last_delivery = 0`, `last_delivery_ok_at = now_iso`, `last_delivery_error = ''`, and `rebound_at = NULL`. Call this helper inside the existing transaction of both `mark_outbox_sent` and `commit_delivery`. Inside `mark_outbox_retry`, update `routes` in the same transaction to increment `consecutive_delivery_failures` by 1, set `last_delivery_error_at = now_iso` and `last_delivery_error = last_error`, and when `exhausted` is `True` also increment `expired_outbox_since_last_delivery` by 1. Inside `expire_stale_outbox`, for each row where the `UPDATE outbox ... WHERE ... AND status = 'pending'` affects a row (`cursor.rowcount > 0`), increment `expired_outbox_since_last_delivery` by 1, set `last_delivery_error_at = now_iso`, and set `last_delivery_error` to `record.last_error or "Outbox delivery expired before reaching bound channel"`. Add `has_daily_brief_outbox_for_date(route_id, local_date, *, since_iso=None) -> bool` on `_OutboxStoreMixin` to return `True` if any `pending` outbox row for `route_id` carries `daily_brief_date == local_date`, or if any `expired` outbox row carries `daily_brief_date == local_date` and either `since_iso` is `None` or `parse_utc_timestamp(row_updated_at) >= parse_utc_timestamp(since_iso)`.

In `waltz/kernel/store/runs.py`, include `"delivery_health"` in the dict returned by `route_status(route_id)` using the pending outbox count already queried in `route_status`.

In `waltz/kernel/scheduler.py`, update `is_daily_brief_due` so that after checking `last_daily_brief_date == local_date`, it returns `False` when `self._store.has_daily_brief_outbox_for_date(route_id, local_date, since_iso=meta.get("rebound_at"))` is `True`.

In `waltz/kernel/engine.py`, inside `_run_wake` immediately before Stage 4/5 synthesis and delivery (after Stage 3 triage completes), re-fetch `latest_route = self._store.get_route(route_id)`. If `latest_route is None`, return a silent `ROUTE_DELETED` `WakeResult` without enqueuing or recording a failure; otherwise assign `route = latest_route` so synthesis and delivery use the latest `session_key` and settings.

Add unit tests under `tests/waltz/kernel/` covering schema migration on an existing database, delivery health transitions (`healthy -> degraded -> unreachable -> healthy`), `mark_outbox_retry(exhausted=True)` expiry counting, `expire_stale_outbox` TTL counting, `prune_history` preservation of `delivery_health`, `is_daily_brief_due` hot-loop suppression and post-rebind re-enablement, and Stage 4/5 `get_route` re-read after a concurrent `session_key` swap.

### Milestone 2: Lossless Route Re-binding in Kernel and `waltz_bind`

Goal: Make re-binding an existing route through `waltz_bind` lossless, lock-safe, typo-safe (`must_exist`), immediately recovering pending outbox messages, and protected against delegated subagent or Full Triage prompt injection.

In `waltz/kernel/store/routes.py` and `waltz/kernel/store/outbox.py`, add a transactional helper `prepare_route_rebind(route_id, *, session_key_changed: bool, now_iso: str) -> int` (or separate `mark_route_rebound` and `reset_pending_outbox_backoff` methods called inside one lock) that stamps `routes.rebound_at = now_iso` when `session_key_changed` is `True` (without clearing `consecutive_delivery_failures` or `expired_outbox_since_last_delivery`) and resets `next_retry_at = NULL` and `attempts = 0` on all `status = 'pending'` outbox rows for `route_id` while leaving `expires_at` unchanged.

In `waltz/kernel/engine.py`, update `bind_route(self, config: RouteConfig, *, seed: bool = True) -> WakeResult` (or add a companion `rebind_or_bind` flow called by `bind_route`):

When `bind_route` runs, attempt to acquire `self._get_route_lock(config.route_id)` with `timeout=10.0`. Record `existing = self._store.get_route(config.route_id)`. If the lock was acquired and `existing is not None`, first call `self._store.expire_stale_outbox(config.route_id, now_dt, now_iso)` so already-past-TTL outbox rows expire before `rebound_at` is stamped. Call `self._store.upsert_route(config, now_iso)`. When `existing is not None`, stamp `rebound_at = now_iso` if `config.session_key != existing.session_key`, and reset `next_retry_at = NULL, attempts = 0` on live `pending` outbox rows (even when `config.session_key == existing.session_key` so reopening a retired local chat recovers immediately). If `seed` is `False` and the lock was acquired and `existing is not None`, call `self._drain_pending_outbox_locked(config, now_dt, ignore_backoff=True)` before releasing the lock so queued deliveries attempt immediately on the new channel and clear the warning when delivery succeeds. If the lock could not be acquired within 10 seconds, still persist `upsert_route` (and `rebound_at` if changed) so the in-flight wake's Stage 4/5 re-read picks up the new `session_key`, and return `BOUND` without blocking indefinitely. If `seed` is `True`, release the lock (if held) and run `_run_wake(config.route_id, trigger="seed", force_brief=False, seed=True)` as before.

In `waltz/hermes_adapter/tools.py`, update `_WALTZ_BIND_SCHEMA` and `handle_bind`:

1. Add `"must_exist": {"type": "boolean", "default": false}` to `_WALTZ_BIND_SCHEMA`, and remove the hardcoded `"default": True` from `"seed"` (updating its description to state that it defaults to `true` for new routes and `false` when re-binding an existing route).
2. At the top of `handle_bind`, check `in_delegated_child_fn = getattr(self.ctx, "in_delegated_child", None)`. If `callable(in_delegated_child_fn) and in_delegated_child_fn() is True`, return `{"ok": False, "error": "DELEGATED_CHILD_FORBIDDEN", "message": "waltz_bind cannot be called from a delegated subagent."}`.
3. If `bool(args.get("must_exist", False))` is `True` and `existing is None`, return `{"ok": False, "error": "UNKNOWN_ROUTE", "message": ..., "available_routes": [r.route_id for r in self.store.list_routes()]}`.
4. Fix precedence when `existing is not None` to `explicit args > existing > route_defaults > plugin defaults` for `sources`, `poll_interval_sec`, `daily_brief_time`, and `timezone`.
5. When `existing is not None` and `"workspace_dir"` is omitted from `args`, preserve non-empty `existing.settings.get("workspace_dir")` instead of overwriting it with `ctx.session_cwd()`.
6. When `existing is not None` and `"sources"` is omitted from `args`, pass `skip_unknown=True` to `_configure_route_sources`.
7. Default `seed` to `bool(args["seed"])` if `"seed"` is in `args` and not `None`, otherwise `existing is None`.
8. Include `"rebound": existing is not None`, `"previous_session_key": existing.session_key if existing is not None else None`, `"session_key_changed": existing is not None and existing.session_key != session_key`, `"seeded": seed`, and `"delivery_health": self.kernel.route_status(route_id)["delivery_health"]` in the JSON result.

In `waltz/hermes_adapter/filter_port.py`, add `waltz_bind` alongside `waltz_configure` in `_FULL_TRIAGE_PROMPT_TEMPLATE`'s `POLICY IMMUTABILITY BOUNDARY` so Full Triage runs are explicitly prohibited from re-binding routes.

Add unit tests under `tests/waltz/kernel/` and `tests/waltz/hermes_adapter/` verifying lossless re-bind (settings, `triage_rules`, `auto_actions`, `source_configs`, `workspace_dir`, `inbox_events`, `seeded_at`, `last_daily_brief_date`, and active `timers` preserved), `must_exist=True` error handling, `seed` defaulting to `False` on existing routes and `True` on new routes, immediate pending outbox drain clearing the warning on success, `awaiting_verification=True` when no pending outbox exists until a later wake succeeds, same-session recovery draining backoff, and `in_delegated_child() is True` rejection.

### Milestone 3: Settings UI Warning Banner and Documentation

Goal: Surface per-route unreachable-channel and post-rebind verification warnings in the Settings UI with a copyable chat re-bind prompt, rebuild `desktop/plugin.js`, and bring operator skill and documentation in sync.

In `desktop/src/components/RouteCard.mjs`:

1. Read `deliveryHealth = entry.delivery_health && typeof entry.delivery_health === 'object' ? entry.delivery_health : null`.
2. When `deliveryHealth && deliveryHealth.warning`, render a warning `Badge` next to the route title (`Re-bound · Verifying` when `deliveryHealth.awaiting_verification` is true, otherwise `Channel Unreachable`) and render an alert banner (`role="alert"`) inside `.hw-card-header` right below the status bar.
3. Inside the banner, display `deliveryHealth.warning_message`, compact failure/expiry metadata (`consecutive_failures`, `expired_outbox_count`, formatted `last_error_at`, and `last_error` when present), and a **Copy Re-bind Prompt** button that copies `Re-bind my Waltz route "${routeId}" to this chat using waltz_bind with must_exist=true.` via `navigator.clipboard.writeText(...)` (with a fallback inline `<code>` display if clipboard API is unavailable) and shows brief `"Copied"` feedback.
4. Keep `route.session_key` read-only in `.hw-meta-grid`; do not add any `session_key` input box or `POST /routes/{route_id}/rebind` call.

In `desktop/src/styles.mjs`, add `.hw-delivery-banner`, `.hw-delivery-banner-verifying`, and related layout classes using only Hermes `var(--ui-*)` CSS variables (no hex color literals).

Rebuild `desktop/plugin.js` with `node scripts/build_desktop_plugin.mjs` and add tests in `desktop/tests/` (such as `desktop/tests/formatters.test.mjs` or a new `desktop/tests/delivery_health.test.mjs`) verifying helper formatting and compliance checks.

Update `skills/hermes-waltz/SKILL.md` to document `waltz_bind` re-binding (`must_exist=true`, lossless defaults, policy immutability boundary) and unreachable-channel diagnosis via `waltz_status`. Update `docs/prd/002-settings-ui.md` and `docs/design/001-architecture.md` to document the `delivery_health` surface and warning banner. Once all three milestones are merged, move this ExecPlan to `docs/exec-plans/completed/2026-12-unreachable-channel-warning-and-rebind.md`.

## Concrete Steps

All commands run from the repository root (or the active milestone git worktree).

After Milestone 1 edits:

    ruff check .
    ruff format --check .
    mypy
    PYTHONPATH=. pytest -rs

After Milestone 2 edits:

    ruff check .
    ruff format --check .
    mypy
    PYTHONPATH=. pytest -rs

After Milestone 3 edits:

    node scripts/build_desktop_plugin.mjs
    node scripts/build_desktop_plugin.mjs --check
    node --input-type=module --check < desktop/plugin.js
    node --test desktop/tests/*.test.mjs
    ruff check .
    ruff format --check .
    mypy
    PYTHONPATH=. pytest -rs

Expected outcome for every milestone: `ruff` exits 0 with no issues, `mypy` exits 0 with 0 errors under `--strict`, `pytest -rs` passes all new and existing tests with zero unexpected skips, and for Milestone 3 the desktop bundle drift check, hex-color grep check, and `node --test` suite all pass.

## Validation and Acceptance

1. Unreachable detection in `waltz_status` and `/overview`: Create a bound route with a delivery adapter returning `False`. Trigger 2 failed delivery attempts and verify `route_status(route_id)["delivery_health"]["status"] == "degraded"` and `warning is False`. Trigger a 3rd failed delivery attempt (or let an outbox row expire by TTL or `OUTBOX_MAX_ATTEMPTS`) and verify `status == "unreachable"`, `warning is True`, `consecutive_failures >= 3` (or `expired_outbox_count >= 1`), and non-empty `warning_message` and `rebind_hint`. Verify `WaltzDashboardService.overview()` returns the exact same `delivery_health` object.
2. Daily-brief hot-loop guard: Bind a route with `daily_brief_time` due and a failing delivery adapter. Run one `daily_brief` wake so today's brief enters `outbox` as `pending`. Advance clock by 30 seconds and verify `scheduler.is_daily_brief_due(route_id)` returns `False` instead of polling again.
3. Lossless re-bind via `waltz_bind`: Configure `sources`, `source_configs`, `triage_rules`, `auto_actions`, `workspace_dir`, `inbox_events`, and a pending follow-up timer on `route_id="personal"`. Call `waltz_bind({"route_id": "personal", "must_exist": True})` from a new `session_key`. Verify all settings, rules, `workspace_dir`, `seeded_at`, `inbox_events`, and pending timers are unchanged, `seed` did not run, and `rebound` is `True`. Calling `waltz_bind({"route_id": "typo", "must_exist": True})` returns `ok: False`, `error: "UNKNOWN_ROUTE"`, and does not create a route.
4. Automatic warning clear on delivery success: With a failing old session (`warning is True`) and a pending outbox row, switch the delivery adapter to succeed for the new `session_key` and re-bind via `waltz_bind`. Verify the pending outbox delivers immediately to the new `session_key` and `delivery_health` resets to `status == "healthy"`, `warning is False`, `consecutive_failures == 0`, `expired_outbox_count == 0`. Repeat with zero pending outbox rows and verify `awaiting_verification is True` immediately after re-bind, then clears to `healthy` after one successful wake on the new channel.
5. Security boundary: With `ctx.in_delegated_child()` returning `True`, call `waltz_bind` and verify it fails closed with `error: "DELEGATED_CHILD_FORBIDDEN"` without modifying SQLite.
6. Settings UI: Verify `RouteCard.mjs` renders the warning banner and Copy Re-bind Prompt button when `delivery_health.warning` is true, renders the verification copy when `awaiting_verification` is true, keeps `session_key` read-only, contains zero hardcoded hex color literals, and passes `node scripts/build_desktop_plugin.mjs --check` and `node --test desktop/tests/*.test.mjs`.

## Idempotence and Recovery

All SQLite schema changes in `waltz/kernel/store/schema.py` are additive `ALTER TABLE routes ADD COLUMN` statements guarded by `PRAGMA table_info(routes)` checks, so running initialization repeatedly on new or existing `waltz.db` files is idempotent and safe. If a milestone PR needs rollback before merge, reverting the commit leaves existing `waltz.db` tables readable because SQLite ignores extra columns on `SELECT` when accessed by column name. Re-running `waltz_bind` with the same `session_key` is idempotent and safely resets pending outbox retry backoff without losing route state.

## Artifacts and Notes

Design specification: `docs/design/005-unreachable-channel-and-rebind.md`.
Upstream Hermes Agent tracking note: Candidate #7 in `docs/upstream-issue-candidates.md`.

## Interfaces and Dependencies

No new third-party Python or Node dependencies are introduced. `waltz/kernel/` continues to use only the Python standard library and `sqlite3`.

In `waltz/kernel/models.py`:

    DELIVERY_UNREACHABLE_FAILURE_THRESHOLD = 3

In `waltz/kernel/store/outbox.py` (`_OutboxStoreMixin`):

    def has_daily_brief_outbox_for_date(
        self,
        route_id: str,
        local_date: str,
        *,
        since_iso: str | None = None,
    ) -> bool: ...

    def reset_pending_outbox_backoff(self, route_id: str, now_iso: str) -> int: ...

In `waltz/kernel/store/routes.py` (`_RoutesStoreMixin`):

    def mark_route_rebound(self, route_id: str, now_iso: str) -> None: ...

    def get_delivery_health(
        self,
        route_id: str,
        *,
        pending_outbox_count: int | None = None,
    ) -> dict[str, Any]: ...

In `waltz/hermes_adapter/tools.py` (`_WALTZ_BIND_SCHEMA`):

    "must_exist": {
        "type": "boolean",
        "description": (
            "When true, fail closed with UNKNOWN_ROUTE if route_id does not already exist "
            "(recommended when re-binding an existing route to a new chat)."
        ),
        "default": False,
    }
