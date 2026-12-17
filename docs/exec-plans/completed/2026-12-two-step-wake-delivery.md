# Two-Step Wake Delivery & Delegated Payload Fetch (`v0.14.0`)

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document must be maintained in accordance with `.agents/PLANS.md` in this repository.

## Purpose / Big Picture

When Hermes Waltz wakes a bound channel (such as a Discord thread, Webapp chat, or mobile app chat) via `PluginContext.inject_message()`, Hermes stores the injected text in `state.db` as an ordinary `role="user"` message. Today, Waltz injects the entire synthesized wake payload (~3,800–4,100 characters containing triage instructions, Auto-Actions, and `<untrusted_external_excerpt>` JSON) inline. While Discord only displays the assistant's reply, the Hermes Webapp and mobile app render the full stored `user` bubble, filling the screen with internal wake boilerplate. In addition, multi-step Auto-Actions that run for a minute or more directly in the bound channel clutter the channel with tool calls and block concurrent conversation.

After this change, Waltz injects only a compact two-line pointer referencing the Durable Outbox row (`outbox_id`), and instructs the bound session to delegate via `delegate_task` to a new read-only tool `waltz_get_wake_payload(outbox_id=<id>)` (with a direct-call fallback when `delegate_task` is unavailable). The subagent fetches the dynamically re-synthesized full wake payload, runs any matching pre-authorized Auto-Actions in isolation, and returns a concise briefing summary to the bound session. Users see a clean two-line wake trigger in Webapp/mobile chat history and receive concise briefings without inline payload walls or long tool-call clutter.

## Progress

- [x] (2026-12-17 06:40Z) Milestone 1 (PR 1, #83): Updated `docs/prd/003-sources-triage-automation.md`, `docs/design/001-architecture.md`, `docs/exec-plans/active/README.md`, and authored this self-contained ExecPlan (`docs/exec-plans/active/two-step-wake-delivery.md`).
- [x] (2026-12-17 07:20Z) Milestone 2 (PR 2, #84): Implemented `WaltzStore.get_outbox_by_id()`, `WaltzKernel._build_compact_wake_trigger()`, `WaltzKernel.render_outbox_payload()`, two-step pointer delivery in `WaltzKernel`, fail-closed `waltz_get_wake_payload` tool in `waltz/hermes_adapter/plugin.py`, and migrated/expanded kernel and adapter tests (`187 passed, 9 skipped`).
- [x] (2026-12-17 07:28Z) Milestone 3 (PR 3): Updated `skills/hermes-waltz/SKILL.md`, bumped version metadata to `0.14.0` (`plugin.yaml` including `provides_tools`, `pyproject.toml`, `dashboard/manifest.json`, `CHANGELOG.md`), and archived this ExecPlan to `docs/exec-plans/completed/2026-12-two-step-wake-delivery.md`.

## Surprises & Discoveries

- Observation: `PluginContext.inject_message()` in Hermes (`hermes_cli/plugins_injection.py`) always delivers content as a `MessageEvent` persisted as a `role="user"` row in `state.db`, with no `display_kind` or `display_text` option exposed to plugins (even though Hermes internally uses `display_kind` for `async_delegation_complete` and `hidden` rows in `detached_results.py`).
  Evidence: Inspected `hermes_cli/plugins_injection.py` and `gateway/run_plugin_injection.py` against live `~/.hermes/state.db`, where `[hermes-waltz]` wake rows measured 3,867–4,120 characters.
- Observation: Hermes `delegate_task` children inherit the parent's `bound_session_key()` ContextVar automatically.
  Evidence: Inspected `agent/subagents/batch.py`, `agent/subagents/child_run.py`, `agent/subagents/background.py` (all run child tasks under `contextvars.copy_context()`), and `agent/delegation_context.py` (`delegated_child_context()` scopes `_SESSION_ID` while leaving `_SESSION_KEY` untouched). Consequently, a fail-closed `bound_session_key()` ownership check in `waltz_get_wake_payload` works transparently inside `delegate_task` children while rejecting unbound CLI, Full Triage, and cron contexts.
- Observation: Existing kernel tests in `tests/test_kernel_engine.py` assert full payload contents directly on `delivery.deliveries[i][1]` across roughly 100 lines.
  Evidence: Ripgrep count over `tests/test_kernel_engine.py` found 101 matching lines asserting `[hermes-waltz]`, `deliveries`, `Pre-authorized Auto-Actions`, or `changed_events:`. Milestone 2 must carefully migrate these assertions to verify both the compact pointer delivered to `DeliveryAdapter` and the full payload returned by `engine.render_outbox_payload()`.
- Observation: The kernel engine class in `waltz/kernel/engine.py` is `WaltzKernel` (stored as `self.kernel` on `WaltzPluginRuntime`), and `OutboxRecord` tracks send time via `updated_at` (set by `mark_outbox_sent`) rather than a separate `sent_at` column.
  Evidence: Implemented `_build_compact_wake_trigger` and `render_outbox_payload` on `WaltzKernel`, returning `"sent_at": record.updated_at if record.status == "sent" else None`, and exposed both `_handle_get_wake_payload` (dict helper) and `handle_get_wake_payload` (JSON string tool handler matching the other six `handle_*` methods) on `WaltzPluginRuntime`.

## Decision Log

- Decision: Reuse the existing SQLite `outbox` table (`outbox.id` and `outbox.payload_data`) instead of introducing a new wake-payload table.
  Rationale: Every wake already persists structured `payload_data` into `outbox` before delivery, and `WaltzStore.prune_history()` already manages terminal outbox retention (`retention_days`). Reusing `outbox` avoids schema migrations and preserves DRY/KISS.
  Date/Author: 2026-12-17 / Master & Miku
- Decision: Make two-step pointer delivery the single default behavior with no `plugin.yaml` mode toggle.
  Rationale: Avoids doubling the configuration and test matrix (YAGNI/KISS) because inline 4,000-character user bubbles are strictly worse in Webapp/mobile UIs.
  Date/Author: 2026-12-17 / Master & Miku
- Decision: Instruct the bound session to invoke `waltz_get_wake_payload(outbox_id=...)` via `delegate_task` (with direct-call fallback when `delegate_task` is unavailable).
  Rationale: Multi-step Auto-Actions can run for over a minute; isolating payload loading and Auto-Action tool execution inside a subagent keeps the bound channel uncluttered and responsive while delivering only the concise briefing to the user.
  Date/Author: 2026-12-17 / Master & Miku
- Decision: Enforce fail-closed `bound_session_key()` verification in `waltz_get_wake_payload`.
  Rationale: All user-facing bound channels and their `delegate_task` children carry `bound_session_key()`. Rejecting empty or mismatched session keys prevents Full Triage subprocesses, cron jobs, Classic CLI runs, or other routes from reading another route's private inbox payloads by guessing `outbox_id`.
  Date/Author: 2026-12-17 / Master & Miku
- Decision: Split delivery into three reviewable PRs: PR 1 (PRD/design/ExecPlan), PR 2 (kernel + adapter + tests), PR 3 (`SKILL.md` + `0.14.0` release metadata + ExecPlan archive).
  Rationale: Allows reviewing security and protocol boundaries before code implementation and separates runtime code changes from operator skill and release metadata updates.
  Date/Author: 2026-12-17 / Master & Miku

## Outcomes & Retrospective

All three milestones were delivered across three focused PRs:

- **Milestone 1 (PR `#83`, merged):** Published the Two-Step Wake Delivery specification in `docs/prd/003-sources-triage-automation.md`, updated `docs/design/001-architecture.md`, and established this ExecPlan.
- **Milestone 2 (PR `#84`, merged):** Implemented `WaltzStore.get_outbox_by_id()`, `WaltzKernel._build_compact_wake_trigger()`, `WaltzKernel.render_outbox_payload()`, and the fail-closed `waltz_get_wake_payload` tool in `waltz/hermes_adapter/plugin.py`, migrating all existing kernel delivery assertions and adding dedicated coverage for dynamic Auto-Action revocation, `delegate_task` `ContextVar` inheritance, and fail-closed session rejection (`187 passed, 9 skipped`, 6/6 CI green).
- **Milestone 3 (PR 3, `v0.14.0`):** Updated `skills/hermes-waltz/SKILL.md`, added `waltz_get_wake_payload` to `plugin.yaml` `provides_tools`, bumped version metadata (`plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, `CHANGELOG.md`) to `0.14.0`, validated with `hermes plugins validate`, and archived this ExecPlan.

Reusing the existing Durable Outbox table avoided any SQLite schema migration and naturally preserved dynamic Auto-Action re-synthesis and `retention_days` pruning. Verifying Hermes's `contextvars.copy_context()` inheritance ahead of implementation ensured fail-closed `bound_session_key()` checks work cleanly inside `delegate_task` subagents.

## Context and Orientation

Hermes Waltz is a standalone Hermes Agent plugin organized into three layers:

1. `waltz/kernel/` contains pure Python standard library and SQLite code with **zero imports** from `hermes_cli`, `gateway`, or `fastapi` (enforced by CI in `.github/workflows/ci.yml`).
   - `waltz/kernel/store.py` owns SQLite tables (`routes`, `inbox_events`, `timers`, `outbox`, `runs`, `triage_results`). Each `outbox` row has an integer primary key `id`, `route_id`, `digest_hash`, `summary`, `payload_data` (JSON dict containing `trigger`, `started_iso`, `daily_brief_date`, `changed_items`, `due_timers`, `source_errors`, `triage_decision`, `triggered_reminders`, `is_brief`, `brief_context`), `status` (`pending`, `sent`, `expired`), `attempts`, `next_attempt_at`, `expires_at`, `last_error`, `created_at`, and `sent_at`.
   - `waltz/kernel/engine.py` implements `WaltzEngine`, including `_synthesize_payload(...)` (builds the full structured wake text with `<untrusted_external_excerpt>` markers, `Pre-authorized Auto-Actions`, `Briefing instructions`, `changed_events`, `due_timers`, and `source_errors`), `_drain_pending_outbox_locked(...)` (retries `pending` outbox rows), and `run_wake(...)` (Stage 5 enqueues an `outbox` row and calls `self._deliver_with_error(route.session_key, ...)`).
2. `waltz/hermes_adapter/` isolates all Hermes runtime coupling.
   - `waltz/hermes_adapter/plugin.py` registers the `waltz_*` tools on `PluginContext`, resolves the calling session key via lazy `gateway.session_context.bound_session_key()`, and owns `WaltzPluginRuntime`.
   - `waltz/hermes_adapter/delivery_port.py` wraps `ctx.inject_message(content, role="user", session_key=session_key)`.
3. `skills/hermes-waltz/SKILL.md` provides operator and wake-handling instructions loaded by Hermes, while `plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, and `CHANGELOG.md` track plugin metadata (`provides_tools` and semver version).

## Plan of Work

### Milestone 1 (PR 1): PRD, Architecture & ExecPlan

Update `docs/prd/003-sources-triage-automation.md` with Section 5 specifying Two-Step Wake Delivery, subagent delegation via `delegate_task`, fail-closed `bound_session_key()` authorization, and dynamic re-synthesis. Update `docs/design/001-architecture.md` to reflect 7 `waltz_*` tools and the updated Stage 4/5 delivery flow. Add this ExecPlan under `docs/exec-plans/active/two-step-wake-delivery.md` and register it in `docs/exec-plans/active/README.md`.

### Milestone 2 (PR 2): Kernel, Adapter & Test Migration

In `waltz/kernel/store.py`, add `WaltzStore.get_outbox_by_id(self, outbox_id: int) -> OutboxRecord | None`, querying `SELECT ... FROM outbox WHERE id = ?` and returning `_row_to_outbox(row)` or `None`.

In `waltz/kernel/engine.py`, add a static/helper method `_build_compact_wake_trigger(...) -> str` that formats the exact two-line pointer trigger:

    [hermes-waltz] route=<route_id> trigger=<trigger> outbox_id=<outbox_id>[ urgency=<urgency>][ retry=true]
    Delegate via `delegate_task` to call `waltz_get_wake_payload(outbox_id=<outbox_id>)`, run matching auto-actions, and return a concise briefing (fallback: call it directly if `delegate_task` is unavailable).

Update both Stage 5 in `run_wake()` and `_drain_pending_outbox_locked()` so that:
- The full wake payload is still synthesized as before to populate `trace["delivery"]["payload_preview"]`, `injected_auto_actions`, and `selection_counts`, preserving Webapp Run Trace Inspector visibility.
- `self._deliver_with_error(route.session_key, trigger_text)` receives the two-line pointer trigger (using `outbox_record.id` in `run_wake()` and `record.id` with `is_retry=True` in `_drain_pending_outbox_locked()`).
- In `run_wake()`, `enqueue_outbox()` runs before `_deliver_with_error()`, so `outbox_record.id` is always available before constructing `trigger_text`.

In `waltz/kernel/engine.py`, add `WaltzEngine.render_outbox_payload(self, outbox_id: int, *, route_id: str | None = None, session_key: str | None = None) -> dict[str, Any]`:
- Validate `outbox_id` is a positive integer; otherwise return `{"ok": False, "error": "invalid_outbox_id", ...}`.
- Require a non-empty `session_key` (fail-closed): if `not session_key or not session_key.strip()`, return `{"ok": False, "error": "session_key_required", ...}`.
- Look up `record = self._store.get_outbox_by_id(outbox_id)`. If `None`, return `{"ok": False, "error": "not_found", ...}`.
- If `route_id` is provided and `route_id.strip() != record.route_id`, return `{"ok": False, "error": "route_mismatch", ...}`.
- Look up `route = self._store.get_route(record.route_id)`. If `None`, return `{"ok": False, "error": "route_not_found", ...}`.
- Compare `session_key.strip()` against `route.session_key.strip()`. If they differ, return `{"ok": False, "error": "session_mismatch", ...}`.
- If `record.status == "expired"`, return `{"ok": False, "error": "expired", ...}`.
- Unpack `record.payload_data` with `_unpack_outbox_payload_data()` and call `self._synthesize_payload(...)` using the **current** `route` (`RouteConfig.settings`) so disabled or revoked Auto-Actions are never included. Pass `is_retry=(record.attempts > 1)` when appropriate.
- Return a structured dict containing `ok: True`, `outbox_id`, `route_id`, `trigger`, `digest_hash`, `status`, `created_at`, `sent_at`, `injected_auto_actions`, and `payload` (the full synthesized string).

In `waltz/hermes_adapter/plugin.py`:
- Register the seventh tool `waltz_get_wake_payload` in `WaltzPluginRuntime.register_tools()` with parameters `outbox_id` (required integer) and `route_id` (optional string).
- In `_handle_get_wake_payload(self, args: dict[str, Any]) -> dict[str, Any]`, resolve `caller_session_key = _resolve_bound_session_key()` (using existing lazy `gateway.session_context.bound_session_key()` helper, with no fallback to untrusted user arguments) and delegate to `self.engine.render_outbox_payload(outbox_id, route_id=route_id, session_key=caller_session_key)`.

In `tests/test_kernel_store.py`, `tests/test_kernel_engine.py`, and `tests/test_hermes_adapter.py`:
- Add unit tests for `WaltzStore.get_outbox_by_id()`.
- Update existing `tests/test_kernel_engine.py` assertions that inspect `delivery.deliveries[i][1]` so they verify (a) the delivered string is the compact two-line pointer containing `outbox_id=<N>` and `delegate_task` / `waltz_get_wake_payload`, with no raw excerpts or `Triage instructions`, and (b) `engine.render_outbox_payload(outbox_id, session_key=route.session_key)["payload"]` contains the expected `changed_events`, `Pre-authorized Auto-Actions`, `Briefing instructions`, `brief_context`, and `<untrusted_external_excerpt>` content.
- Add dedicated tests for `render_outbox_payload` and `waltz_get_wake_payload`: valid fetch, idempotent repeat fetch, dynamic re-synthesis excluding newly disabled Auto-Actions, fail-closed rejection on empty `session_key`, mismatched `session_key`, mismatched `route_id`, `expired` outbox row, and non-existent `outbox_id`.
- Update `Progress` and `Surprises & Discoveries` in this ExecPlan.

### Milestone 3 (PR 3): Operator Skill, `0.14.0` Metadata & Plan Archive

Update `skills/hermes-waltz/SKILL.md` to document `waltz_get_wake_payload` and the delegated wake-handling flow (spawning `delegate_task` to fetch payload and execute Auto-Actions, avoiding noisy placeholder chatter while waiting, falling back to direct call if `delegate_task` is unavailable, and routing parent-only tools such as `clarify`/`memory`/`cronjob` back through the bound session).

Update `plugin.yaml` (`provides_tools` adding `waltz_get_wake_payload`, `version: "0.14.0"`), `pyproject.toml` (`version = "0.14.0"`), `dashboard/manifest.json` (`"version": "0.14.0"`), and `CHANGELOG.md` (`## [0.14.0] — 2026-12-17`). Move this ExecPlan to `docs/exec-plans/completed/2026-12-two-step-wake-delivery.md`, update `docs/exec-plans/active/README.md` and `docs/exec-plans/completed/README.md`, and complete `Outcomes & Retrospective`.

## Concrete Steps

All commands run from the task worktree root (e.g., `/home/filepang/workspaces/39claw/kb/worktrees/hermes-waltz/<task>`).

For Milestone 1 (PR 1):

    git status --short
    git diff --stat

For Milestone 2 (PR 2) and Milestone 3 (PR 3), run CI-equivalent lint, format, boundary, and unit test checks using the isolated scratch virtualenv:

    VENV=/home/filepang/.hermes/cache/scratch/waltz-check-venv
    "$VENV/bin/ruff" check .
    "$VENV/bin/ruff" format --check .
    PYTHONPATH=. "$VENV/bin/pytest"

Verify `waltz/kernel/` isolation (zero `hermes_cli` or `gateway` imports):

    python3 -c 'import ast, pathlib, sys; bad=[str(p) for p in pathlib.Path("waltz/kernel").rglob("*.py") for n in ast.walk(ast.parse(p.read_text())) if (isinstance(n, ast.Import) and any(a.name.split(".")[0] in ("hermes_cli","gateway") for a in n.names)) or (isinstance(n, ast.ImportFrom) and n.module and n.module.split(".")[0] in ("hermes_cli","gateway"))]; sys.exit(1 if bad else 0)'

Verify `plugin.yaml` manifest after Milestone 3:

    hermes plugins validate .

## Validation and Acceptance

- Milestone 1 acceptance: `docs/prd/003-sources-triage-automation.md`, `docs/design/001-architecture.md`, `docs/exec-plans/active/two-step-wake-delivery.md`, and `docs/exec-plans/active/README.md` are internally consistent, written in English, and pass all GitHub Actions CI checks.
- Milestone 2 acceptance:
  - `ruff check .` reports `All checks passed!` and `ruff format --check .` reports all files formatted.
  - `PYTHONPATH=. pytest` passes with zero failures, including new tests verifying two-line pointer delivery, dynamic re-synthesis on `waltz_get_wake_payload`, and fail-closed rejection for missing/mismatched `session_key` and `expired` outbox rows.
  - No `hermes_cli` or `gateway` imports exist anywhere under `waltz/kernel/`.
- Milestone 3 acceptance:
  - `plugin.yaml` declares `waltz_get_wake_payload` in `provides_tools` and matches `version: "0.14.0"` across `plugin.yaml`, `pyproject.toml`, and `dashboard/manifest.json`.
  - `hermes plugins validate` passes with `declared tools — matches registrations`.
  - Live deployment verification (post-merge): syncing to `~/.hermes/plugins/hermes-waltz/`, restarting `hermes-gateway.service`, and triggering `waltz_wake_now` on the bound Discord route shows only the two-line `[hermes-waltz] ... outbox_id=...` user bubble in Webapp/mobile history while the subagent fetches the payload and the bound session delivers the briefing.

## Idempotence and Recovery

- `waltz_get_wake_payload(outbox_id=...)` is strictly read-only and idempotent: calling it multiple times for the same non-expired `outbox_id` returns the re-synthesized payload without mutating SQLite state.
- If delivery of the two-line pointer fails, the existing Durable Outbox retry path (`status='pending'`, bounded exponential backoff, TTL expiry) retries the same `outbox_id` cleanly.
- If a regression occurs after deployment, reverting to `v0.13.1` restores inline delivery immediately because the SQLite `outbox` schema is unchanged.

## Artifacts and Notes

Expected two-line compact pointer delivered via `ctx.inject_message`:

    [hermes-waltz] route=personal trigger=poll outbox_id=42 urgency=medium
    Delegate via `delegate_task` to call `waltz_get_wake_payload(outbox_id=42)`, run matching auto-actions, and return a concise briefing (fallback: call it directly if `delegate_task` is unavailable).

Expected `waltz_get_wake_payload` success response shape:

    {
      "ok": true,
      "outbox_id": 42,
      "route_id": "personal",
      "trigger": "poll",
      "digest_hash": "a611004513650474",
      "status": "sent",
      "created_at": "2026-12-17T04:39:38+00:00",
      "sent_at": "2026-12-17T04:39:39+00:00",
      "injected_auto_actions": [],
      "payload": "[hermes-waltz] route=personal trigger=poll ..."
    }

## Interfaces and Dependencies

In `waltz/kernel/store.py`, add on `WaltzStore`:

    def get_outbox_by_id(self, outbox_id: int) -> OutboxRecord | None: ...

In `waltz/kernel/engine.py`, add on `WaltzEngine`:

    @staticmethod
    def _build_compact_wake_trigger(
        *,
        route_id: str,
        trigger: str,
        outbox_id: int,
        urgency: str | None = None,
        is_retry: bool = False,
    ) -> str: ...

    def render_outbox_payload(
        self,
        outbox_id: int,
        *,
        route_id: str | None = None,
        session_key: str | None = None,
    ) -> dict[str, Any]: ...

In `waltz/hermes_adapter/plugin.py`, register tool `waltz_get_wake_payload` backed by:

    def _handle_get_wake_payload(self, args: dict[str, Any]) -> dict[str, Any]: ...
