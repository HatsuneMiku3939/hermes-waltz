# First-Class Vanished Item Detection & Bounded Refetch (`v0.15.0`)

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document must be maintained in accordance with `.agents/PLANS.md` in this repository.

## Purpose / Big Picture

Hermes Waltz polls Inbox sources using bounded, query-scoped read-only queries (such as Gmail `in:inbox is:unread` and Google Calendar `timeMin=now` to `timeMax=now+lookahead_hours`). Whenever an item leaves the query window — because a user marked an email read or archived it, cancelled or rescheduled a calendar event beyond the lookahead window, or completed a task in a future first-class task adapter — the next `poll()` simply omits that item. Today, Waltz only synthesizes `status: "removed"` for vanished future `googlecalendar` events and ignores vanished items for all other sources.

After this change, first-class Inbox adapters support per-source `track_vanished` (default `true` for `googlecalendar` and future task/to-do sources, default `false` for `gmail`) and a bounded batch refetch hook `refetch_items(item_ids)`. When a healthy, non-truncated poll omits items that were directly observed in the immediately preceding poll, Waltz fetches their latest state once (up to `max_refetch_per_poll`, default `10`) and passes those state transitions — such as email read/archived, calendar cancelled vs. rescheduled, or `404`/`410` deleted — into the standard triage pipeline. Bulk cleanups exceeding the cap and transient `429`/`5xx` errors fall back deterministically to synthetic `status: "vanished"` without API storms or infinite re-triage loops.

## Progress

- [x] (2026-12-17 08:15Z) Milestone 1 (PR 1, `#86`): Authored `docs/design/002-vanished-item-refetch.md`, updated `docs/design/README.md`, `docs/design/001-architecture.md`, `docs/prd/003-sources-triage-automation.md`, `docs/exec-plans/active/README.md`, and created this ExecPlan (`docs/exec-plans/active/vanished-item-refetch.md`).
- [x] (2026-12-17 08:25Z) Milestone 2 (PR 2, `#87`): Implemented `in_latest_poll` tracking in `WaltzStore`, `RefetchResult` and cap constants in `waltz/kernel/models.py`, generalized vanished-item detection and bounded refetch orchestration in `WaltzKernel`, `refetch_items()` in `GmailSource` and `GoogleCalendarSource`, `READONLY_CONNECTOR_ALLOWLIST` and `is_not_found_connector_error()` in `waltz/sources/connector_port.py`, `source_configs` registry/validation wiring, and comprehensive store/source/engine unit tests.
- [x] (2026-12-17 08:35Z) Milestone 3 (PR 3): Added `track_vanished` and `max_refetch_per_poll` controls for `googlecalendar` and `gmail` in `desktop/plugin.js` plus Dashboard API round-trip/validation tests, updated `skills/hermes-waltz/SKILL.md`, bumped version metadata to `0.15.0` (`plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, `CHANGELOG.md`), and archived this ExecPlan to `docs/exec-plans/completed/2026-12-vanished-item-refetch.md`.

## Surprises & Discoveries

- Observation: `waltz/sources/connector_port.py` maintains a strict `READONLY_CONNECTOR_ALLOWLIST` containing only `connectors__googlecalendar__EVENTS_LIST` and `connectors__gmail__FETCH_EMAILS`.
  Evidence: Read `waltz/sources/connector_port.py` lines 7–12 and verified the exact hosted connector tool schemas via Hermes `tool_describe`: `connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID` (accepting `message_id`, `user_id`, `format="metadata"`) and `connectors__googlecalendar__EVENTS_GET` (accepting `calendar_id`, `event_id`).
- Observation: Comparing `inbox_events.last_seen_at == source_state.last_ok_at` to detect vanished items would create an infinite re-triage loop whenever a refetched item remains active (for example, a Gmail message marked read has `unread: False` and no inactive `status`). Writing the refetched snapshot back through `upsert_and_diff_events` would advance `last_seen_at` to the current run's `started_iso`, making it appear "present in the last poll" again on the following cycle.
  Evidence: Inspected `waltz/kernel/engine.py` lines 1332–1400 and `waltz/kernel/store.py` lines 42–59 and 540–600. Adding an explicit `in_latest_poll INTEGER NOT NULL DEFAULT 0` column on `inbox_events` — set to `1` only for items returned directly by `adapter.poll()` and set to `0` for refetched, deleted, vanished, or elapsed items — eliminates the loop cleanly.
- Observation: Both `GmailSource` and `GoogleCalendarSource` already implement bounded pagination (`max_pages=5`, `max_total_items=50`) and expose `self.last_poll_truncated: bool`.
  Evidence: Read `waltz/sources/gmail.py` lines 51–68 and `waltz/sources/googlecalendar.py` lines 84–99. Vanished detection can rely directly on `outcome.ok and not outcome.truncated` without adding new pagination logic.
- Observation: `GoogleCalendarSource` polls a sliding future window `[now, now + lookahead_hours]`, so an event that starts before `started_dt` naturally drops out of `EVENTS_LIST` without being cancelled or deleted.
  Evidence: Existing `engine.py` lines 1357–1390 guard against this with `list_active_future_items(..., after_utc=started_dt, before_utc=window_end)`. Generalized vanished detection must preserve this elapsed-event exclusion for lookahead sources and clear `in_latest_poll = 0` silently for elapsed events.
- Observation: `is_not_found_connector_error()` must not match text inside successful connector payloads (e.g., an email snippet containing `"gone"` or `"404"`), so dict inspection only scans extracted error text when `extract_connector_error(response)` is non-None or when explicit status/code fields indicate `404`/`410`/`NOT_FOUND`/`GONE`.
  Evidence: Verified in `waltz/sources/connector_port.py` and `tests/test_sources.py::TestVanishedRefetchSourcesAndValidation::test_allowlist_and_not_found_detection`.

## Decision Log

- Decision: Support vanished-item detection and refetch for first-class connectors only (`googlecalendar`, `gmail`, and future first-class task/to-do adapters), excluding Custom Connectors (`GenericConnectorSource`).
  Rationale: Custom Connectors only configure a single read-only list/search tool; adding per-connector refetch tool mapping and parameter templates would add significant validation and UI complexity without a concrete user need (KISS/YAGNI).
  Date/Author: 2026-12-17 / Master & Miku
- Decision: Gate vanished-item tracking per source via `source_configs.<source>.track_vanished` with source-specific defaults (`googlecalendar: true`, `gmail: false`, future task/to-do sources: `true`).
  Rationale: Calendar cancellations/reschedules and task completions are low-frequency and high-value, whereas bulk email read/archive operations can generate noisy triage runs unless explicitly opted in.
  Date/Author: 2026-12-17 / Master & Miku
- Decision: Use a batch-first adapter interface `refetch_items(item_ids: list[str]) -> RefetchResult` rather than a single-item `fetch_item(item_id)` hook.
  Rationale: Allows future adapters backed by batch/GraphQL APIs to resolve multiple IDs in one call while single-item REST adapters (`gmail`, `googlecalendar`) loop internally behind the same kernel contract.
  Date/Author: 2026-12-17 / Master & Miku
- Decision: On cap overflow (`len(vanished) > max_refetch_per_poll`, default `10`), fall back to synthetic `status: "vanished"` for the burst without issuing refetch API calls (Option A).
  Rationale: Large vanished bursts almost always represent bulk user cleanup; falling back immediately avoids N+1 API spikes and multi-poll carry-over state.
  Date/Author: 2026-12-17 / Master & Miku
- Decision: Map `404` / `410 Gone` / `NOT_FOUND` to `status: "deleted"`, and on transient errors (`429`, `5xx`, timeout) fall back after one attempt to `status: "vanished"` with a warning (Option 1).
  Rationale: Clearly separates confirmed deletions from transient API failures while avoiding retry queues or retry storms.
  Date/Author: 2026-12-17 / Master & Miku
- Decision: Split delivery into three reviewable PRs: PR 1 (design doc + PRD + architecture + ExecPlan), PR 2 (kernel + store + first-class adapters + validation + tests), PR 3 (Webapp UI + `SKILL.md` + `0.15.0` release metadata + ExecPlan archive).
  Rationale: Keeps security/allowlist/retry boundaries reviewable before code changes and separates backend kernel work from UI and release metadata.
  Date/Author: 2026-12-17 / Master & Miku

## Outcomes & Retrospective

All three milestones for `v0.15.0` are complete:

- **Design & Documentation (PR `#86`):** Defined the contract for first-class vanished-item detection and bounded batch refetch in `docs/design/002-vanished-item-refetch.md` and aligned `docs/design/001-architecture.md` and `docs/prd/003-sources-triage-automation.md`.
- **Kernel, Store & First-Class Adapters (PR `#87`):** Shipped idempotent `in_latest_poll` tracking, generalized vanished-item detection and bounded refetch orchestration in `WaltzKernel`, `refetch_items()` on `GoogleCalendarSource` (`EVENTS_GET`) and `GmailSource` (`FETCH_MESSAGE_BY_MESSAGE_ID` with `format="metadata"`), strict read-only allowlist enforcement, and unit tests covering state transitions, burst overflow fallback, transient error fallback, truncated polls, and zero-loop guarantees.
- **Webapp UI, Operator Skill & `0.15.0` Release (PR 3):** Exposed `track_vanished` and `max_refetch_per_poll` (`1`–`50`) controls for `googlecalendar` and `gmail` in `desktop/plugin.js` (leaving Custom Connectors untouched), added Dashboard API round-trip and validation tests, documented the behavior in `skills/hermes-waltz/SKILL.md`, bumped version metadata to `0.15.0`, and archived this ExecPlan.

**Key takeaway:** Separating `in_latest_poll` from `last_seen_at` prevented re-triage loops on refetched active items (e.g., emails marked read) without requiring per-source special cases, and keeping burst overflow and transient error fallbacks stateless avoided retry queues and API storms.

## Context and Orientation

Hermes Waltz is a standalone Hermes Agent plugin organized into three code layers:

1. `waltz/kernel/` is pure Python standard library + SQLite with **zero imports** from `hermes_cli`, `gateway`, or `fastapi` (enforced by `.github/workflows/ci.yml`).
   - `waltz/kernel/ports.py` defines `Clock`, `SourceAdapter`, `FilterPort`, and `DeliveryAdapter`.
   - `waltz/kernel/models.py` defines `InboxItem`, `RouteConfig`, `SourceError`, `compute_snapshot_hash`, and route setting defaults.
   - `waltz/kernel/store.py` owns SQLite tables (`routes`, `inbox_events`, `timers`, `outbox`, `runs`, `triage_results`, `source_state`). `inbox_events` stores `(route_id, source, item_id, snapshot_hash, kind, metadata_json, first_seen_at, last_seen_at, reported_hash, triaged_silent_hash, remind_before_json, reminded_offsets_json, revision, processed_revision, notified_revision)`. `_INACTIVE_ITEM_STATUSES` currently contains `{"removed", "cancelled", "canceled"}`.
   - `waltz/kernel/engine.py` implements `WaltzKernel`, including `_poll_sources_with_meta()` and Stage 2 of `run_wake()` (lines 1316–1463), which currently runs a calendar-only vanished check via `self._store.list_active_future_items(...)` and synthesizes `status: "removed"`.
2. `waltz/sources/` holds read-only Inbox adapters and shared validation:
   - `waltz/sources/connector_port.py` defines `READONLY_CONNECTOR_ALLOWLIST` and `enforce_readonly_allowlist()`.
   - `waltz/sources/gmail.py` implements `GmailSource` (`poll()` via `connectors__gmail__FETCH_EMAILS`, bounded pagination, `last_poll_truncated`).
   - `waltz/sources/googlecalendar.py` implements `GoogleCalendarSource` (`poll()` via `connectors__googlecalendar__EVENTS_LIST`, bounded pagination, `last_poll_truncated`, `lookahead_hours`).
   - `waltz/sources/registry.py` builds adapters from `route.sources` and `route.settings["source_configs"]`.
   - `waltz/sources/validation.py` validates `source_configs` for both `waltz_configure` and the Dashboard API.
3. `desktop/plugin.js` renders the Hermes Webapp sidebar Settings UI (including per-source forms for `googlecalendar` and `gmail`), and `skills/hermes-waltz/SKILL.md` documents operator guidance.

## Plan of Work

### Milestone 1 (PR 1): Design Document, PRD, Architecture & ExecPlan

Create `docs/design/002-vanished-item-refetch.md` describing the full contract for first-class vanished-item detection and bounded batch refetch. Link it from `docs/design/README.md` and `docs/design/001-architecture.md` (updating Stage 2 summary). Update `docs/prd/003-sources-triage-automation.md` Section 1 with the first-class vanished-item tracking and bounded refetch requirements. Register this ExecPlan in `docs/exec-plans/active/README.md`.

### Milestone 2 (PR 2): Kernel, Store, First-Class Refetch Adapters, Validation & Tests

In `waltz/kernel/models.py`, define `DEFAULT_MAX_REFETCH_PER_POLL = 10`, `MAX_REFETCH_PER_POLL_CAP = 50`, and `RefetchResult(items, deleted_ids, failed_ids, error)` as a frozen dataclass.

In `waltz/kernel/store.py`:
- Add an idempotent schema migration in `_init_schema()`: if `in_latest_poll` is missing from `inbox_events`, execute `ALTER TABLE inbox_events ADD COLUMN in_latest_poll INTEGER NOT NULL DEFAULT 0`.
- Expand `_INACTIVE_ITEM_STATUSES` to `frozenset({"removed", "cancelled", "canceled", "deleted", "vanished"})`.
- Add `list_latest_poll_items(self, route_id: str, source: str) -> list[InboxItem]` returning rows where `route_id = ? AND source = ? AND in_latest_poll = 1` with non-inactive metadata.
- Add `set_items_in_latest_poll(self, route_id: str, source: str, active_item_ids: set[str]) -> None` (or accept `direct_polled_keys: set[tuple[str, str]] | None` inside `upsert_and_diff_events`) so that for every healthy, non-truncated source poll, rows returned directly by `adapter.poll()` have `in_latest_poll = 1` while all other rows for `(route_id, source)` — including refetched, deleted, vanished, and naturally elapsed calendar items — are set to `in_latest_poll = 0`. For failed or truncated polls, leave existing `in_latest_poll` values untouched.

In `waltz/sources/connector_port.py`:
- Add `connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID` and `connectors__googlecalendar__EVENTS_GET` to `READONLY_CONNECTOR_ALLOWLIST`.
- Add a helper `is_not_found_connector_error(response_or_error: Any) -> bool` that detects `404`, `410`, `NOT_FOUND`, `GONE`, or `resource not found` responses cleanly so adapters classify confirmed deletions distinctly from transient errors (`429`, `5xx`, timeouts).

In `waltz/sources/gmail.py`:
- Add `track_vanished: bool = False` and `max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL` constructor parameters and attributes on `GmailSource`.
- Extract message normalization into a shared helper `_normalize_raw_message(self, raw: dict[str, Any]) -> InboxItem | None` used by both `poll()` and `refetch_items()`.
- Implement `refetch_items(self, item_ids: list[str]) -> RefetchResult` using `connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID` (`enforce_readonly_allowlist` checked before calling), passing `{"user_id": self._user_id, "message_id": item_id, "format": "metadata"}`. Classify `404`/`410`/`NOT_FOUND` into `deleted_ids`, transient errors/exceptions into `failed_ids` (recording the last error string), and valid messages into `items`.

In `waltz/sources/googlecalendar.py`:
- Add `track_vanished: bool = True` and `max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL` constructor parameters and attributes on `GoogleCalendarSource`.
- Extract event normalization into a shared helper `_normalize_raw_event(self, raw: dict[str, Any]) -> InboxItem | None` used by both `poll()` and `refetch_items()`.
- Implement `refetch_items(self, item_ids: list[str]) -> RefetchResult` using `connectors__googlecalendar__EVENTS_GET` (`enforce_readonly_allowlist` checked before calling), passing `{"calendar_id": self._calendar_id, "event_id": item_id}`. Classify `404`/`410`/`NOT_FOUND` into `deleted_ids`, transient errors/exceptions into `failed_ids`, and valid/cancelled/rescheduled events into `items`.

In `waltz/sources/registry.py` and `waltz/sources/validation.py`:
- Pass `track_vanished` and `max_refetch_per_poll` from `source_configs` into `GmailSource` (default `False`, `10`) and `GoogleCalendarSource` (default `True`, `10`).
- Validate `track_vanished` (boolean) and `max_refetch_per_poll` (integer `1..50`) for `gmail` and `googlecalendar` in `validate_source_configs()`. Reject unknown/invalid types with clear `ValueError` messages.

In `waltz/kernel/engine.py`:
- Expand `_INACTIVE_ITEM_STATUSES` to `frozenset({"removed", "cancelled", "canceled", "deleted", "vanished"})`.
- Extend `_SourcePollOutcome` (or keep a `adapters_by_name` lookup in `run_wake()`) with `track_vanished: bool` and `max_refetch_per_poll: int`.
- Replace the calendar-only vanished block in Stage 2 (lines 1357–1390) with the generalized first-class vanished-item pipeline:
  1. For each healthy, non-truncated source (`outcome.ok and not outcome.truncated`):
     - Compute `direct_ids = {item.item_id for item in direct_polled_items if item.source == outcome.source}`.
     - If `not seed` and `outcome.track_vanished`:
       - Fetch `prev_active = self._store.list_latest_poll_items(route_id, outcome.source)`.
       - Filter to candidates not in `direct_ids`. If `outcome.lookahead_hours is not None`, also exclude candidates whose `metadata["start"]` is timezone-aware and `<= started_dt` (naturally elapsed past events).
       - If `candidates` is non-empty:
         - If `len(candidates) > outcome.max_refetch_per_poll` or adapter has no callable `refetch_items`: synthesize `status: "vanished"` items for all candidates (Option A cap fallback) and record trace diagnostics.
         - Otherwise call `adapter.refetch_items([c.item_id for c in candidates])`:
           - Append returned `result.items` to `polled_items`.
           - For each ID in `result.deleted_ids`, synthesize `status: "deleted"` from the stored item metadata and append to `polled_items`.
           - For each ID in `result.failed_ids` (and any candidate ID unaccounted for by the adapter), synthesize `status: "vanished"` with bounded `refetch_error` (Option 1 single-attempt fallback) and append a non-fatal warning to `source_errors` / trace diagnostics.
  2. Call `self._store.upsert_and_diff_events(...)`, then update `in_latest_poll` for each healthy, non-truncated source so only `direct_ids` have `in_latest_poll = 1` and all refetched/deleted/vanished/elapsed items have `in_latest_poll = 0`.
  3. Ensure `remind_before` promotion skips items whose status is in `_INACTIVE_ITEM_STATUSES`.

In `tests/test_kernel_store.py`, `tests/test_kernel_engine.py`, `tests/test_sources.py` (or existing source test modules), and `tests/test_dashboard_api.py`:
- Add unit tests for `in_latest_poll` migration, `list_latest_poll_items`, and zero-loop behavior across 3 consecutive polls (present -> vanished/refetched -> next poll silent).
- Test `GmailSource.refetch_items()` (read transition with `format="metadata"`, `404` -> `deleted_ids`, `429`/`5xx` -> `failed_ids`, allowlist enforcement) and `GoogleCalendarSource.refetch_items()` (cancelled event, rescheduled event outside `lookahead_hours`, `410 Gone` -> `deleted_ids`, elapsed past event excluded).
- Test burst cap overflow (`len(vanished) > max_refetch_per_poll` -> zero refetch calls, all candidates synthesized as `status: "vanished"`).
- Test `truncated == True` poll leaves `in_latest_poll` intact and triggers zero vanished items.
- Test `track_vanished: false` (Gmail default) skips vanished detection while `track_vanished: true` enables it, and confirm Custom Connectors never run vanished refetch.
- Update `Progress` and `Surprises & Discoveries` in this ExecPlan.

### Milestone 3 (PR 3): Webapp Settings UI, Operator Skill, `0.15.0` Metadata & Plan Archive

In `desktop/plugin.js`, add a `track_vanished` checkbox (and optional `max_refetch_per_poll` numeric input) to the `googlecalendar` (default checked) and `gmail` (default unchecked) source configuration sections, wired into draft state and save payload validation.

Update `skills/hermes-waltz/SKILL.md` to document `track_vanished` defaults, bounded refetch semantics (`deleted` vs. `vanished` vs. refetched state updates), and burst fallback behavior.

Bump version metadata to `0.15.0` across `plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, and `CHANGELOG.md`. Move this ExecPlan to `docs/exec-plans/completed/2026-12-vanished-item-refetch.md`, update `docs/exec-plans/active/README.md` and `docs/exec-plans/completed/README.md`, and complete `Outcomes & Retrospective`.

## Concrete Steps

All commands run from the task worktree root (e.g., `/home/filepang/workspaces/39claw/kb/worktrees/hermes-waltz/<task>`).

For Milestone 1 (PR 1):

    git status --short
    git diff --stat

For Milestone 2 (PR 2) and Milestone 3 (PR 3), run CI-equivalent lint, format, kernel-isolation, and test checks:

    VENV=/home/filepang/.hermes/cache/scratch/waltz-check-venv
    "$VENV/bin/ruff" check .
    "$VENV/bin/ruff" format --check .
    PYTHONPATH=. "$VENV/bin/pytest"

Verify `waltz/kernel/` isolation (zero `hermes_cli`, `gateway`, or `fastapi` imports):

    python3 -c 'import ast, pathlib, sys; bad=[str(p) for p in pathlib.Path("waltz/kernel").rglob("*.py") for n in ast.walk(ast.parse(p.read_text())) if (isinstance(n, ast.Import) and any(a.name.split(".")[0] in ("hermes_cli","gateway","fastapi") for a in n.names)) or (isinstance(n, ast.ImportFrom) and n.module and n.module.split(".")[0] in ("hermes_cli","gateway","fastapi"))]; sys.exit(1 if bad else 0)'

Verify plugin manifest after Milestone 3:

    hermes plugins validate .

## Validation and Acceptance

- Milestone 1 acceptance: `docs/design/002-vanished-item-refetch.md`, `docs/design/README.md`, `docs/design/001-architecture.md`, `docs/prd/003-sources-triage-automation.md`, `docs/exec-plans/active/vanished-item-refetch.md`, and `docs/exec-plans/active/README.md` are internally consistent, written in English, and pass all GitHub Actions CI checks.
- Milestone 2 acceptance:
  - `ruff check .` reports `All checks passed!` and `ruff format --check .` reports all files formatted.
  - `PYTHONPATH=. pytest` passes with zero failures, including new tests proving:
    1. Gmail (`track_vanished=True`) refetches a newly read email via `FETCH_MESSAGE_BY_MESSAGE_ID(format="metadata")`, surfaces `unread: False` to triage once, and stays `SILENT` on the next poll (zero loop).
    2. Google Calendar (`track_vanished=True` by default) distinguishes a `cancelled` event, a `410 Gone` deleted event (`status: "deleted"`), a rescheduled event moved outside `lookahead_hours`, and an elapsed past event (silently ignored).
    3. A burst exceeding `max_refetch_per_poll` issues zero refetch calls and emits `status: "vanished"` items.
    4. A `429`/`5xx` refetch failure falls back once to `status: "vanished"` with a warning and does not loop on subsequent polls.
    5. A truncated poll (`last_poll_truncated=True`) skips vanished detection cleanly.
  - Zero `hermes_cli`, `gateway`, or `fastapi` imports exist anywhere under `waltz/kernel/`.
- Milestone 3 acceptance:
  - Webapp Settings UI displays and persists `track_vanished` per first-class source (`googlecalendar` default on, `gmail` default off).
  - `version` matches `0.15.0` across `plugin.yaml`, `pyproject.toml`, and `dashboard/manifest.json`, and `hermes plugins validate .` passes cleanly.

## Idempotence and Recovery

- The SQLite migration (`ALTER TABLE inbox_events ADD COLUMN in_latest_poll INTEGER NOT NULL DEFAULT 0`) is additive and idempotent; existing `waltz.db` files upgrade cleanly on startup with `in_latest_poll = 0` for historical rows, so no pre-upgrade items trigger spurious vanished alerts on the first poll after upgrade.
- If a regression occurs after deployment, operators can set `track_vanished: false` per source via `waltz_configure` or the Webapp UI immediately without restarting Hermes, or revert to `v0.14.0` cleanly because SQLite tolerates the extra unused column.

## Artifacts and Notes

Milestone 3 verification results (2026-12-17, branch `release/v0.15.0`):

- `ruff check .`: `All checks passed!`
- `ruff format --check .`: `70 files already formatted`
- `PYTHONPATH=. pytest`: `197 passed, 10 skipped`
- `node --check desktop/plugin.js`: exit `0`
- `waltz/kernel/` import isolation check: exit `0`
- `hermes plugins validate .`: `Validation passed.`

## Interfaces and Dependencies

In `waltz/kernel/models.py`:

    DEFAULT_MAX_REFETCH_PER_POLL = 10
    MAX_REFETCH_PER_POLL_CAP = 50

    @dataclass(frozen=True)
    class RefetchResult:
        items: list[InboxItem] = field(default_factory=list)
        deleted_ids: list[str] = field(default_factory=list)
        failed_ids: list[str] = field(default_factory=list)
        error: str | None = None

In `waltz/sources/connector_port.py`:

    READONLY_CONNECTOR_ALLOWLIST: frozenset[str] = frozenset(
        {
            "connectors__googlecalendar__EVENTS_LIST",
            "connectors__googlecalendar__EVENTS_GET",
            "connectors__gmail__FETCH_EMAILS",
            "connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID",
        }
    )

    def is_not_found_connector_error(response_or_error: Any) -> bool: ...

In `waltz/sources/gmail.py` (`GmailSource`) and `waltz/sources/googlecalendar.py` (`GoogleCalendarSource`):

    track_vanished: bool
    max_refetch_per_poll: int
    def refetch_items(self, item_ids: list[str]) -> RefetchResult: ...

In `waltz/kernel/store.py` (`WaltzStore`):

    def list_latest_poll_items(self, route_id: str, source: str) -> list[InboxItem]: ...
    def set_items_in_latest_poll(
        self,
        route_id: str,
        source: str,
        active_item_ids: set[str],
    ) -> None: ...
