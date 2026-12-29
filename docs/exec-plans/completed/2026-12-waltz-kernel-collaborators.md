# Decompose WaltzKernel 6-Mixin Hierarchy into Pure Stage Functions and OutboxDeliverer

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document is maintained in accordance with `.agents/PLANS.md`.

## Purpose / Big Picture

`WaltzKernel` in `waltz/kernel/engine.py` currently inherits from six stage mixins (`_IngestionStageMixin`, `_TriageStageMixin`, `_BriefingStageMixin`, `_PayloadStageMixin`, `_OutboxDrainMixin`, and `_WakeStageMixin`). Although the code is split across six files, at runtime all six mixins share one mutable `self` namespace and depend on cross-mixin `if TYPE_CHECKING:` method stubs to satisfy strict typing. In addition, `waltz/kernel/wake_stages.py` mixes Stage 2 ingestion with Stage 3 triage execution (including a 132-line `_run_triage_stage` method that exceeds the 120-line function ceiling), and `waltz/kernel/outbox_drain.py` duplicates delivery-recording and retry-scheduling logic between initial delivery and retry delivery.

After this plan is complete, `WaltzKernel` will have zero mixin base classes (`WaltzKernel.__mro__ == (WaltzKernel, object)`), zero cross-mixin `TYPE_CHECKING` stubs, and zero cross-module private imports across `waltz/kernel/` pipeline modules. Stateless pipeline stages will live as plain public module functions in their natural domain modules (`ingestion.py`, `triage.py`, `briefing.py`, `payload.py`, and `wake_trace.py`), `wake_stages.py` will be removed, and the stateful outbox delivery subsystem will be encapsulated in a single explicit collaborator class `OutboxDeliverer(store, *, delivery_adapter, clock)` in `waltz/kernel/outbox_drain.py`. Every milestone adds pinpoint safety-net characterization tests before refactoring, preserves all public `WaltzKernel` signatures and runtime semantics, and concludes with a full documentation drift pass so architecture and testing docs accurately describe the resulting layout.

A contributor can verify the outcome by running `make check`, `pytest -rs`, `tests/waltz/kernel/test_import_graph.py`, and checking that `WaltzKernel.__mro__` contains only `(WaltzKernel, object)` with zero remaining `_*Mixin` classes in `waltz/kernel/` (outside `waltz/kernel/store/`).

## Progress

- [x] (2026-12-29 10:45Z) Completed independent architectural audit of `WaltzKernel`, all six mixins, import DAG constraints, external callers, and private test seams on `master` (`607b15a`).
- [x] (2026-12-29 10:45Z) Authored self-contained ExecPlan at `docs/exec-plans/active/waltz-kernel-collaborators.md`.
- [x] (2026-12-29 10:55Z) Milestone 1 (PR 1): Pinpoint safety-net tests, leaf symbol promotions (`schedule.parse_hhmm`, `models.parse_triggered_reminders`, `wake_trace` leaf consolidation), and removal of `_BriefingStageMixin` and `_PayloadStageMixin`.
- [x] (2026-12-29 11:05Z) Milestone 2 (PR 2): Pinpoint safety-net tests, Stage 2 (`ingestion.py`) and Stage 3 (`triage.py`) domain consolidation, decomposition of `_run_triage_stage` below 120 LOC, and retirement of `waltz/kernel/wake_stages.py`.
- [x] (2026-12-29 11:15Z) Milestone 3 (PR 3): Pinpoint safety-net tests, extraction of `OutboxDeliverer` collaborator with unified `_attempt_outbox_delivery`, reduction of `WaltzKernel` to a thin orchestrator facade (`__mro__ == (WaltzKernel, object)`), `compat/test_07_e2e_fake_llm.py` cleanup, documentation drift updates across `docs/`, and archiving of this ExecPlan.

## Surprises & Discoveries

- Observation: Two hidden reverse import edges would create runtime import cycles if `wake_stages.py` Stage 2 code were moved directly into `ingestion.py`.
  Evidence: `waltz/kernel/wake_trace.py` currently imports `summarize_trace_timer` from `waltz/kernel/payload.py` (even though `payload.py` never calls it), and `wake_stages.py::_evaluate_due_reminders` imports `_deserialize_triggered_reminders` from `waltz/kernel/payload.py`. Connecting `ingestion.py -> wake_trace.py` or `ingestion.py -> payload.py` would close the cycle `ingestion -> wake_trace/payload -> briefing -> ingestion`. Moving `summarize_trace_timer` to `wake_trace.py` and promoting `parse_triggered_reminders` to `models.py` breaks both edges cleanly.

- Observation: `waltz/hermes_adapter/` and `dashboard/` have zero private `kernel._*` accesses; only 14 private access sites exist across `tests/` and `compat/`.
  Evidence: AST scan on `607b15a` found 7 `kernel._build_daily_brief_context` calls, 2 `WaltzKernel._build_compact_wake_trigger` calls, 1 `WaltzKernel._compute_digest_hash` call, 1 `e2e.runtime.kernel._delivery_adapter` access in `compat/test_07_e2e_fake_llm.py:963` (where `e2e.runtime.delivery_adapter` already holds the identical instance), and 3 private helper imports in `test_briefing.py`, `test_outbox_drain.py`, and `test_payload.py`. Both `WaltzKernel._deliver` and `_IngestionStageMixin._poll_sources` have zero callers across the entire repository.

- Observation: `waltz/kernel/wake_stages.py::_run_triage_stage` is currently 132 LOC (exceeding the 120 LOC function ceiling), and `waltz/kernel/outbox_drain.py` is 745 LOC (close to the 800 LOC file ceiling) due to duplicated delivery-recording logic between `_deliver_enqueued_outbox_record` and `_deliver_due_outbox_record`.
  Evidence: Direct line count and static audit on `master` (`607b15a`).

## Decision Log

- Decision: Use a hybrid 3-tier design (pure/module functions for stateless stages, one `OutboxDeliverer` collaborator class for the stateful outbox subsystem, and a thin `WaltzKernel` orchestrator) instead of converting each of the 6 mixins 1:1 into 6 classes.
  Rationale: `_TriageStageMixin`, `_PayloadStageMixin`, `_IngestionStageMixin`, and `_BriefingStageMixin` hold no mutable state of their own and execute linearly once per wake. Wrapping them in 1-2 method classes adds boilerplate without improving cohesion and diverges from `waltz/kernel/sandbox.py`, which already calls `triage.py` and `payload.py` module functions directly. Conversely, the outbox subsystem shares three fixed infrastructure ports (`store`, `delivery_adapter`, `clock`) across four distinct entry points (`drain_pending_locked`, `handle_retry_only_wake`, `execute_delivery_stage`, `render_payload`) and deep internal helpers, so binding those ports in `OutboxDeliverer` eliminates prop drilling and removes all 8 `TYPE_CHECKING` stubs in `outbox_drain.py`.
  Date/Author: 2026-12-29 / Maintainer & Carbon Architecture Audit

- Decision: Retire `waltz/kernel/wake_stages.py` by moving Stage 2 ingestion into `waltz/kernel/ingestion.py`, Stage 3 triage into `waltz/kernel/triage.py`, and seed/silent finalization into `waltz/kernel/engine.py`.
  Rationale: `wake_stages.py` is a grab-bag of Stage 2 and Stage 3 code that duplicates domain boundaries already documented in `docs/design/001-architecture.md`. Returning each stage to its domain module keeps every module under 660 LOC, removes a redundant file, and aligns the filesystem with the five-stage pipeline diagram.
  Date/Author: 2026-12-29 / Maintainer & Carbon Architecture Audit

- Decision: Embed pinpoint safety-net characterization tests as the first commit of each PR rather than adding a separate 4th safety-net-only PR.
  Rationale: Existing kernel tests already cover broad happy-path flows; only the specific refactoring seams (brief sanitization caps, `run_triage_stage` 4-way outcomes, `register_sources` dynamic visibility, `bind_route(seed=True)` lock release, `_deliver_with_error` 300-char formatting, and initial vs. retry delivery parity) need explicit pre-refactor characterization. Placing each safety-net commit immediately before the refactor commit in the same PR keeps review scope tight and bisect-friendly.
  Date/Author: 2026-12-29 / Maintainer

- Decision: Keep `WaltzKernel` as the sole owner of per-route non-reentrant `threading.Lock` instances and dynamic `_sources_by_route` registration.
  Rationale: `bind_route` acquires a per-route lock with `timeout=10.0` and must release it in `finally:` before running a `seed=True` wake to avoid deadlock; `wake_route` and `drain_pending_outbox` acquire with `blocking=False` and return `SKIPPED_LOCKED`. Keeping lock acquisition strictly in `engine.py` guarantees collaborators can never deadlock on re-entry. Passing an immutable `adapters = tuple(self._sources_by_route.get(route_id, ()))` snapshot per wake guarantees `register_sources()` updates take effect immediately while preventing torn reads mid-wake.
  Date/Author: 2026-12-29 / Maintainer & Carbon Architecture Audit

## Outcomes & Retrospective

- **Milestone 1 (PR #213, `4597cb8`):** Promoted `schedule.parse_hhmm`, `models.parse_triggered_reminders`, and consolidated `wake_trace` helpers (`summarize_trace_timer`, `build_outbox_drain_trace`, `record_wake_outcome`, `mark_triggered_reminders`) to break reverse import edges; removed `_BriefingStageMixin` and `_PayloadStageMixin`, eliminating 10 private cross-module imports from `briefing.py` into `payload.py` and 6 `TYPE_CHECKING` stubs in `outbox_drain.py`.
- **Milestone 2 (PR #214, `5ab9e4a`):** Consolidated Stage 2 ingestion into `waltz/kernel/ingestion.py` and Stage 3 triage (`TriageStageOutcome`, decomposed `run_triage_stage`) into `waltz/kernel/triage.py`, removed `_IngestionStageMixin`, `_TriageStageMixin`, and `_WakeStageMixin`, retired `waltz/kernel/wake_stages.py`, and merged `tests/waltz/kernel/test_wake_stages.py` into `tests/waltz/kernel/test_ingestion.py`.
- **Milestone 3 (PR 3):** Extracted concrete `OutboxDeliverer` collaborator in `waltz/kernel/outbox_drain.py` with unified `_attempt_outbox_delivery` and shared `_unpack_stored_outbox_envelope`, reduced `WaltzKernel` to a pure orchestrator (`WaltzKernel.__mro__ == (WaltzKernel, object)`) with zero mixins and zero cross-mixin `TYPE_CHECKING` stubs, migrated `compat/test_07_e2e_fake_llm.py` to `e2e.runtime.delivery_adapter`, and updated `docs/design/001-architecture.md`, `009-item-lifecycle-and-status-contract.md`, `011-triage-sandbox.md`, `docs/prd/003-sources-triage-automation.md`, and `docs/testing/acceptance-criteria.md`.
- **Retrospective:** Embedding pinpoint safety-net characterization tests as the first commit of each milestone PR made behavior parity straightforward to verify, and pre-checking function LOC limits caught two >120 LOC regressions (`_execute_delivery_stage` in M1 and `_run_wake` in M2) before merge.

## Context and Orientation

Hermes Waltz separates its pure Python and SQLite workflow engine (`waltz/kernel/`) from Hermes runtime integration (`waltz/hermes_adapter/`) and read-only source connectors (`waltz/sources/`). Every module under `waltz/kernel/` must use only the Python standard library and sibling `waltz.kernel.*` modules; it must never import `hermes_cli`, `gateway`, `fastapi`, `waltz.hermes_adapter`, or `waltz.sources`. A test at `tests/waltz/kernel/test_import_graph.py` enforces that the runtime import graph across `waltz/` is strictly acyclic.

At commit `607b15a`, the kernel pipeline modules and their line counts are:

    waltz/kernel/engine.py        (461 LOC) - WaltzKernel class inheriting 6 mixins, per-route locks, bind_route, wake_route, render_outbox_payload, _deliver_with_error
    waltz/kernel/ingestion.py     (230 LOC) - SourcePollOutcome, vanished/deleted synthesis, refetch helpers, _IngestionStageMixin
    waltz/kernel/triage.py        (236 LOC) - build_triage_context, filter_source_scoped_rules, _call_filter_triage, _TriageStageMixin
    waltz/kernel/briefing.py      (668 LOC) - Daily brief sanitization helpers and _BriefingStageMixin
    waltz/kernel/payload.py       (709 LOC) - PayloadSynthesisInput, synthesize_payload, compute_digest_hash, outbox codec, _PayloadStageMixin
    waltz/kernel/outbox_drain.py  (745 LOC) - _OutboxDrainMixin with 8 TYPE_CHECKING stubs, initial + retry delivery, backoff calculation
    waltz/kernel/wake_stages.py   (631 LOC) - _WakeStageMixin with 4 TYPE_CHECKING stubs, Stage 2 ingest/refetch/reminders, Stage 3 _run_triage_stage (132 LOC)
    waltz/kernel/wake_trace.py    (108 LOC) - build_initial_wake_trace, build_triage_ran_trace
    waltz/kernel/models.py        - Domain dataclasses and duration/remind_before helpers
    waltz/kernel/schedule.py      - Timezone, AllDaySchedule, upcoming sort key helpers
    waltz/kernel/scheduler.py     - WaltzScheduler and _parse_hhmm

Repository quality gates enforced in CI and local checks require:

1. `ruff check .` and `ruff format --check .` clean.
2. `mypy` clean under strict settings.
3. `tests/waltz/kernel/test_import_graph.py` passes (acyclic runtime imports).
4. Every module under `waltz/` (except `__init__.py` and `ports.py`) has a 1:1 mirror test file at `tests/waltz/<pkg>/test_<mod>.py`.
5. Every file stays at or below 800 LOC, every function stays at or below 120 LOC, and no new cross-module private (`_`-prefixed) imports are introduced.

When working in a fresh git worktree, bootstrap a Python 3.12 virtualenv first because worktrees do not inherit `.venv/`:

    uv venv --python 3.12 .venv
    uv pip install --python .venv/bin/python --group dev

## Plan of Work

The refactor lands across three independently mergeable milestones (3 PRs). Each milestone starts by adding pinpoint characterization tests for the seams it will change, verifies those tests pass against the existing implementation, applies the refactor, and updates affected tests.

### Milestone 1 (PR 1): Leaf Promotions and Removal of `_BriefingStageMixin` and `_PayloadStageMixin`

First, add pinpoint safety-net characterization tests before changing production code. In `tests/waltz/kernel/test_briefing.py`, verify `sanitize_brief_sections_for_payload` (or existing brief sanitization path) enforces each section cap (`upcoming`, `inbox`, `timers`, `sources`, `coverage_notes`) and drops malformed entries. In `tests/waltz/kernel/test_payload.py`, verify `build_compact_wake_trigger` formatting across all combinations of `urgency` (present, blank, None) and `is_retry` (`True`, `False`). Confirm the new tests pass on the unmodified code.

Next, remove the two reverse import edges and clean up leaf helpers so downstream modules form a strict DAG:

1. In `waltz/kernel/schedule.py`, promote `parse_hhmm` from `waltz/kernel/scheduler.py` (move `_parse_hhmm` to public `parse_hhmm` in `schedule.py` and import `parse_hhmm` in `scheduler.py` and `wake_stages.py`).
2. In `waltz/kernel/models.py`, add public `parse_triggered_reminders(raw: Any) -> list[tuple[str, str, list[int]]]` (moved from `payload._deserialize_triggered_reminders`) and use it in `payload.py` and `wake_stages.py`.
3. In `waltz/kernel/wake_trace.py`, move `summarize_trace_timer` out of `payload.py` into `wake_trace.py` (breaking the `wake_trace -> payload` edge), move `build_outbox_drain_trace` out of `outbox_drain.py` into `wake_trace.py`, and add shared pure/store trace helpers `record_wake_outcome(...)` and `mark_triggered_reminders(...)` that both `engine.py` and `outbox_drain.py` can call without cross-mixin stubs.

Then convert the two stateless leaf mixins into public module functions:

1. In `waltz/kernel/briefing.py`, remove `_BriefingStageMixin` and expose public module functions `build_daily_brief_context(store, route, now_utc, *, polled_items, source_errors, poll_outcomes=None, configured_sources=None) -> dict[str, Any]`, `summarize_brief_context_counts(brief_context) -> dict[str, int]`, and `sanitize_brief_sections_for_payload(brief_context) -> dict[str, list[Any]]`. Update `payload.py` to call `sanitize_brief_sections_for_payload` instead of importing 10 private `_DAILY_BRIEF_MAX_*` and `_sanitize_brief_*` symbols.
2. In `waltz/kernel/payload.py`, remove `_PayloadStageMixin` and expose public module function `build_compact_wake_trigger(*, route_id, trigger, outbox_id, urgency=None, is_retry=False) -> str`. Update `engine.py` and `outbox_drain.py` to call `synthesize_payload`, `compute_digest_hash`, and `build_compact_wake_trigger` directly.
3. In `waltz/kernel/engine.py`, remove `_BriefingStageMixin`, `_PayloadStageMixin`, and the unused `_extract_future_event_time` re-export.
4. Migrate all 11 affected test call sites to the public module functions: `tests/waltz/kernel/test_lifecycle.py` (lines 273, 284), `tests/waltz/kernel/test_schedule.py` (lines 334, 349, 363), `tests/waltz/sources/test_lifecycle_normalization.py` (line 554), `tests/waltz/sources/test_time_normalization.py` (line 379), `tests/waltz/kernel/test_payload.py` (lines 462, 476), `tests/waltz/kernel/test_engine.py` (line 625), and `tests/waltz/kernel/test_briefing.py` (line 750, using `schedule.extract_remind_before_target`). Update `tests/waltz/kernel/test_outbox_drain.py` if `build_outbox_drain_trace` moved to `wake_trace.py`.

### Milestone 2 (PR 2): Domain Consolidation of Stage 2 (`ingestion.py`) and Stage 3 (`triage.py`), and Retirement of `wake_stages.py`

First, add pinpoint safety-net characterization tests before moving Stage 2 and Stage 3 code:

1. In `tests/waltz/kernel/test_triage.py` (or `test_engine.py`), add characterization coverage for all four triage stage outcomes (`bypassed` for `daily_brief`/`followup`, `notify` with `remind_before` persistence and `trace["triage"]` fields, `silent` committing `triaged_silent` while still persisting `remind_before`, and `error` recording `TRIAGE_ERROR` without committing items).
2. In `tests/waltz/kernel/test_engine.py`, add a characterization test proving that calling `kernel.register_sources(route_id, new_adapters)` after `WaltzKernel.__init__` is immediately observed by the next `wake_route()` call.

Confirm these tests pass before editing production code.

Then consolidate Stage 2 and Stage 3 into their domain modules and retire `wake_stages.py`:

1. In `waltz/kernel/ingestion.py`:
   - Remove `_IngestionStageMixin` (deleting dead `_poll_sources`).
   - Promote `IngestStageResult` (from `wake_stages._IngestStageResult`) and `REMIND_BEFORE_GRACE_MINUTES`.
   - Expose public `poll_sources_with_meta(adapters: Sequence[SourceAdapter]) -> tuple[list[InboxItem], list[SourceError], list[SourcePollOutcome]]`.
   - Move vanished-item resolution (`_resolve_vanished_items`), due-reminder evaluation (`_evaluate_due_reminders`), and Stage 2 orchestration (`run_ingest_stage(store, route, adapters, *, trigger, started_dt, started_iso, seed, due_timers) -> IngestStageResult`) from `wake_stages.py` into `ingestion.py`, keeping each function under 120 LOC and the file under 550 LOC.
2. In `waltz/kernel/triage.py`:
   - Remove `_TriageStageMixin` and promote `call_filter_triage`.
   - Define frozen dataclass `TriageStageOutcome(status: Literal["bypassed", "notify", "silent", "error"], decision: TriageDecision | None = None, error_detail: str = "")`.
   - Move Stage 3 triage execution and `_persist_triage_remind_before` from `wake_stages.py` into `triage.py` as `run_triage_stage(store, filter_port, route, ingest, *, trigger, started_dt, started_iso, effective_force_brief) -> TriageStageOutcome`.
   - Decompose the 132-line `_run_triage_stage` into small focused helpers (under 75 LOC each): bypass check, reference-context + FilterPort invocation, reminder persistence, and trace update. `run_triage_stage` must not call `clock`, `_record_wake_outcome`, or `_mark_triggered_reminders`; instead, `WaltzKernel._run_wake` inspects `TriageStageOutcome.status` to finalize `TRIAGED_SILENT` or `TRIAGE_ERROR` via `wake_trace.record_wake_outcome`.
3. In `waltz/kernel/engine.py`:
   - Remove `_IngestionStageMixin`, `_TriageStageMixin`, and `_WakeStageMixin` from `WaltzKernel`.
   - Move `_finalize_seed_wake` and `_finalize_silent_wake` into `engine.py` (using `wake_trace.record_wake_outcome`).
   - Inside `_run_wake` (under the per-route lock), snapshot `adapters = tuple(self._sources_by_route.get(route_id, ()))` once and pass it into `run_ingest_stage` and the delivery stage.
4. Delete `waltz/kernel/wake_stages.py`. Move the two unit tests in `tests/waltz/kernel/test_wake_stages.py` (`test_build_vanished_refetch_fallback_bounds_error_and_synthesizes_items` and `test_apply_refetch_result_reconciles_refetched_deleted_and_vanished_items`) into `tests/waltz/kernel/test_ingestion.py`, delete `tests/waltz/kernel/test_wake_stages.py`, and add direct unit tests for `run_triage_stage` and `TriageStageOutcome` in `tests/waltz/kernel/test_triage.py`.

### Milestone 3 (PR 3): `OutboxDeliverer` Collaborator, Pure `WaltzKernel` Orchestrator, and Documentation Drift Cleanup

First, add pinpoint safety-net characterization tests before extracting `OutboxDeliverer` and unifying initial/retry delivery:

1. In `tests/waltz/kernel/test_engine.py`:
   - Verify `bind_route(config, seed=True)` releases the per-route lock before executing the seed wake (no deadlock) and that a concurrent `wake_route` while `bind_route` holds the lock returns `SKIPPED_LOCKED`.
   - Verify `_deliver_with_error` (via a failing `DeliveryAdapter`) collapses whitespace and bounds exception details to 300 characters, and records the expected error string when `deliver()` returns `False`.
2. In `tests/waltz/kernel/test_outbox_drain.py`:
   - Verify exact state parity for initial delivery failure (`attempts=0 -> 1`, next backoff, pending status, `runs.trace_json` delivery fields), retry delivery failure (`attempts=k -> k+1`), max-attempt/TTL expiry (`expired`), and delivery success (`sent`, `triggered_reminders` marked, timers marked done).

Confirm these tests pass before editing production code.

Then complete the collaborator extraction and orchestrator simplification:

1. In `waltz/kernel/outbox_drain.py`:
   - Promote `compute_outbox_retry_schedule` to public.
   - Replace `_OutboxDrainMixin` and all 8 `TYPE_CHECKING` stubs with concrete class `OutboxDeliverer`:
     - `__init__(self, store: WaltzStore, *, delivery_adapter: DeliveryAdapter | None, clock: Clock)`
     - Private `_deliver_with_error(self, route_id: str, prompt: str, *, session_key: str) -> tuple[bool, str]` (moved from `engine.py`, preserving exact 300-char whitespace-normalized error formatting).
     - Unified internal `_attempt_outbox_delivery(...)` helper shared by both initial enqueued delivery and due retry delivery, eliminating ~130 LOC of duplicated recording/backoff code while preserving identical backoff arithmetic and trace shapes.
     - Public methods: `drain_pending_locked(self, route: RouteConfig, *, started_dt: datetime, started_iso: str) -> dict[str, Any]`, `handle_retry_only_wake(self, route: RouteConfig, *, started_dt: datetime, started_iso: str) -> WakeResult`, `execute_delivery_stage(self, route: RouteConfig, ingest: IngestStageResult, *, adapters: Sequence[SourceAdapter], trigger: str, started_dt: datetime, started_iso: str, effective_force_brief: bool, triage_decision: TriageDecision | None) -> WakeResult`, and `render_payload(self, outbox_id: int, *, route_id: str | None = None, session_key: str | None = None) -> dict[str, Any]`.
   - Keep `outbox_drain.py` under 650 LOC and every method under 120 LOC.
2. In `waltz/kernel/engine.py`:
   - Remove `_OutboxDrainMixin` from `WaltzKernel` so `class WaltzKernel:` inherits only from `object`.
   - Instantiate `self._outbox = OutboxDeliverer(store, delivery_adapter=delivery_adapter, clock=self._clock)` in `WaltzKernel.__init__`.
   - Delegate `drain_pending_outbox` (acquiring non-blocking route lock), `render_outbox_payload`, `bind_route` pre-drain, and `_run_wake` pre-drain / Stage 5 delivery to `self._outbox`.
   - Delete dead `WaltzKernel._deliver` and `_deliver_with_error` (now owned by `OutboxDeliverer`).
   - Keep `engine.py` under 300 LOC.
3. Update `compat/test_07_e2e_fake_llm.py:963` from `e2e.runtime.kernel._delivery_adapter` to `e2e.runtime.delivery_adapter` (the identical public instance on `WaltzPluginRuntime`). Add direct unit tests for `OutboxDeliverer` in `tests/waltz/kernel/test_outbox_drain.py`.
4. **Documentation Drift Pass (mandatory before closing Milestone 3):**
   - `docs/design/001-architecture.md`: Update the `Layered Repository Layout` tree and pipeline narrative to reflect the current module layout—add `triage_prompts.py`, `sandbox_tools.py`, `tools_common.py`, `tools_config.py`, `store/reference_context.py`, `wake_trace.py`, `outbox_drain.py` (`OutboxDeliverer`), update `engine.py` (thin orchestrator, zero mixins), `ingestion.py` (Stage 2), `triage.py` (Stage 3), and verify no stale references to `wake_stages.py` or `_*StageMixin` remain.
   - `docs/design/009-item-lifecycle-and-status-contract.md`: Update references from `waltz/kernel/wake_stages.py` (`_evaluate_due_reminders`, `_persist_triage_remind_before`) to `waltz/kernel/ingestion.py` and `waltz/kernel/triage.py`.
   - `docs/design/011-triage-sandbox.md`: Update `_TriageStageMixin._build_triage_context` and `_PayloadStageMixin._synthesize_payload` references to `triage.build_triage_context` and `payload.synthesize_payload`.
   - `docs/testing/acceptance-criteria.md`: Update `SRC-AC-003` (line 27) test path to remove the deleted `tests/waltz/kernel/test_wake_stages.py` (now consolidated in `tests/waltz/kernel/test_ingestion.py`).
   - Move this ExecPlan from `docs/exec-plans/active/waltz-kernel-collaborators.md` to `docs/exec-plans/completed/2026-12-waltz-kernel-collaborators.md` (updating `docs/exec-plans/active/README.md` and `docs/exec-plans/completed/README.md` if applicable) once all three PRs are merged and verified.

## Concrete Steps

For each milestone, create a fresh task branch from `origin/master` and run all checks from the repository root using the worktree's `.venv`:

    git fetch origin
    git checkout -b refactor/<milestone-branch> origin/master

After adding safety-net tests and after completing the milestone implementation, run:

    PATH="$PWD/.venv/bin:$PATH" make check PYTHON="$PWD/.venv/bin/python" RUFF="$PWD/.venv/bin/ruff" MYPY="$PWD/.venv/bin/mypy"
    .venv/bin/python -m pytest -rs
    .venv/bin/python -m pytest -rs tests/waltz/kernel/test_import_graph.py

Expected result on Milestone 3 completion:

    All checks passed!
    Success: no issues found in <N> source files
    526+ passed, 2 skipped (Hermes core modules not installed in standalone dev venv)

Verify structural acceptance directly via Python:

    .venv/bin/python -c "from waltz.kernel.engine import WaltzKernel; assert WaltzKernel.__mro__ == (WaltzKernel, object), WaltzKernel.__mro__; print('MRO OK:', WaltzKernel.__mro__)"
    git grep -n 'TYPE_CHECKING' waltz/kernel/

Expected output: `MRO OK: (<class 'waltz.kernel.engine.WaltzKernel'>, <class 'object'>)` and zero cross-mixin `TYPE_CHECKING` method stubs under `waltz/kernel/`.

## Validation and Acceptance

Each PR must pass all of the following before merging with a merge commit (`gh pr merge --merge`):

1. `make check` exits 0 (`ruff check .`, `ruff format --check .`, `mypy`, desktop plugin checks and Node tests, dashboard syntax check, `pytest`).
2. `python -m pytest -rs` passes with zero failures and no unexpected skips beyond the 2 Hermes-core-only tests in `test_profile_scope.py`.
3. `tests/waltz/kernel/test_import_graph.py` passes (acyclic runtime import graph and pure Python + SQLite kernel boundary).
4. GitHub Actions CI passes all 8 checks, including the Hermes Compat & Fake-LLM suites (which execute `compat/test_07_e2e_fake_llm.py`).
5. No file under `waltz/kernel/` exceeds 800 LOC, no refactored function exceeds 120 LOC, every kernel module has a matching `tests/waltz/kernel/test_<mod>.py` mirror test, and zero cross-module private imports exist between kernel pipeline modules.
6. After Milestone 3 merges, `docs/design/001-architecture.md`, `docs/design/009-item-lifecycle-and-status-contract.md`, `docs/design/011-triage-sandbox.md`, and `docs/testing/acceptance-criteria.md` contain zero stale references to `wake_stages.py` or removed `_*StageMixin` classes.

## Idempotence and Recovery

All three milestones are pure code-structure refactors with zero SQLite schema migrations and zero on-disk runtime state changes. If any milestone fails CI or introduces a regression, it can be safely reverted with a single `git revert -m 1 <merge-commit>` without affecting database compatibility or prior milestones. Because each PR places its safety-net characterization tests in a dedicated first commit, reviewers and contributors can also run `git checkout HEAD~1 -- waltz/` locally to confirm the new characterization tests pass identically before and after the refactor.

## Artifacts and Notes

Target runtime import DAG (strictly top-down, zero cycles):

    Layer 0 (Leaves)       : models, lifecycle, schedule (parse_hhmm), ports, formatting
    Layer 1 (Store/Trace)  : store/*, wake_trace (summarize_trace_timer, build_outbox_drain_trace, record_wake_outcome, mark_triggered_reminders), scheduler
    Layer 2 (Stages)       : ingestion, briefing, triage, payload, sandbox
    Layer 3 (Collaborator) : outbox_drain (OutboxDeliverer)
    Layer 4 (Orchestrator) : engine (WaltzKernel)

Projected steady-state file sizes (ceiling: 800 LOC):

    waltz/kernel/engine.py       ~235 LOC
    waltz/kernel/ingestion.py    ~480 LOC
    waltz/kernel/triage.py       ~365 LOC
    waltz/kernel/briefing.py     ~655 LOC
    waltz/kernel/payload.py      ~615 LOC
    waltz/kernel/outbox_drain.py ~590 LOC
    waltz/kernel/wake_trace.py   ~175 LOC
    waltz/kernel/wake_stages.py  (deleted)

## Interfaces and Dependencies

Key public interfaces to exist after Milestone 3:

In `waltz/kernel/schedule.py`:

    def parse_hhmm(value: str) -> tuple[int, int]: ...

In `waltz/kernel/models.py`:

    def parse_triggered_reminders(raw: Any) -> list[tuple[str, str, list[int]]]: ...

In `waltz/kernel/wake_trace.py`:

    def summarize_trace_timer(timer: TimerRecord) -> dict[str, Any]: ...
    def build_outbox_drain_trace(*, triage_mode: str, due_timers: list[TimerRecord], delivery_fields: dict[str, Any]) -> dict[str, Any]: ...
    def record_wake_outcome(store: WaltzStore, ...) -> WakeResult: ...
    def mark_triggered_reminders(store: WaltzStore, route_id: str, triggered_reminders: list[tuple[str, str, list[int]]]) -> None: ...

In `waltz/kernel/briefing.py`:

    def build_daily_brief_context(store: WaltzStore, route: RouteConfig, now_utc: datetime, *, polled_items: list[InboxItem], source_errors: list[SourceError], poll_outcomes: list[SourcePollOutcome] | None = None, configured_sources: Sequence[SourceAdapter] | None = None) -> dict[str, Any]: ...
    def summarize_brief_context_counts(brief_context: dict[str, Any]) -> dict[str, int]: ...
    def sanitize_brief_sections_for_payload(brief_context: dict[str, Any]) -> dict[str, list[Any]]: ...

In `waltz/kernel/payload.py`:

    def build_compact_wake_trigger(*, route_id: str, trigger: str, outbox_id: int, urgency: str | None = None, is_retry: bool = False) -> str: ...

In `waltz/kernel/ingestion.py`:

    @dataclass
    class IngestStageResult: ...
    def poll_sources_with_meta(adapters: Sequence[SourceAdapter]) -> tuple[list[InboxItem], list[SourceError], list[SourcePollOutcome]]: ...
    def run_ingest_stage(store: WaltzStore, route: RouteConfig, adapters: Sequence[SourceAdapter], *, started_dt: datetime, started_iso: str, seed: bool, due_timers: list[TimerRecord]) -> IngestStageResult: ...

In `waltz/kernel/triage.py`:

    @dataclass(frozen=True)
    class TriageStageOutcome:
        status: Literal["bypassed", "notify", "silent", "error"]
        decision: TriageDecision | None = None
        error_detail: str = ""

    def run_triage_stage(store: WaltzStore, filter_port: FilterPort | None, route: RouteConfig, ingest: IngestStageResult, *, trigger: str, started_dt: datetime, effective_force_brief: bool) -> TriageStageOutcome: ...

In `waltz/kernel/outbox_drain.py`:

    def compute_outbox_retry_schedule(record: OutboxRecord, attempt_finished_dt: datetime) -> tuple[int, datetime, bool]: ...

    class OutboxDeliverer:
        def __init__(self, store: WaltzStore, *, delivery_adapter: DeliveryAdapter | None, clock: Clock) -> None: ...
        def drain_pending_locked(self, route: RouteConfig, now_dt: datetime, *, ignore_backoff: bool = False) -> list[WakeResult]: ...
        def handle_retry_only_wake(self, route: RouteConfig, *, started_dt: datetime, started_iso: str) -> WakeResult: ...
        def execute_delivery_stage(self, route: RouteConfig, ingest: IngestStageResult, *, adapters: Sequence[SourceAdapter], trigger: str, started_dt: datetime, started_iso: str, local_date: str, effective_force_brief: bool, triage_decision: TriageDecision | None) -> WakeResult: ...
        def render_payload(self, outbox_id: int, *, route_id: str | None = None, session_key: str | None = None) -> dict[str, Any]: ...

In `waltz/kernel/engine.py`:

    class WaltzKernel:
        # Inherits only from object; owns per-route locks, dynamic _sources_by_route, and self._outbox: OutboxDeliverer.
        # Preserves all existing public methods and signatures verbatim.
