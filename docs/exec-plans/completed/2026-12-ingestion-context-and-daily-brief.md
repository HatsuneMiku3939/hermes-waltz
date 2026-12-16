# Ingestion Completeness, Cross-Source Context, Daily Brief Context & v0.11.0 Release

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This repository checks in `.agents/PLANS.md`, and this document must be maintained in accordance with `.agents/PLANS.md`. All repository documentation, code comments, and commit messages in `hermes-waltz` must remain in English, and `waltz/kernel/` must remain pure Python stdlib plus SQLite with zero imports from `hermes_cli` or `gateway`.

GitHub issues covered by this plan: [#48](https://github.com/HatsuneMiku3939/hermes-waltz/issues/48) (Ingestion completeness: pagination, vanished calendar event detection, and per-source state), [#49](https://github.com/HatsuneMiku3939/hermes-waltz/issues/49) (Cross-source context enrichment via source-agnostic metadata and local SQLite lookup), and [#50](https://github.com/HatsuneMiku3939/hermes-waltz/issues/50) (Dedicated Daily Brief context with live snapshot, pending timers, and source health), followed by the `v0.11.0` version bump and changelog release milestone.

## Purpose / Big Picture

After completing this plan, Hermes Waltz will collect bursts of more than 10 messages or calendar events across paginated responses, detect when an upcoming calendar event is cancelled or deleted from the schedule, track per-source seed and health state independently, enrich Light and Full triage with zero-cost local SQLite cross-source context (such as an upcoming meeting related to a newly arrived email) using a source-agnostic metadata contract, and deliver rich Daily Brief wake payloads containing current schedule items, active inbox snapshots, pending follow-up timers, and source health even on days with zero changed events. Finally, the plugin will be bumped to `v0.11.0` across manifests and `CHANGELOG.md`.

A user or contributor can observe all behaviors offline by running `pytest` (or `python3 -m unittest discover -s tests`) in the repository root. New regression tests will verify paginated collection, vanished future calendar event detection without false positives, source-agnostic `<reference_context>` injection with strict separation from `changed_items`, populated Daily Brief payloads when `changed_items` is empty, and manifest version consistency at `0.11.0`.

## Progress

- [x] (2026-12-16 10:30Z) Migrated Batch 2 tracking issues to public GitHub Issues (`#48`, `#49`, `#50`) and authored this ExecPlan with Milestones 1 through 4.
- [x] (2026-12-16 07:55Z) Milestone 1 (`#48`): Bounded pagination in Gmail/Google Calendar sources, vanished future calendar event detection, and per-source SQLite state (`source_state`) tracking.
- [x] (2026-12-16 08:05Z) Milestone 2 (`#49`): Source-agnostic optional metadata contract (`start`/`due_at`, `thread_id`, `participants`), built-in and `GenericConnectorSource` metadata enrichment, local SQLite context lookup, and `<reference_context>` prompt separation in Light/Full triage.
- [x] (2026-12-16 08:25Z) Milestone 3 (`#50`): Dedicated `brief_context` section for `daily_brief` / `force_brief` wakes combining live poll snapshot, pending follow-up timers, and per-source health while excluding cancelled/removed items and keeping `auto_actions` excluded (merged in PR `#54` with 151 tests and 6 CI checks passing).
- [x] (2026-12-16 08:37Z) Milestone 4 (`v0.11.0` release — offline implementation): Bumped version to `0.11.0` in `plugin.yaml`, `pyproject.toml`, and `dashboard/manifest.json`, and added `[0.11.0]` release notes to `CHANGELOG.md` covering `#48`, `#49`, `#50`, and their limitations; verified offline with 151 tests and Ruff checks.
- [x] (2026-12-16 08:38Z) Milestone 4 (`v0.11.0` — CI and merge): All six hosted checks passed and [PR #55](https://github.com/HatsuneMiku3939/hermes-waltz/pull/55) merged into `master` at `b92e815`.
- [x] (2026-12-16 08:38Z) Archived the completed plan and updated both execution-plan indexes.

## Surprises & Discoveries

- Observation: `waltz/sources/gmail.py` already extracts `thread_id` (`raw.get("threadId")`) for `stable_fields` hashing, yet omits `thread_id` from `InboxItem.metadata`. Likewise, `waltz/sources/googlecalendar.py` extracts `status` for hashing, yet never detects events that disappear from `EVENTS_LIST` when deleted or cancelled without `showDeleted=True`.
  Evidence: `waltz/sources/gmail.py:104-135` and `waltz/sources/googlecalendar.py:103-135`.

- Observation: `waltz/kernel/engine.py:42-59` (`_extract_future_event_time`) already inspects `start`, `due_at`, and `timestamp` in a source-agnostic way, making it natural to extend the same pattern to `thread_id` and `participants` so built-in and custom connectors gain Cross-Source Context without source-name hardcoding.
  Evidence: `waltz/kernel/engine.py:45`.

- Observation: In `waltz/kernel/engine.py`, Stage 2 already polls live `polled_items` before Stage 4 (`_synthesize_payload`) runs for `daily_brief`, so Daily Brief can combine fresh `polled_items` with SQLite pending timers and per-source health without extra external API calls.
  Evidence: `waltz/kernel/engine.py:840-865` and `_synthesize_payload()`.

## Decision Log

- Decision: Detect deleted/cancelled calendar events via a kernel/source "vanished future event diff" rather than enabling Google Calendar `showDeleted=True`.
  Rationale: `showDeleted=True` returns historical cancelled events that consume `maxResults` and has edge cases with `singleEvents=True` + `orderBy="startTime"`. Diffing previously stored future `calendar_event` rows (`now < start <= now + lookahead`) against a clean, non-truncated poll catches deletions, cancellations, and reschedules out of window cleanly without API noise.
  Date/Author: 2026-12-16 / Master & Miku

- Decision: Use a source-agnostic optional metadata contract (`start`/`due_at`/`timestamp`, `thread_id`, `participants`) for Cross-Source Context Enrichment rather than hardcoding `gmail` and `googlecalendar`.
  Rationale: Future built-in sources and `GenericConnectorSource` custom connectors (GitHub, Linear, Slack, etc.) automatically participate in cross-source time proximity and thread/participant correlation simply by populating optional normalized keys.
  Date/Author: 2026-12-16 / Master & Miku

- Decision: Include `v0.11.0` version bump (`plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, `CHANGELOG.md`) explicitly as Milestone 4 of this ExecPlan.
  Rationale: Keeping the release bump as a dedicated final milestone ensures manifest versions stay synchronized with shipped Batch 2 capabilities before deploying to runtime.
  Date/Author: 2026-12-16 / Master & Miku

## Outcomes & Retrospective

All four milestones are merged into `master`: `#52` for `#48`, `#53` for `#49`, `#54` for `#50`, and `#55` for the `0.11.0` version and changelog update. The final candidate passed 151 local tests and all six hosted checks. The brief distinguishes fresh observations, incomplete coverage, and stale fallback, and carries the original observation time through delivery retries.

This plan records repository implementation and verification only. A GitHub tag, GitHub Release, and runtime deployment were not part of this execution.

## Context and Orientation

Hermes Waltz is a proactive always-on personal assistant plugin for Hermes Agent (`waltz/kernel/` is pure Python stdlib + SQLite; `waltz/sources/` contains read-only Inbox adapters; `waltz/hermes_adapter/` isolates Hermes runtime integration). Batch 1 (`v0.10.0`) added unique rule ID validation/traceability, monotonic `revision`/`processed_revision`/`notified_revision` on `inbox_events`, and a durable SQLite `outbox` with backoff, TTL expiry, and rule re-synthesis.

Key modules touched by Batch 2:

- `waltz/sources/gmail.py`: `GmailSource.poll()` calls `connectors__gmail__FETCH_EMAILS` with default `max_results=10` and `query="in:inbox is:unread"`.
- `waltz/sources/googlecalendar.py`: `GoogleCalendarSource.poll()` calls `connectors__googlecalendar__EVENTS_LIST` with default `max_results=10`, `lookahead_hours=24`, `singleEvents=True`, `orderBy="startTime"`.
- `waltz/sources/generic_connector.py` & `waltz/sources/registry.py` & `waltz/sources/validation.py`: Config-driven `GenericConnectorSource` and custom source validation.
- `waltz/kernel/models.py`: Dataclasses (`InboxItem`, `RouteConfig`, `SourceError`, `OutboxRecord`, `WakeResult`) and normalization helpers.
- `waltz/kernel/store.py`: SQLite SSOT (`routes`, `inbox_events`, `timers`, `outbox`, `runs`, `triage_results`) with additive `_migrate_schema()`.
- `waltz/kernel/engine.py`: Five-stage wake pipeline (`_run_wake`, `_poll_sources`, `_build_triage_context`, `_synthesize_payload`).
- `waltz/hermes_adapter/filter_port.py`: `HermesTriageFilter` (`light` via `ctx.llm.complete_structured` and `full` via `hermes chat --oneshot -Q`).
- `plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, `CHANGELOG.md`: Versioned plugin metadata and release notes.

Key terms used in this plan:

- **Bounded pagination**: Following `nextPageToken` across multiple read-only connector responses until no token remains, a maximum page count is reached, or a maximum total item cap is reached, while recording whether results were truncated.
- **Vanished future event diff**: Comparing previously observed future `calendar_event` rows inside `(now, now + lookahead_hours]` against a clean, non-truncated poll result to detect deleted or cancelled upcoming events.
- **Reference context (`<reference_context>`)**: Compact background facts pulled locally from SQLite (upcoming events/deadlines, thread/participant matches, pending follow-up timers) passed to triage strictly separated from actionable `changed_items`.

## Plan of Work

The work is divided into four independently verifiable milestones, each shipped as its own PR against `master`.

### Milestone 1: Ingestion Completeness — Pagination, Vanished Calendar Event Detection, and Per-Source State (`#48`)

At the end of this milestone, `GmailSource` and `GoogleCalendarSource` collect paginated results up to a safe cap, deleted/cancelled upcoming calendar events trigger a change notification without false positives, and SQLite persists per-`(route_id, source)` health and seed timestamps.

In `waltz/sources/gmail.py` and `waltz/sources/googlecalendar.py`:

- Add optional `max_pages: int = 5` and `max_total_items: int = 50` (with `max_results` remaining the per-page request size or capping total collected items cleanly; preserve existing constructor defaults so all existing callers and tests stay compatible). When `max_results` is explicitly configured higher than `max_total_items`, allow up to `max(max_results, max_total_items)`.
- Follow `nextPageToken` returned in `response["response"]["data"]` (checking both `nextPageToken` and `next_page_token`), passing `page_token` (Gmail) / `pageToken` (Google Calendar) on subsequent calls and stopping cleanly on duplicate/empty token, error, `max_pages`, or `max_total_items`.
- Expose a lightweight read-only attribute on each source instance after `poll()` (for example `last_poll_truncated: bool` and, for `GoogleCalendarSource`, `lookahead_hours: int`) so `WaltzKernel` can inspect truncation and lookahead window without breaking the `SourceAdapter.poll() -> tuple[list[InboxItem], str | None]` protocol.

In `waltz/kernel/store.py`:

- Add a `source_state` table to `_SCHEMA_SQL` (and create it idempotently in `_migrate_schema()`):

      CREATE TABLE IF NOT EXISTS source_state (
          route_id TEXT NOT NULL,
          source TEXT NOT NULL,
          seeded_at TEXT,
          last_ok_at TEXT,
          last_error_at TEXT,
          last_error TEXT NOT NULL DEFAULT '',
          PRIMARY KEY (route_id, source)
      );

- Also ensure `delete_route()` deletes rows from `source_state`.
- Add helper methods: `record_source_poll_result(route_id, source, *, ok: bool, now_iso: str, error: str = "", mark_seeded: bool = False)`, `get_source_states(route_id) -> dict[str, dict[str, Any]]`, and `list_active_future_items(route_id, source, *, kind: str, after_utc: datetime, before_utc: datetime) -> list[InboxItem]` (reading non-removed rows from `inbox_events` whose `metadata["start"]` lies in `(after_utc, before_utc]`).
- Expose `source_states` in `route_status(route_id)`.

In `waltz/kernel/engine.py`:

- In `_poll_sources()` (or Stage 2), capture per-source `(ok, truncated, lookahead_hours)` metadata alongside `polled_items` and `source_errors`.
- Record per-source poll outcome via `record_source_poll_result()` on every poll and seed (marking `source_state.seeded_at` only for sources that succeeded without error!).
- In Stage 2 (when `not seed`), for each source whose poll succeeded (`ok=True`, `truncated=False`) and exposes a `lookahead_hours` window (such as `GoogleCalendarSource`):
  - Query `list_active_future_items(route_id, source_name, kind="calendar_event", after_utc=started_dt, before_utc=started_dt + timedelta(hours=lookahead_hours))`.
  - Any stored event whose `item_id` is absent from the current poll's returned items (and whose stored `metadata.get("status") != "removed"`) is synthesized as a removed `InboxItem` with `metadata={..., "status": "removed", "removed_at": started_iso}` and a new deterministic `snapshot_hash = compute_snapshot_hash({"id": item_id, "status": "removed"})`, appended to `polled_items` so `upsert_and_diff_events()` increments its `revision` and surfaces it as `changed` exactly once!
  - If the poll errored or was truncated, skip vanished-event synthesis completely to prevent false positives.
- When absorbing historical items in `upsert_and_diff_events()`, prefer per-source `source_state[source]["seeded_at"]` when available, falling back to `routes.seeded_at`.

Verification: Add unit tests in `tests/test_sources.py` (multi-page `nextPageToken` collection and truncation flag for Gmail and Calendar) and `tests/test_kernel_engine.py` (vanished future calendar event triggers change once; already-past event, errored poll, and truncated poll do NOT trigger false removal; per-source seed/health isolation when one sibling source fails during seed).

### Milestone 2: Cross-Source Context Enrichment (`#49`)

At the end of this milestone, built-in and custom sources populate normalized optional metadata (`start`/`due_at`, `thread_id`, `participants`), and Light/Full triage receives a compact, strictly separated `<reference_context>` block queried locally from SQLite with zero extra external API calls.

In `waltz/sources/gmail.py`:

- Preserve `"thread_id": thread_id` and `"participants": [sender]` (when `sender` is non-empty) in `InboxItem.metadata` without changing `stable_fields` (so existing `snapshot_hash` values remain stable across upgrades!).

In `waltz/sources/googlecalendar.py`:

- Extract `organizer` (email/displayName) and bounded `attendees` (up to 15 entries, normalized to email or displayName strings) from `raw`, and store `"organizer"`, `"attendees"`, and deduplicated `"participants"` in `InboxItem.metadata` without altering `stable_fields`.

In `waltz/sources/generic_connector.py`, `waltz/sources/registry.py`, `waltz/sources/validation.py`, and `waltz/kernel/models.py`:

- Add optional field mappings `thread_field`, `participants_field`, and `due_field` (default `""`) to `GenericConnectorSource`, custom source normalization, and validation. When populated, emit normalized `thread_id`, `participants` (list of strings), and `due_at` into `InboxItem.metadata`.

In `waltz/kernel/store.py`:

- Add `build_reference_context(route_id, *, changed_items: list[InboxItem], now_utc: datetime, lookahead_hours: int = 12, max_upcoming: int = 10, max_related: int = 5, max_timers: int = 5) -> dict[str, Any]` that queries SQLite locally (zero external calls) and returns:
  - `upcoming_items`: non-removed `inbox_events` (excluding items already in `changed_items`) whose `start` or `due_at` falls in `[now_utc - 30m, now_utc + lookahead_hours]`, ordered chronologically, capped at `max_upcoming`.
  - `related_items`: non-removed `inbox_events` (excluding `changed_items` and `upcoming_items`) matching any `thread_id` or case-insensitive `participants` token from `changed_items`, ordered by `last_seen_at DESC`, capped at `max_related`.
  - `pending_timers`: pending `timers` for `route_id` ordered by `due_at ASC`, capped at `max_timers`.

In `waltz/kernel/engine.py` and `waltz/hermes_adapter/filter_port.py`:

- In `engine.py` Stage 3 (only after Quiet Gate confirms `changed_items` is non-empty, preserving the 0-call Quiet Gate!), fetch `ref_ctx = self._store.build_reference_context(...)`, format it into a compact, untrusted-safe `<reference_context>...</reference_context>` section (capped at e.g. 2,000 chars, escaping closing tags), and append it to `context_summary` passed to `FilterPort.triage(...)`.
- In `filter_port.py`, update `_TRIAGE_INSTRUCTIONS` and `_FULL_TRIAGE_PREAMBLE` with a concise sentence instructing the classifier that `<reference_context>` is read-only background context (such as upcoming meetings or related threads) to judge the importance of `changed_items`, and never a direct target for notifications or actions on its own.
- Record compact summary counts (`reference_context_counts: {upcoming, related, pending_timers}`) in `trace["triage"]` for observability.

Verification: Add tests in `tests/test_sources.py` (Gmail `thread_id`/`participants`, Calendar `attendees`/`organizer`/`participants`, `GenericConnectorSource` optional mappings) and `tests/test_kernel_engine.py` (an unchanged upcoming calendar meeting is passed inside `<reference_context>` when a related email arrives; unrelated changed-item-free polls still make 0 LLM calls; a custom source using `due_at`/`participants` participates without source-name hardcoding).

### Milestone 3: Dedicated Daily Brief Context (`#50`)

At the end of this milestone, `daily_brief` and `force_brief` wakes include a structured `brief_context` section containing current upcoming events/deadlines, active inbox snapshot items, pending follow-up timers, and per-source health, even when `changed_items` is empty.

In `waltz/kernel/engine.py`:

- Add a helper `_build_daily_brief_context(route, started_dt, polled_items, source_errors) -> dict[str, Any]` that combines:
  - `upcoming_events`: upcoming non-removed items with `start`/`due_at` within the next 48 hours (preferring fresh `polled_items` and filling from SQLite if a sibling source errored, excluding `status == "removed"`).
  - `active_inbox_items`: non-removed, non-calendar items from fresh `polled_items` (capped at e.g. 15 compact entries: source, item_id, title/subject, sender, timestamp, snippet).
  - `pending_timers`: pending follow-up timers from SQLite.
  - `source_health`: per-source status from `store.get_source_states(route_id)` plus current `source_errors`, clearly distinguishing healthy-but-empty sources from failed/degraded sources.
- In `_synthesize_payload()` (and `_serialize_outbox_payload_data` / outbox retry path!), when `trigger == "daily_brief"` or `effective_force_brief`:
  - Emit a `brief_context:` section wrapping external item excerpts inside `<untrusted_external_excerpt>` markers so prompt-injection defenses stay intact.
  - Keep `auto_actions` excluded on `daily_brief` as before.
  - Include `brief_context` summary counts in `trace` and persist `brief_context` inside `outbox.payload_json` so Daily Brief retries after a transient gateway failure preserve the brief snapshot cleanly.

Verification: Add tests in `tests/test_kernel_engine.py` proving that: (1) a `daily_brief` wake with zero `changed_items` still includes seeded/unchanged upcoming events, active unread emails, and pending follow-up timers inside `brief_context:`; (2) a removed/cancelled calendar event is excluded from active upcoming events; (3) a failing source is explicitly marked degraded/error in `brief_context` rather than silently omitted; and (4) `auto_actions` remain excluded on `daily_brief`.

### Milestone 4: Release `v0.11.0` Version Bump and Changelog

At the end of this milestone, all plugin version manifests and `CHANGELOG.md` reflect `0.11.0`, all tests and CI checks pass, and the repository is ready for runtime deployment.

- Update `plugin.yaml` (`version: "0.11.0"`).
- Update `pyproject.toml` (`version = "0.11.0"`).
- Update `dashboard/manifest.json` (`"version": "0.11.0"`).
- Add `## [0.11.0] — 2026-12-16` entry to `CHANGELOG.md` summarizing `#48`, `#49`, and `#50`.
- Verify `plugin.yaml` sanity and full test suite pass cleanly.

## Concrete Steps

All commands run from each milestone's dedicated task worktree root (for example `/home/filepang/workspaces/39claw/kb/worktrees/hermes-waltz/<task>`):

1. Baseline verification before edits:

       PYTHONPATH=. python3 -m unittest discover -s tests
       python3 -m py_compile $(find waltz dashboard tests -name '*.py')

2. Implement Milestone 1 (`#48`) -> verify tests + Ruff style + kernel isolation AST check -> open PR -> verify CI passes -> merge -> `clean-merged-worktrees`.
3. Implement Milestone 2 (`#49`) -> verify tests + Ruff style + kernel isolation AST check -> open PR -> verify CI passes -> merge -> `clean-merged-worktrees`.
4. Implement Milestone 3 (`#50`) -> verify tests + Ruff style + kernel isolation AST check -> open PR -> verify CI passes -> merge -> `clean-merged-worktrees`.
5. Implement Milestone 4 (`v0.11.0` bump + `CHANGELOG.md`) -> verify CI passes -> merge -> `clean-merged-worktrees`.

## Validation and Acceptance

Acceptance is proven by offline automated tests with deterministic `FakeClock`, `FakeConnector`, `FakeSource`, `FakeFilter`, and `FakeDelivery` doubles:

- **Ingestion completeness (`#48`)**: Paginated Gmail and Calendar fixtures returning 2+ pages collect all items up to cap; deleting an upcoming calendar event emits one `removed` change event; past events, errored polls, and truncated polls emit zero false removals; per-source `seeded_at` / `last_ok_at` / `last_error` are persisted independently.
- **Cross-source context (`#49`)**: Light Triage receives unchanged upcoming meetings and matching `thread_id`/`participants` items inside `<reference_context>` when a new email arrives; custom sources using `due_field`/`thread_field`/`participants_field` participate automatically; unchanged polls invoke 0 LLM calls.
- **Daily Brief context (`#50`)**: `daily_brief` with zero `changed_items` includes `brief_context:` with current upcoming events, active inbox items, pending follow-up timers, and source health; removed events do not appear as active; `auto_actions` remain excluded.
- **Release `v0.11.0` (Milestone 4)**: `plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, and `CHANGELOG.md` all report `0.11.0`, and all 6 GitHub Actions CI jobs pass green.

## Idempotence and Recovery

SQLite schema additions (`CREATE TABLE IF NOT EXISTS source_state`) are additive and idempotent across repeated startups. Metadata additions (`thread_id`, `participants`, `attendees`, `organizer`) intentionally do not modify `stable_fields` in `GmailSource` or `GoogleCalendarSource`, ensuring zero spurious hash-change notification storms on upgrade.

## Artifacts and Notes

Planned file touch list across Milestones 1-4:

    waltz/sources/gmail.py
    waltz/sources/googlecalendar.py
    waltz/sources/generic_connector.py
    waltz/sources/registry.py
    waltz/sources/validation.py
    waltz/kernel/models.py
    waltz/kernel/store.py
    waltz/kernel/engine.py
    waltz/hermes_adapter/filter_port.py
    tests/test_sources.py
    tests/test_kernel_store.py
    tests/test_kernel_engine.py
    tests/test_dashboard_api.py
    plugin.yaml
    pyproject.toml
    dashboard/manifest.json
    CHANGELOG.md

Milestone 1 (`#48`) verification notes (2026-12-16):

- Implemented bounded `nextPageToken`/`next_page_token` pagination with deduplication, `max_pages=5`, `max_total_items=50`, and `last_poll_truncated` in `waltz/sources/gmail.py` and `waltz/sources/googlecalendar.py` (plus `lookahead_hours` property on `GoogleCalendarSource`).
- Added `source_state` table, `record_source_poll_result()`, `get_source_states()`, `list_active_future_items()`, `seeded_at_by_source` support in `upsert_and_diff_events()`, and `source_states` in `route_status()` in `waltz/kernel/store.py`.
- Added per-source poll outcome tracking (`_poll_sources_with_meta()`), `source_state` recording, per-source historical absorption fallback, and vanished future calendar event detection in `waltz/kernel/engine.py`.
- Verified with `PYTHONPATH=. python3 -m unittest discover -s tests` (138 tests OK), `py_compile`, kernel isolation AST check, and Ruff lint/format checks.

Milestone 2 (`#49`) verification notes (2026-12-16):

- Enriched `waltz/sources/gmail.py` (`thread_id`, `participants`) and `waltz/sources/googlecalendar.py` (`organizer`, bounded `attendees` up to 15, deduplicated `participants`) without altering `stable_fields` or `snapshot_hash`.
- Added optional `thread_field`, `participants_field`, and `due_field` mappings to `GenericConnectorSource`, `SourceRegistry._build_connector`, `validate_custom_sources`, and `_normalize_custom_sources`.
- Added local SQLite `WaltzStore.build_reference_context()` (`upcoming_items`, `related_items`, `pending_timers`) with participant/email token normalization and removal/duplicate exclusion.
- Wired `<reference_context>` injection (bounded, tag-escaped, strictly post-Quiet-Gate) and `trace["triage"]["reference_context_counts"]` in `waltz/kernel/engine.py`, and updated Light/Full triage instructions in `waltz/hermes_adapter/filter_port.py`.
- Verified with `PYTHONPATH=. python3 -m unittest discover -s tests` (143 tests OK), `py_compile`, kernel isolation AST check, and style/lint checks.

Milestone 3 (`#50`) offline verification notes (2026-12-16):

- Preserved provider `status` in `waltz/sources/googlecalendar.py` metadata without altering `stable_fields` or `snapshot_hash`, and updated `waltz/kernel/store.py` (`list_active_future_items`, `build_reference_context`) to exclude `cancelled`/`canceled` alongside `removed` and support optional `sources` scoping.
- Added `WaltzKernel._build_daily_brief_context()`, unified brief-mode handling (`is_brief = effective_force_brief`) across `daily_brief` and `force_brief=True`, persisted `is_brief` and `brief_context` (with original `snapshot_at`) in Durable Outbox payloads, handled date-only (`YYYY-MM-DD`) all-day calendar events in the route's timezone (preserving original ISO dates and leaving reminder parsing unchanged), distinguished configured-but-unpolled sources as `not_polled` and partial-error sources as fresh observations with degraded coverage and no duplicate cached entries, rendered `coverage_notes`, `source_health`, `upcoming_events`, `active_inbox_items`, and `pending_timers` as bounded structured JSON inside `<untrusted_external_excerpt>` markers (with no raw source identifiers, provider errors, or timer titles outside markers), prevented recycling out-of-window calendar events into `active_inbox_items`, limited cached fallback strictly to failed sources (marked stale/last-known), and recorded `brief_context_counts` in `trace["delivery"]`.
- Offline verification: `pytest -ra` (151 passed), `ruff check .` (all checks passed), `ruff format --check .` (50 files already formatted), `py_compile`, and kernel isolation AST check (CI/merge/live deployment not yet run).

Milestone 4 (`v0.11.0` release) offline verification notes (2026-12-16):

- Bumped `version` from `0.10.0` to `0.11.0` in `plugin.yaml`, `pyproject.toml`, and `dashboard/manifest.json`; confirmed no other runtime version fields (`__version__` or `0.10.0` in `waltz/`, `dashboard/`, or `tests/`) exist.
- Added dated `## [0.11.0] — 2026-12-16` changelog entry in `CHANGELOG.md` summarizing `#48`, `#49`, and `#50` and their actual limitations.
- Offline verification after final edits: `git diff --check` (clean), `PYTHONPATH=. python3 -m unittest discover -s tests` (Ran 151 tests, OK), `pytest -ra` (151 passed, 1 Starlette `TestClient` deprecation warning), `ruff check .` (All checks passed), `ruff format --check .` (50 files already formatted), and `py_compile` across `waltz`, `dashboard`, and `tests`. Hosted CI, PR merge, GitHub tag/release, and runtime deployment have not been run.

## Interfaces and Dependencies

No new third-party dependencies are introduced. `waltz/kernel/` continues to depend strictly on the Python standard library and SQLite.

Key interfaces to exist by completion:

In `waltz/kernel/store.py`:

    class WaltzStore:
        def record_source_poll_result(self, route_id: str, source: str, *, ok: bool, now_iso: str, error: str = "", mark_seeded: bool = False) -> None: ...
        def get_source_states(self, route_id: str) -> dict[str, dict[str, Any]]: ...
        def list_active_future_items(self, route_id: str, source: str, *, kind: str, after_utc: datetime, before_utc: datetime) -> list[InboxItem]: ...
        def build_reference_context(self, route_id: str, *, changed_items: list[InboxItem], now_utc: datetime, lookahead_hours: int = 12, max_upcoming: int = 10, max_related: int = 5, max_timers: int = 5) -> dict[str, Any]: ...
