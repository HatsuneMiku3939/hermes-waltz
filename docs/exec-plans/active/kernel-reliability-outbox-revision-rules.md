# Kernel Reliability Batch 1: Durable Outbox, Monotonic Event Revisions, and Rule Traceability

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This repository checks in `.agents/PLANS.md`, and this document must be maintained in accordance with `.agents/PLANS.md`. All repository documentation, code comments, and commit messages in `hermes-waltz` must remain in English, and `waltz/kernel/` must remain pure Python stdlib plus SQLite with zero imports from `hermes_cli` or `gateway`.

GitHub issues covered by this plan: [#40](https://github.com/HatsuneMiku3939/hermes-waltz/issues/40) (Durable outbox and delivery recovery), [#41](https://github.com/HatsuneMiku3939/hermes-waltz/issues/41) (Monotonic event revisions and `A -> B -> A` state revert deduplication), and [#42](https://github.com/HatsuneMiku3939/hermes-waltz/issues/42) (Validate unique rule IDs and record `rule_id` + content hash in wake payload and run trace).

## Purpose / Big Picture

After completing this plan, Hermes Waltz will recover reliably from transient gateway delivery failures without losing notifications or re-running LLM triage, handle items that revert to a previously seen state (`A -> B -> A`) without dropping the revert or entering an infinite triage loop, and guarantee that every configured `auto_actions` and `triage_rules` entry has a unique identifier whose ID and content hash are traceable in wake payloads, run traces, and outbox retries.

A user or contributor can observe all three guarantees offline by running `pytest` in the repository root. Specifically, new regression tests will demonstrate that: (1) saving duplicate rule IDs is rejected and injected Auto Actions carry their `id` and content hash in both the wake payload and `trace_json`; (2) an item transitioning `A -> B -> A -> A` delivers the revert on step 3 and stays `SILENT` with zero triage calls on step 4; and (3) a failed delivery whose source item disappears before the next poll is recovered from the durable SQLite outbox after backoff or process restart with zero extra triage calls, while any Auto Action disabled before retry is excluded from the re-synthesized payload.

## Progress

- [x] (2026-12-16 09:00Z) Completed code-backed triage of the improvement briefing and scoped Batch 1 (`#40`, `#41`, `#42`).
- [x] (2026-12-16 09:30Z) Authored initial self-contained ExecPlan at `docs/exec-plans/active/kernel-reliability-outbox-revision-rules.md` and linked it in `docs/exec-plans/active/README.md`.
- [x] (2026-12-16 09:45Z) Migrated Batch 1 tracking issues to public GitHub Issues (`#40`, `#41`, `#42`) and updated ExecPlan references accordingly.
- [x] (2026-12-16 06:38Z) Milestone 1 (`#42`): Reject duplicate rule IDs in validation and record `rule_id` plus content hash in wake payloads and `trace_json`.
- [x] (2026-12-16 06:43Z) Milestone 2 (`#41`): Add monotonic `revision`, `processed_revision`, and `notified_revision` to `inbox_events`, include `revision` in digest hashes, migrate existing rows cleanly, and verify `A -> B -> A -> A`.
- [x] (2026-12-16 06:52Z) Milestone 3 (`#40`): Upgrade `outbox` to a durable pending/retry/sent/expired queue with structured payload re-synthesis, backoff, TTL expiry, scheduler draining, and crash-restart recovery tests.
- [x] (2026-12-16 06:52Z) Run full offline validation (`unittest`, `py_compile`, kernel isolation AST check) and update `Outcomes & Retrospective`.

## Surprises & Discoveries

- Observation: In the current `A -> B -> A` failure mode (`waltz/kernel/store.py` lines 467-475 and `waltz/kernel/engine.py` lines 637-661), the revert to `A` is not only suppressed by `SILENT_DUPLICATE_DIGEST`; because `SILENT_DUPLICATE_DIGEST` returns without updating `reported_hash` (which remains `B`), every subsequent poll while the item stays in state `A` re-triggers `changed` and calls the triage LLM indefinitely.
  Evidence: `store.py:468` checks `item.snapshot_hash != row["reported_hash"] and item.snapshot_hash != row["triaged_silent_hash"]`, and `engine.py:637-661` exits early without mutating `inbox_events`.

- Observation: `waltz/sources/validation.py` lines 269-275 validate that `id` is a string (or generate an 8-char UUID prefix when omitted), but never check for duplicate `id` values within the same `auto_actions` or `triage_rules` list.
  Evidence: `_validate_source_scoped_rules()` loops through entries and appends each validated dict without a `seen_ids` set.

- Observation: Storing a structured delivery snapshot in `outbox` and re-synthesizing the final wake text via `_synthesize_payload()` at retry time solves two problems at once: retries avoid repeating LLM triage calls, and any Auto Action disabled or modified after the initial failure is automatically omitted or updated on retry without building a separate execution engine.
  Evidence: `engine.py:824-910` (`_synthesize_payload`) is a pure static method taking `route`, `trigger`, `started_iso`, `changed_items`, `due_timers`, `source_errors`, `triage_decision`, and `digest_hash`.

## Decision Log

- Decision: Track Batch 1 work in public GitHub Issues (`#40`, `#41`, `#42`) instead of referencing private external tracker IDs in this repository.
  Rationale: `HatsuneMiku3939/hermes-waltz` is a public open-source repository; contributors and reviewers need publicly accessible issue links inside checked-in ExecPlans and PRs.
  Date/Author: 2026-12-16 / Master & Miku

- Decision: Bundle `#42` (rule ID uniqueness and traceability) into Batch 1 alongside `#40` (durable outbox) and `#41` (event revisions).
  Rationale: `#40` needs stable rule identity and content hashing to prevent revoked Auto Actions from being re-injected during outbox retries, and `#42` is a small, localized change in `validation.py`, `models.py`, and `engine.py`. Keeping other triage/payload changes out keeps Batch 1 focused on kernel state, SQLite migrations, and delivery durability.
  Date/Author: 2026-12-16 / Master & Miku

- Decision: Exclude the full `ActionAttempt` state machine and `waltz_record_action_result` callback contract from `#42` and `#40`.
  Rationale: Auto Actions execute asynchronously inside the bound Hermes agent turn after `ctx.inject_message()` returns `True`. The Waltz kernel has no deterministic runtime callback from that turn, so a kernel-side execution state machine would add heavy complexity without reliable ground truth. Instead, the kernel guarantees unique rule IDs, rule traceability in payload/trace, and fresh-rule re-synthesis on outbox retry.
  Date/Author: 2026-12-16 / Master & Miku

- Decision: Store structured wake inputs (`payload_json`) in the durable `outbox` row and re-synthesize the final text payload on retry using the route's latest `RouteConfig.settings`, rather than replaying a frozen pre-rendered string.
  Rationale: If a user disables or edits an Auto Action while an outbox entry is waiting for retry, re-synthesizing against current `route.settings` guarantees that revoked rules are never re-injected, while still avoiding any redundant LLM triage call.
  Date/Author: 2026-12-16 / Miku

- Decision: Preserve existing `reported_hash` and `triaged_silent_hash` columns in `inbox_events` during the `revision` migration rather than dropping them.
  Rationale: SQLite additive `ALTER TABLE ADD COLUMN` migrations are backward-safe, idempotent, and avoid table rebuild risks for live `waltz.db` files. Backfilling `processed_revision` and `notified_revision` from the existing hash columns ensures zero spurious re-notifications immediately after upgrade.
  Date/Author: 2026-12-16 / Miku

## Outcomes & Retrospective

All three milestones in Kernel Reliability Batch 1 (`#42`, `#41`, `#40`) have been implemented and verified offline with zero external API calls and zero violations of the `waltz/kernel/` isolation boundary:

- **Milestone 1 (`#42` — Rule ID Uniqueness & Traceability)**: Duplicate IDs across `auto_actions` and `triage_rules` are rejected during strict validation, legacy duplicate IDs in SQLite are deterministically disambiguated on read, and every injected Auto Action embeds its `id` and 16-char deterministic content hash in both the rendered wake payload and `trace["delivery"]["injected_auto_actions"]`.
- **Milestone 2 (`#41` — Monotonic Event Revisions & `A -> B -> A` Deduplication)**: `inbox_events` tracks monotonic `revision`, `processed_revision`, and `notified_revision` with idempotent additive migration and backfill from legacy hash columns. State reverts (`A -> B -> A -> A`) produce distinct revision-scoped digests, deliver the revert cleanly, and settle to `SILENT` with zero extra triage calls; `SILENT_DUPLICATE_DIGEST` advances `processed_revision` so items cannot loop.
- **Milestone 3 (`#40` — Durable Outbox with Backoff, TTL Expiry & Rule Re-synthesis)**: `outbox` is upgraded via additive migration (preserving legacy rows as `status = 'sent'`) into a durable `pending`/`sent`/`expired` delivery queue storing structured wake inputs. Stage 5 enqueues before delivering, locks associated event revisions and `'delivering'` timers, retries with bounded exponential backoff (`60s` to `1800s`, max 8 attempts, 6-hour TTL), recovers across item disappearance and SQLite process restarts with zero extra triage calls, re-synthesizes payloads against the route's latest `RouteConfig.settings` so disabled Auto Actions are never re-injected, and integrates with `WaltzScheduler` (`trigger="outbox_retry"`) and `route_status()["pending_outbox_count"]`.

Note: `ruff` and `pytest` are not preinstalled in this worktree environment; offline verification used `python3 -m unittest discover -s tests`, `python3 -m py_compile`, an explicit line-length/formatting check matching `pyproject.toml`, and the CI AST kernel isolation check. CI will additionally run `ruff check .`, `ruff format --check .`, and `pytest` across Python 3.11-3.13 on PR creation.

## Context and Orientation

Hermes Waltz is a proactive always-on assistant plugin for Hermes Agent. Its core workflow engine lives in `waltz/kernel/`, which must remain pure Python standard library plus SQLite (`sqlite3`) with zero imports from `hermes_cli`, `gateway`, or `fastapi`. The CI workflow `.github/workflows/ci.yml` enforces this boundary using an AST check.

The relevant modules for Batch 1 are:

- `waltz/kernel/models.py`: Defines immutable dataclasses (`InboxItem`, `RouteConfig`, `TimerRecord`, `TriageDecision`, `WakeResult`), deterministic hashing (`compute_snapshot_hash`), and route settings normalization (`_normalize_auto_actions`, `_normalize_triage_rules`, `normalize_route_settings`).
- `waltz/sources/validation.py`: Shared strict validator used by both the Dashboard API (`dashboard/plugin_api.py`) and the `waltz_configure` tool (`waltz/hermes_adapter/plugin.py`). `_validate_source_scoped_rules()` validates both `auto_actions` and `triage_rules`.
- `waltz/kernel/store.py`: Thread-safe SQLite store (`WaltzStore`) managing `routes`, `inbox_events`, `timers`, `outbox`, `runs`, and `triage_results`. Schema upgrades are applied idempotently inside `WaltzStore._migrate_schema()`.
- `waltz/kernel/engine.py`: Implements `WaltzKernel`, executing the five-stage wake pipeline: Stage 1 Claim (per-route `threading.Lock`), Stage 2 Ingest & Diff (`_poll_sources`, `upsert_and_diff_events`, `remind_before` promotion), Stage 3 Quiet Gate & Triage Filter, Stage 4 Synthesize (`_compute_digest_hash`, `_synthesize_payload`), and Stage 5 Emit & Commit (`_deliver`, `commit_delivery`, `record_run`).
- `waltz/kernel/scheduler.py`: Pure deterministic `WaltzScheduler` deciding which routes are due for `daily_brief`, `followup` timers, or `poll` in `due_wakes()`.
- `waltz/hermes_adapter/delivery_port.py`: `HermesDeliveryAdapter.deliver(session_key, content) -> bool` wraps `ctx.inject_message(...)`, returning `True` when Hermes Gateway accepts the payload into its durable FIFO and `False` when delivery is rejected or raises.
- `tests/test_kernel_engine.py`, `tests/test_kernel_store.py` (if present), `tests/test_kernel_scheduler.py`, and `tests/test_dashboard_api.py`: Offline unit test suites run with `pytest`.

Key terms used in this plan:

- **Snapshot hash**: A 16-character SHA-256 hex digest computed over stable fields of an `InboxItem` via `compute_snapshot_hash()`.
- **Revision**: A per-item, monotonically increasing integer (`1, 2, 3, ...`) stored on `inbox_events` that increments only when an existing item's `snapshot_hash` changes. A revert `A -> B -> A` produces revisions `1 -> 2 -> 3`, distinguishing the new observation of `A` at revision 3 from the earlier observation at revision 1.
- **Durable Outbox**: Extending the existing SQLite `outbox` table so each wake ready for delivery is persisted as `pending` before calling `deliver()`. If `deliver()` returns `False` or the process crashes, the pending entry survives independently of future source polls and is retried with bounded exponential backoff until delivered or expired.

## Plan of Work

The work is organized into three incremental, independently verifiable milestones. Each milestone keeps all existing tests passing and adds targeted regression tests before moving to the next.

### Milestone 1: Duplicate Rule ID Validation and Rule Traceability (`#42`)

At the end of this milestone, configuring two `auto_actions` or two `triage_rules` with the same `id` is rejected with a clear `ValueError`, and every non-`daily_brief` wake that injects enabled Auto Actions embeds each rule's `id` and deterministic content hash in both the rendered payload and `trace["delivery"]["injected_auto_actions"]`.

In `waltz/kernel/models.py`, add a pure helper `compute_rule_content_hash(rule: dict[str, Any]) -> str` that hashes the normalized `title`, `instruction`, and sorted `sources` via `compute_snapshot_hash()`. Ensure `_normalize_source_scoped_rules()` (or the normalization helpers for `auto_actions` and `triage_rules`) preserves unique IDs cleanly if legacy malformed data exists in SQLite (for example, keeping the first occurrence or disambiguating deterministically on read without crashing).

In `waltz/sources/validation.py`, update `_validate_source_scoped_rules()` to track a `seen_ids: set[str]` across entries in the list. If a duplicate `id` is encountered (after stripping whitespace), raise `ValueError(f"Duplicate '{field_name}' id: {rule_id!r}.")`. Auto-generated IDs (`uuid4().hex[:8]`) must also be checked against `seen_ids` and regenerated on collision.

In `waltz/kernel/engine.py`, update `_synthesize_payload()` so each injected Auto Action line includes its identifier and content hash, formatted cleanly as `- [{title}] (id={rule_id}, hash={rule_hash}): {instruction}`. Update `_run_wake()` so `trace["delivery"]` includes `"injected_auto_actions": [{"id": ..., "title": ..., "hash": ...}, ...]` whenever delivery is attempted (empty list for `daily_brief` or when no rules match).

Verification: Add unit tests in `tests/test_dashboard_api.py` (or a dedicated validation test) confirming duplicate `auto_actions` and `triage_rules` IDs fail validation with HTTP 400 / `ValueError`, and add tests in `tests/test_kernel_engine.py` confirming `id` and `hash` appear in the delivered payload and in `get_run_detail(...)["trace"]["delivery"]["injected_auto_actions"]`.

### Milestone 2: Monotonic Event Revisions and `A -> B -> A` Deduplication (`#41`)

At the end of this milestone, `inbox_events` tracks a monotonic `revision` integer alongside `processed_revision` and `notified_revision`. State transitions of the form `A -> B -> A -> A` deliver the revert to `A` on step 3 and stay `SILENT` with zero triage calls on step 4, while existing SQLite databases migrate cleanly without re-notifying previously reported or silenced items.

In `waltz/kernel/models.py`, extend `InboxItem` with an optional field `revision: int | None = None` (default `None` so all existing source adapters and tests constructing `InboxItem(...)` remain 100% source-compatible).

In `waltz/kernel/store.py`, update `_SCHEMA_SQL` for `inbox_events` and `_migrate_schema()` to add three columns if missing:

    revision INTEGER NOT NULL DEFAULT 1
    processed_revision INTEGER NOT NULL DEFAULT 0
    notified_revision INTEGER NOT NULL DEFAULT 0

During `_migrate_schema()`, immediately after adding `processed_revision` or `notified_revision`, backfill legacy rows in a single idempotent SQL update: for rows where `reported_hash IS NOT NULL AND reported_hash = snapshot_hash`, set `processed_revision = revision, notified_revision = revision`; for rows where `triaged_silent_hash IS NOT NULL AND triaged_silent_hash = snapshot_hash`, set `processed_revision = revision`. This guarantees an upgraded database treats already-handled snapshots as processed.

Update `WaltzStore.upsert_and_diff_events()` as follows:

- On `INSERT` of a brand-new `(route_id, source, item_id)`: insert `revision = 1`. If `is_historical` is true, set `processed_revision = 1, notified_revision = 1, reported_hash = item.snapshot_hash`; otherwise set `processed_revision = 0, notified_revision = 0, reported_hash = NULL`. Return an `InboxItem` copy carrying `revision=1` in the `changed` list.
- On `UPDATE` of an existing row: read `snapshot_hash`, `revision`, `processed_revision`, `notified_revision`. If `item.snapshot_hash != row["snapshot_hash"]`, compute `new_revision = int(row["revision"]) + 1`, update `snapshot_hash`, `revision = new_revision`, `kind`, `metadata_json`, `last_seen_at`, and reset `reminded_offsets_json = '[]'`. If the hash is unchanged, keep `new_revision = int(row["revision"])` and update `kind`, `metadata_json`, `last_seen_at`.
- Determine whether the item is changed solely by `new_revision > int(row["processed_revision"])`. When changed, append `InboxItem(..., revision=new_revision)` to `changed` and record `statuses_out[...] = "changed"`; otherwise record `"unchanged"`.
- Update `mark_events_reported()` and `commit_delivery()` so they set `reported_hash = snapshot_hash`, `processed_revision = MAX(processed_revision, ?)`, and `notified_revision = MAX(notified_revision, ?)` using each item's revision (falling back to current `revision` when `item.revision is None`).
- Update `mark_events_triaged_silent()` so it sets `triaged_silent_hash = snapshot_hash` and `processed_revision = MAX(processed_revision, ?)`.
- In `engine.py`, when promoting an unchanged item for `remind_due`, attach its current `revision` from SQLite (or lookup) to the promoted `InboxItem`, and update `_compute_digest_hash()` to include `str(item.revision)` when present (for example `[item.source, item.item_id, str(item.revision), item.snapshot_hash]`). Also ensure `SILENT_DUPLICATE_DIGEST` (if ever triggered by an exact same-revision duplicate) marks `processed_revision` so the item never loops.

Verification: Add regression tests in `tests/test_kernel_engine.py` covering `A -> B -> A -> A` (asserting `DELIVERED`, `DELIVERED`, `DELIVERED`, `SILENT`, and total triage call count == 3, not 4), `A -> B(triaged_silent) -> A` (revert to `A` is evaluated cleanly), and an upgrade test that opens a pre-migration SQLite schema containing reported and silent rows and verifies zero duplicate alerts after migration.

### Milestone 3: Durable Outbox with Backoff, TTL Expiry, and Rule Re-synthesis (`#40`)

At the end of this milestone, every wake ready for delivery is persisted in `outbox` as `pending` before calling `deliver()`. If `deliver()` fails or the process restarts, the pending delivery is retried independently of future source polls with bounded exponential backoff and TTL expiry, without re-running LLM triage, and with fresh Auto Actions re-synthesized from the route's current settings.

Define explicit, simple constants in `waltz/kernel/models.py` (or `waltz/kernel/engine.py`):

    OUTBOX_INITIAL_BACKOFF_SEC = 60
    OUTBOX_MAX_BACKOFF_SEC = 1800
    OUTBOX_MAX_ATTEMPTS = 8
    OUTBOX_DEFAULT_TTL_SEC = 6 * 3600  # 6 hours

In `waltz/kernel/store.py`, extend `outbox` in `_SCHEMA_SQL` and `_migrate_schema()` with additive columns:

    status TEXT NOT NULL DEFAULT 'sent'
    payload_json TEXT NOT NULL DEFAULT '{}'
    attempts INTEGER NOT NULL DEFAULT 0
    next_retry_at TEXT
    expires_at TEXT
    last_error TEXT NOT NULL DEFAULT ''
    updated_at TEXT

Because the default `status` is `'sent'`, all pre-existing committed rows in live `waltz.db` files automatically remain terminal `'sent'` deduplication records.

Add an `OutboxRecord` frozen dataclass in `waltz/kernel/models.py` representing a row from `outbox` (`id`, `route_id`, `digest_hash`, `summary`, `status`, `payload_data`, `attempts`, `next_retry_at`, `expires_at`, `last_error`, `created_at`, `updated_at`), and add the following methods to `WaltzStore`:

- `enqueue_outbox(route_id, *, digest_hash, summary, payload_data, now_iso, expires_at, items, timer_ids, triggered_reminders) -> OutboxRecord | None`: Atomically inserts a `pending` outbox row (`INSERT OR IGNORE` on `(route_id, digest_hash)`) and marks the associated `inbox_events` `processed_revision` (so subsequent polls do not re-run triage on the same revision while delivery is pending), marks fired `timers` as `'delivering'` (or keeps them linked by `timer_ids` and completes them upon delivery / prevents duplicate timer re-triggering while pending), and returns the newly created `OutboxRecord` (or `None` if `digest_hash` already exists).
- `get_due_pending_outbox(route_id, now_utc) -> list[OutboxRecord]`: Returns `pending` rows for `route_id` ordered by `id ASC` where `next_retry_at IS NULL OR next_retry_at <= now_utc`.
- `has_due_outbox(route_id, now_utc) -> bool`: Lightweight check used by `WaltzScheduler`.
- `expire_stale_outbox(route_id, now_utc, now_iso) -> list[OutboxRecord]`: Marks `pending` rows whose `expires_at <= now_utc` as `status = 'expired'`, releases or expires any associated pending timer state cleanly, and returns the expired records.
- `mark_outbox_sent(route_id, outbox_id, *, items, timer_ids, triggered_reminders, now_iso, daily_brief_date=None) -> None`: Atomically marks the outbox row `status = 'sent'`, increments `attempts`, sets `updated_at = now_iso`, updates `inbox_events.reported_hash` and `notified_revision`, marks `timers` `'done'`, marks `triggered_reminders`, and updates `last_daily_brief_date` when applicable.
- `mark_outbox_retry(route_id, outbox_id, *, attempts, next_retry_at, last_error, now_iso, exhausted=False) -> str`: Increments `attempts`, records `last_error`, and sets `status = 'expired'` if `exhausted` (when `attempts >= OUTBOX_MAX_ATTEMPTS`) or keeps `status = 'pending'` with `next_retry_at`.

Structured `payload_data` stored in `outbox.payload_json` holds only the deterministic inputs needed to re-render the payload without re-running triage: `trigger`, `started_iso`, `local_date`, `daily_brief_date`, `changed_items` (serialized `InboxItem` dicts including `revision`), `due_timers` (serialized `TimerRecord` dicts), `source_errors`, `triage_decision` (serialized `TriageDecision` dict or `None`), and `triggered_reminders`.

In `waltz/kernel/engine.py`:

- Add `drain_pending_outbox(self, route_id: str) -> list[WakeResult]` (protected by the per-route lock, or called inside `_run_wake` under the same lock via `_drain_pending_outbox_locked(route, started_dt)`).
- On every non-seed wake (and on dedicated `"outbox_retry"` wakes triggered by `WaltzScheduler`), first expire stale pending entries (`expire_stale_outbox`), then process each due `pending` entry:
  1. Reconstruct `changed_items`, `due_timers`, `source_errors`, `triage_decision`, and `triggered_reminders` from `record.payload_data`.
  2. Call `_synthesize_payload(...)` using the **current** `route` fetched from SQLite so any disabled or modified `auto_actions` are immediately reflected and revoked rules are never re-injected.
  3. Call `self._deliver(route.session_key, payload)`.
  4. If `True`, call `mark_outbox_sent(...)` and record a run (`decision="DELIVERED"` with `trigger="outbox_retry"` and `trace["delivery"]["outbox_id"] = record.id`).
  5. If `False`, compute bounded exponential backoff `min(OUTBOX_INITIAL_BACKOFF_SEC * (2 ** record.attempts), OUTBOX_MAX_BACKOFF_SEC)`, call `mark_outbox_retry(...)` (expiring if `next_attempts >= OUTBOX_MAX_ATTEMPTS` or `next_retry_at >= expires_at`), and record `DELIVERY_FAILED` (or `OUTBOX_EXPIRED`).
- In Stage 5 of a normal wake:
  1. Persist the `pending` outbox row via `enqueue_outbox(...)` **before** calling `_deliver(...)`.
  2. Immediately attempt the first delivery.
  3. If `True`, call `mark_outbox_sent(...)` and return `DELIVERED`.
  4. If `False`, call `mark_outbox_retry(...)` (scheduling the first retry after `OUTBOX_INITIAL_BACKOFF_SEC`) and return `DELIVERY_FAILED`.
- Note on crash after `deliver()` returns `True` but before `mark_outbox_sent()`: Because `ctx.inject_message()` does not expose an external idempotency key, Waltz explicitly guarantees at-least-once delivery across crashes rather than promising impossible exactly-once delivery, and bounds retries with `OUTBOX_MAX_ATTEMPTS` and `OUTBOX_DEFAULT_TTL_SEC`.

In `waltz/kernel/scheduler.py`, update `due_wakes()` to check `self._store.has_due_outbox(route_id, current)` and emit `ScheduledWake(route_id=route_id, trigger="outbox_retry", force_brief=False)` (before periodic `poll`, after `daily_brief` and `followup`, or letting `wake_route(trigger="outbox_retry")` drain pending outbox without running a full source poll). Ensure `engine.py` handles `trigger == "outbox_retry"` by draining due pending outbox entries directly with zero source polls and zero triage calls.

In `waltz/kernel/store.py` (`route_status()`), expose `pending_outbox_count` alongside existing counts so `waltz_status` and the Dashboard API can inspect backlog visibility immediately.

## Concrete Steps

All commands below run from the task worktree root (for example `/home/filepang/workspaces/39claw/kb/worktrees/hermes-waltz/<task>`).

1. Run the existing baseline test suite and linters before editing:

       PYTHONPATH=. pytest
       ruff check .
       ruff format --check .

   Expected baseline: all existing tests pass and `ruff` reports zero errors.

2. Implement Milestone 1 (`#42`) in `waltz/kernel/models.py`, `waltz/sources/validation.py`, and `waltz/kernel/engine.py`, plus tests in `tests/test_kernel_engine.py` and `tests/test_dashboard_api.py`. Re-run `PYTHONPATH=. pytest` and verify all new and existing tests pass.

3. Implement Milestone 2 (`#41`) in `waltz/kernel/models.py`, `waltz/kernel/store.py`, and `waltz/kernel/engine.py`, plus `A -> B -> A -> A` and legacy DB migration tests in `tests/test_kernel_engine.py`. Re-run `PYTHONPATH=. pytest`.

4. Implement Milestone 3 (`#40`) in `waltz/kernel/models.py`, `waltz/kernel/store.py`, `waltz/kernel/engine.py`, and `waltz/kernel/scheduler.py`, plus recovery, restart, backoff, TTL expiry, and rule-revocation tests in `tests/test_kernel_engine.py` and `tests/test_kernel_scheduler.py`. Re-run `PYTHONPATH=. pytest`.

5. Run the full CI verification matrix locally:

       ruff check .
       ruff format --check .
       python3 -m py_compile $(find waltz dashboard tests -name '*.py')
       PYTHONPATH=. pytest -v

   Also run the kernel isolation AST check from `.github/workflows/ci.yml` to confirm zero `hermes_cli` or `gateway` imports inside `waltz/kernel/`.

## Validation and Acceptance

Acceptance is proven by automated offline regression tests in `pytest` (using deterministic `FakeClock`, `FakeSource`, `FakeFilter`, and `FakeDelivery` doubles) with zero live external API calls:

- **Duplicate rule IDs (`#42`)**: Calling `validate_auto_actions` or `validate_triage_rules` with two rules sharing `"id": "dup-1"` raises `ValueError`. A normal wake with an enabled Auto Action includes `id=<rule_id>` and `hash=<16-char-hex>` in the delivered payload and in `store.get_run_detail(...)["trace"]["delivery"]["injected_auto_actions"]`.
- **State revert deduplication (`#41`)**: Polling an item through `A -> B -> A -> A` produces `DELIVERED`, `DELIVERED`, `DELIVERED`, `SILENT`, with exactly 3 triage invocations total (zero triage calls on the 4th run). Opening a pre-migration SQLite DB with existing `reported_hash` / `triaged_silent_hash` rows and running a poll with unchanged items produces `SILENT` with zero triage calls.
- **Durable Outbox recovery (`#40`)**:
  - Run 1 observes a new email while `FakeDelivery` returns `False` -> returns `DELIVERY_FAILED`, persists 1 `pending` outbox row, and records 1 triage call.
  - Run 2 advances the clock past initial backoff while `FakeSource` no longer returns the email (simulating read/archived on another device) and `FakeDelivery` returns `True` -> delivers from the durable outbox, transitions row to `sent`, and keeps total triage calls at 1.
  - Closing `WaltzStore` and re-opening the same SQLite file with a new `WaltzKernel` recovers and delivers the `pending` outbox row.
  - Repeated delivery failures increase `next_retry_at` with bounded exponential backoff and mark the row `expired` once `OUTBOX_MAX_ATTEMPTS` or `expires_at` is reached.
  - Disabling an Auto Action between Run 1 (`DELIVERY_FAILED`) and Run 2 (retry `DELIVERED`) ensures the disabled rule does not appear in the retried payload.

## Idempotence and Recovery

All SQLite schema updates in `WaltzStore._migrate_schema()` use additive `ALTER TABLE ... ADD COLUMN` guarded by `PRAGMA table_info(...)` checks, so opening an existing database multiple times is completely idempotent. Backfill `UPDATE` statements only touch rows that still have default revision tracking values (`processed_revision = 0`), making repeated startup safe. If any milestone implementation fails partway through, `git diff` / `git checkout` inside the dedicated task worktree cleanly restores a working state without touching `worktrees/hermes-waltz/master` or any live `~/.hermes/` runtime database.

## Artifacts and Notes

Planned file touch list:

    waltz/kernel/models.py
    waltz/kernel/store.py
    waltz/kernel/engine.py
    waltz/kernel/scheduler.py
    waltz/sources/validation.py
    tests/test_kernel_engine.py
    tests/test_kernel_scheduler.py
    tests/test_dashboard_api.py

Execution transcripts and verification outputs will be appended here once implementation begins.

- **Milestone 1 (`#42`, 2026-12-16 06:38Z)**:
  - Implemented `compute_rule_content_hash()` and deterministic legacy duplicate ID disambiguation in `waltz/kernel/models.py`.
  - Enforced unique `id` validation and collision-free auto-ID generation for `auto_actions` and `triage_rules` in `waltz/sources/validation.py`.
  - Embedded `id` and `hash` in injected Auto-Action lines and recorded `trace["delivery"]["injected_auto_actions"]` in `waltz/kernel/engine.py`.
  - Verified with `PYTHONPATH=. python3 -m unittest discover -s tests -v` (120 tests OK) and `python3 -m py_compile $(find waltz dashboard tests -name '*.py')` (exit 0).
- **Milestone 2 (`#41`, 2026-12-16 06:43Z)**:
  - Added optional `revision: int | None = None` to `InboxItem` in `waltz/kernel/models.py`.
  - Added additive `revision`, `processed_revision`, and `notified_revision` columns plus idempotent legacy hash backfill in `waltz/kernel/store.py`; updated `upsert_and_diff_events()`, `mark_events_reported()`, `mark_events_triaged_silent()`, `mark_events_processed()`, `get_item_revision()`, and `commit_delivery()`.
  - Updated `waltz/kernel/engine.py` to attach revisions on `remind_due` promotions, include `revision` in `_compute_digest_hash()`, and advance `processed_revision` on `SILENT_DUPLICATE_DIGEST`.
  - Added regression tests for `A -> B -> A -> A`, `A -> B(triaged_silent) -> A -> A`, legacy SQLite migration backfill, and duplicate-digest loop prevention in `tests/test_kernel_engine.py`, and updated `tests/test_kernel_store.py`.
  - Verified with `PYTHONPATH=. python3 -m unittest discover -s tests` (124 tests OK), `python3 -m py_compile $(find waltz dashboard tests -name '*.py')` (exit 0), and kernel isolation AST check (OK).
- **Milestone 3 (`#40`, 2026-12-16 06:52Z)**:
  - Added `OUTBOX_INITIAL_BACKOFF_SEC`, `OUTBOX_MAX_BACKOFF_SEC`, `OUTBOX_MAX_ATTEMPTS`, `OUTBOX_DEFAULT_TTL_SEC`, and frozen `OutboxRecord` in `waltz/kernel/models.py`.
  - Extended `outbox` table schema and `_migrate_schema()` with additive columns (`status`, `payload_json`, `attempts`, `next_retry_at`, `expires_at`, `last_error`, `updated_at`), added `enqueue_outbox()`, `get_due_pending_outbox()`, `has_due_outbox()`, `expire_stale_outbox()`, `mark_outbox_sent()`, `mark_outbox_retry()`, `list_outbox()`, and `get_outbox_status()`, and exposed `pending_outbox_count` in `route_status()` in `waltz/kernel/store.py`.
  - Implemented structured outbox payload serialization/deserialization, `drain_pending_outbox()`, `_drain_pending_outbox_locked()` with fresh-route `_synthesize_payload()` re-synthesis, `trigger="outbox_retry"` handling, and Stage 5 enqueue-before-deliver with bounded exponential backoff and TTL/max-attempt expiry in `waltz/kernel/engine.py`.
  - Added `has_due_outbox()` and `ScheduledWake(trigger="outbox_retry")` scheduling in `waltz/kernel/scheduler.py`.
  - Added Milestone 3 regression tests in `tests/test_kernel_engine.py`, `tests/test_kernel_store.py`, and `tests/test_kernel_scheduler.py` covering disappeared-item recovery, crash/restart recovery across SQLite reopen, bounded exponential backoff and max-attempts expiry, 6-hour TTL expiry, disabled Auto Action revocation before retry, legacy `outbox` migration, and scheduler `outbox_retry` emission.
  - Verified with `PYTHONPATH=. python3 -m unittest discover -s tests` (131 tests OK), `python3 -m py_compile $(find waltz dashboard tests -name '*.py')` (exit 0), and kernel isolation AST check (zero `hermes_cli`/`gateway`/`fastapi` imports).

## Interfaces and Dependencies

No new third-party dependencies are introduced. `waltz/kernel/` continues to depend only on the Python standard library (`sqlite3`, `json`, `hashlib`, `dataclasses`, `datetime`, `threading`, `zoneinfo`).

Key interfaces to exist at completion:

In `waltz/kernel/models.py`:

    def compute_rule_content_hash(rule: dict[str, Any]) -> str: ...

    @dataclass(frozen=True)
    class OutboxRecord:
        id: int
        route_id: str
        digest_hash: str
        summary: str
        status: str
        payload_data: dict[str, Any]
        attempts: int
        next_retry_at: str | None
        expires_at: str | None
        last_error: str
        created_at: str
        updated_at: str | None

In `waltz/kernel/store.py`:

    class WaltzStore:
        def enqueue_outbox(self, route_id: str, *, digest_hash: str, summary: str, payload_data: dict[str, Any], now_iso: str, expires_at: str, items: list[InboxItem], timer_ids: list[str]) -> OutboxRecord | None: ...
        def get_due_pending_outbox(self, route_id: str, now_utc: datetime) -> list[OutboxRecord]: ...
        def has_due_outbox(self, route_id: str, now_utc: datetime) -> bool: ...
        def expire_stale_outbox(self, route_id: str, now_utc: datetime, now_iso: str) -> list[OutboxRecord]: ...
        def mark_outbox_sent(self, route_id: str, outbox_id: int, *, items: list[InboxItem], timer_ids: list[str], now_iso: str, daily_brief_date: str | None = None) -> None: ...
        def mark_outbox_retry(self, route_id: str, outbox_id: int, *, attempts: int, next_retry_at: str | None, last_error: str, now_iso: str, exhausted: bool = False) -> str: ...

In `waltz/kernel/engine.py`:

    class WaltzKernel:
        def drain_pending_outbox(self, route_id: str) -> list[WakeResult]: ...
