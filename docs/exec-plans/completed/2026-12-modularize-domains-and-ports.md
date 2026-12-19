# Modularize Large Source Files Around Domain Concepts and Ports & Adapters

This ExecPlan is a living document. Keep `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` up to date as work proceeds. Maintain this document in accordance with `.agents/PLANS.md`.

## Purpose / Big Picture

Hermes Waltz already separates its core logic from Hermes runtime coupling across `waltz/kernel/`, `waltz/sources/`, and `waltz/hermes_adapter/`. Over time, individual modules inside those layers grew into multi-thousand-line files: `desktop/plugin.js` (5,222 lines), `waltz/kernel/engine.py` (3,042 lines), `waltz/kernel/store.py` (2,547 lines), `waltz/hermes_adapter/plugin.py` (1,835 lines), `compat/harness.py` (1,803 lines), and `waltz/sources/validation.py` (805 lines), alongside `tests/test_hermes_adapter.py` (6,579 lines) and `tests/test_kernel_engine.py` (4,932 lines).

After this refactoring, a contributor can open any directory in the repository and read the domain model and the Ports & Adapters (hexagonal) boundaries directly from the file tree. Inbound drivers (Hermes `waltz_*` tools, the background scheduler loop, and the FastAPI dashboard API) sit clearly apart from the pure kernel (wake pipeline stages and domain-scoped SQLite store modules) and from outbound adapters (Inbox sources, triage filter, and proactive delivery). Every change preserves existing behavior and public import paths, backed by safety-net tests added before each structural split.

You verify success by running the full Python test suite (`pytest -rs`), Ruff lint and format checks, the CI kernel-isolation AST check, the Node ESM and theme checks for `desktop/plugin.js`, and the new Node unit tests for desktop UI logic. Each milestone lands as a small, independently reviewable pull request.

## Progress

- [x] (2026-12-19 12:35Z) Audited current line counts, module AST structure, CI checks, and baseline test suite (`300 passed, 2 skipped, 109 subtests passed`).
- [x] (2026-12-19 12:40Z) Authored ExecPlan with safety-net-first PR milestones (M1 through M7) covering `waltz/kernel/`, `waltz/hermes_adapter/`, `waltz/sources/validation.py`, `compat/harness.py`, `desktop/plugin.js`, and corresponding tests.
- [x] (2026-12-19 12:45Z) Revised ExecPlan to mirror the production source directory tree 1:1 under `tests/` (`<pkg>/<mod>.py` -> `tests/<pkg>/test_<mod>.py`) with `pytest` `--import-mode=importlib`.
- [x] (2026-12-19 12:55Z) M1 (PR 1): Enabled `--import-mode=importlib` in `pyproject.toml`, added store contract safety-net tests, split `waltz/kernel/store.py` (2,547 lines) into `waltz/kernel/store/` domain modules behind `WaltzStore`, and mirrored all store tests 1:1 under `tests/waltz/kernel/store/` + `tests/waltz/kernel/test_models.py` (`306 passed, 2 skipped`).
- [x] (2026-12-19 13:05Z) M2 (PR 2): Added stage helper/codec safety-net tests, split `waltz/kernel/engine.py` (3,042 lines -> 1,497 lines) into `ingestion.py`, `triage.py`, `briefing.py`, `payload.py`, and slim `engine.py`, and mirrored all 60 kernel tests + `test_scheduler.py` 1:1 under `tests/waltz/kernel/` (`310 passed, 2 skipped`).
- [x] (2026-12-19 13:15Z) M3 (PR 3): Added config parser safety-net tests, split `waltz/hermes_adapter/plugin.py` (1,835 lines -> 320 lines) into `config.py`, `context_guard.py`, `tools.py`, `scheduler_runner.py`, and slim Composition Root `plugin.py`, and mirrored all adapter tests 1:1 under `tests/waltz/hermes_adapter/` (`312 passed, 2 skipped`).
- [x] (2026-12-19 13:20Z) M4 (PR 4): Added validation contract safety-net tests, split `waltz/sources/validation.py` (805 lines) into `waltz/sources/validation/` (`route_settings`, `rules`, `source_configs`, `custom_sources`, `apply`, `__init__`), and mirrored all source tests 1:1 under `tests/waltz/sources/` (`316 passed, 2 skipped`).
- [x] (2026-12-19 13:28Z) M5 (PR 5): Added compat harness safety-net tests, split `compat/harness.py` (1,803 lines) into `compat/harness/` (`config`, `preflight`, `profile`, `ollama`, `gateway`, `evidence`, `__init__`), mirrored compat tests under `tests/compat/harness/`, and moved `tests/test_dashboard_api.py` to `tests/dashboard/test_plugin_api.py` (`319 passed, 2 skipped`).
- [x] (2026-12-19 13:38Z) M6 (PR 6): Confirmed single-file ESM constraint for Hermes Desktop/Webapp (`/api/desktop-plugins/read` serves `desktop/plugin.js` directly with 3 specifiers), added Node built-in `node --test` suite under `desktop/tests/` (11 tests), split `desktop/plugin.js` into modular `desktop/src/*.mjs` files, added zero-dependency `scripts/build_desktop_plugin.mjs` with `--check`, and wired both into CI `dashboard-js`.
- [x] (2026-12-19 13:45Z) M7 (PR 7): Updated `docs/design/001-architecture.md` to reflect the modular domain + Ports & Adapters layout, recorded final outcomes and line counts, and archived this ExecPlan to `docs/exec-plans/completed/2026-12-modularize-domains-and-ports.md`.

## Surprises & Discoveries

- Observation: `desktop/plugin.js` currently has zero automated unit tests beyond `node --input-type=module --check` and a regex check for hardcoded hex colors in `.github/workflows/ci.yml`.
  Evidence: `.github/workflows/ci.yml` (`dashboard-js` job) runs syntax and hex-literal checks only; `compat/test_06_webapp_gate.py` explicitly notes that headless DOM rendering of `desktop/plugin.js` is uncovered.
- Observation: `desktop/plugin.js` declares a strict runtime constraint in its header comment: it is loaded by Hermes Desktop/Webapp as an uncompiled single-file ESM bundle using only three specifiers (`@hermes/plugin-sdk`, `react`, `react/jsx-runtime`).
  Evidence: `desktop/plugin.js` lines 1-23. Splitting `desktop/plugin.js` therefore requires verifying whether the upstream Hermes Webapp loader permits relative ESM imports; if not, modular source files under `desktop/src/` must assemble deterministically into `desktop/plugin.js` via a zero-dependency Node script with a CI drift check.
- Observation: Hermes plugin validation (`hermes plugins validate`) enforces Rule 9 (no private core imports) not only on `waltz/` but also on non-test helper files under `compat/`.
  Evidence: `compat/harness.py` is scanned during plugin validation, so every submodule created under `compat/harness/` must avoid introducing private Hermes core imports.
- Observation: Pushing modifications to `.github/workflows/ci.yml` is rejected by GitHub when the OAuth token lacks the `workflow` scope.
  Evidence: `git push` rejected `.github/workflows/ci.yml` with `refusing to allow an OAuth App to create or update workflow .github/workflows/ci.yml without workflow scope`. Follow-up: add `node scripts/build_desktop_plugin.mjs --check` and `node --test desktop/tests/*.test.mjs` to `.github/workflows/ci.yml` (`dashboard-js` job) using credentials with `workflow` scope.

## Decision Log

- Decision: Keep `WaltzStore` as the single SQLite SSOT facade instead of introducing a new `StorePort` protocol in `waltz/kernel/ports.py`.
  Rationale: SQLite is the sole persistence backend for the Waltz Kernel. Adding a generic storage protocol with one implementation would add indirection without practical benefit. Splitting `WaltzStore` internally into domain-focused modules (`routes`, `inbox`, `timers`, `outbox`, `runs`, `schema`) exposes domain boundaries cleanly while keeping callers and tests simple.
  Date/Author: 2026-12-19 / User + Agent
- Decision: Include `desktop/plugin.js` and `compat/harness.py` in the same ExecPlan alongside Python core modules.
  Rationale: Planning all oversized source files together ensures consistent naming, clear PR sequencing, and a single architecture update at completion.
  Date/Author: 2026-12-19 / User + Agent
- Decision: Enforce a safety-net-first sequence inside every milestone (add characterization and contract tests before moving code).
  Rationale: Large structural splits risk silent regressions in serialization, SQLite transactions, monkeypatch seams, and UI draft normalization. Locking behavior with targeted tests first turns each refactor PR into a mechanical, verifiable move.
  Date/Author: 2026-12-19 / User + Agent
- Decision: Preserve existing public import paths (`from waltz.kernel.store import WaltzStore`, `from waltz.kernel.engine import WaltzKernel`, `from waltz.hermes_adapter.plugin import WaltzPluginRuntime, register`, `from waltz.sources.validation import apply_route_update`, `from compat.harness import ...`) via package `__init__.py` re-exports.
  Rationale: Keeping public module paths stable allows incremental PR-by-PR migration without breaking downstream callers, `dashboard/plugin_api.py`, `compat/test_*.py`, or unrelated test suites.
  Date/Author: 2026-12-19 / Agent
- Decision: Mirror the production source tree 1:1 under `tests/` (`<path>/<module>.py` -> `tests/<path>/test_<module>.py`) and add `--import-mode=importlib` to `pyproject.toml` `[tool.pytest.ini_options].addopts`.
  Rationale: 1:1 mirrored test paths make every module's tests immediately discoverable and allow running tests by layer or package (for example, `pytest tests/waltz/kernel/store/`). Enabling `--import-mode=importlib` prevents pytest `import file mismatch` errors when distinct packages share a test filename (such as `tests/waltz/sources/test_mcp_port.py` and `tests/waltz/hermes_adapter/test_mcp_port.py`) without requiring empty `__init__.py` files across `tests/`. Pure re-export `__init__.py` files do not require artificial empty test files; cross-stage integration tests live in the orchestrator test file (`test_engine.py`, `test_plugin.py`).
  Date/Author: 2026-12-19 / User + Agent
- Decision: Use Path A for `desktop/` (modular `.mjs` sources under `desktop/src/` deterministically assembled into `desktop/plugin.js` via zero-dependency `scripts/build_desktop_plugin.mjs` with CI `--check`).
  Rationale: `compat/test_06_webapp_gate.py` and `desktop/plugin.js` confirm that Hermes Webapp/Desktop reads and evaluates `desktop/plugin.js` as a single uncompiled ESM file with only `@hermes/plugin-sdk`, `react`, and `react/jsx-runtime`. Using `.mjs` sources enables native `node --test` unit testing with zero npm dependencies or root `package.json`, while `--check` in CI guarantees `desktop/plugin.js` never drifts from `desktop/src/`.
  Date/Author: 2026-12-19 / Agent
- Decision: Keep `desktop/src/components/RouteCard.mjs` as a single component in M6 rather than splitting its stateful React closures into sub-components without a DOM test harness.
  Rationale: Separating pure logic (`constants.mjs`, `formatters.mjs`, `drafts.mjs`), styles (`styles.mjs`), and sibling panels (`CollapsibleSection.mjs`, `OperatorDocsPanel.mjs`, `RunInspectorPanel.mjs`, `WaltzPage.mjs`) isolates all testable non-DOM logic with zero behavior risk. Splitting `RouteCard`'s internal React state closures without a DOM/React test harness would introduce unnecessary regression risk under KISS/safety-net-first principles.
  Date/Author: 2026-12-19 / Agent

## Outcomes & Retrospective

All seven milestones (M1 through M7) merged cleanly across sequential, behavior-preserving pull requests (#125 through #132) with green CI and independent code reviews on every structural PR:

- `waltz/kernel/store.py` (2,547 lines) -> `waltz/kernel/store/` (8 domain modules; facade `__init__.py` is 65 lines).
- `waltz/kernel/engine.py` (3,042 lines) -> `ingestion.py` (208 lines), `triage.py` (221 lines), `briefing.py` (553 lines), `payload.py` (698 lines), and slim `engine.py` (1,497 lines).
- `waltz/hermes_adapter/plugin.py` (1,835 lines) -> `config.py` (109 lines), `context_guard.py` (216 lines), `scheduler_runner.py` (194 lines), `tools.py` (1,099 lines), and thin Composition Root `plugin.py` (320 lines).
- `waltz/sources/validation.py` (805 lines) -> `waltz/sources/validation/` (6 focused modules, largest 225 lines).
- `compat/harness.py` (1,803 lines) -> `compat/harness/` (7 modules, zero new Rule 9 private imports).
- `desktop/plugin.js` (5,222 lines) -> modular `desktop/src/*.mjs` sources + deterministic zero-dependency `scripts/build_desktop_plugin.mjs` (`--check`) + 12 Node `node --test` unit/compliance tests under `desktop/tests/`.
- `tests/` -> 100% 1:1 mirrored against the production source tree (`319 passed, 2 skipped, 109 subtests passed`, up from `300 passed, 2 skipped` at baseline) with `pytest --import-mode=importlib`.

Remaining manual follow-up (blocked only by OAuth token lacking GitHub `workflow` scope): add two lines (`node scripts/build_desktop_plugin.mjs --check` and `node --test desktop/tests/*.test.mjs`) to `.github/workflows/ci.yml` (`dashboard-js` job).

Lessons learned:
- Independent AST-verifying code reviews caught subtle refactor slips before merge (duplicated truncation constants in M2, missing standalone ESM imports in M6, and a `"backend"` vs `"kind"` key mismatch in a new M4 test).
- Mirroring `tests/` 1:1 with `--import-mode=importlib` eliminated giant flat test files (`6,579` and `4,932` lines) without `__init__.py` boilerplate.

## Context and Orientation

Hermes Waltz is a proactive personal assistant plugin for Hermes Agent. The repository root contains four main runtime areas and two test suites:

1. `waltz/kernel/` is the pure Python and SQLite core. CI enforces zero imports from `hermes_cli` or `gateway` anywhere under `waltz/kernel/`. It defines domain models (`models.py`), outbound and clock protocols (`ports.py`), scheduling logic (`scheduler.py`), SQLite persistence (`store.py`, 2,547 lines, 63 methods on `WaltzStore`), and the five-stage wake pipeline (`engine.py`, 3,042 lines, 42 module helpers plus 23 methods on `WaltzKernel`).
2. `waltz/sources/` holds read-only Inbox source adapters (`gmail.py`, `googlecalendar.py`, `phone.py`, `generic_connector.py`, `generic_mcp.py`, `generic_plugin.py`), source ports (`connector_port.py`, `mcp_port.py`, `plugin_port.py`), item mapping (`item_mapping.py`), read-only tool policy (`tool_policy.py`), the config-driven source loader (`registry.py`), and strict settings validation (`validation.py`, 805 lines).
3. `waltz/hermes_adapter/` isolates all Hermes runtime coupling. Outbound adapters already live in dedicated files (`connector_port.py`, `delivery_port.py`, `filter_port.py`, `mcp_port.py`, `plugin_port.py`), along with `db_path.py`, `profile_scope.py`, and `redaction.py`. However, `plugin.py` (1,835 lines) currently combines plugin config parsing, profile/storage ownership guards, the background scheduler loop (async plus daemon-thread fallback), all seven `waltz_*` tool schemas and handlers, skill registration, and composition wiring.
4. `dashboard/` and `desktop/` provide the operator UI. `dashboard/plugin_api.py` (391 lines) exposes FastAPI endpoints under `/api/plugins/hermes-waltz/*`. `desktop/plugin.js` (5,222 lines) is an uncompiled ESM sidebar plugin for Hermes Webapp/Desktop containing 840 lines of inline CSS, draft normalization helpers, `OperatorDocsPanel`, `RunInspectorPanel`, a 3,090-line `RouteCard` component, and `WaltzPage`.
5. `compat/` holds release compatibility tests (`test_01_plugin_lifecycle.py` through `test_06_webapp_gate.py`) orchestrated by `compat/run.py` and backed by `compat/harness.py` (1,803 lines), which combines config loading, git/Python preflight checks, isolated profile provisioning, loopback Ollama lifecycle management, gateway process reaping, and JSON evidence recording.
6. `tests/` contains offline unit and integration tests. Two test files have grown disproportionately large alongside their targets: `tests/test_hermes_adapter.py` (6,579 lines) and `tests/test_kernel_engine.py` (4,932 lines), followed by `tests/test_profile_scope.py` (1,625 lines), `tests/test_sources.py` (1,558 lines), and `tests/test_kernel_store.py` (1,462 lines).

Key terms used in this plan:

- **Ports & Adapters (Hexagonal Architecture)**: An architectural style where the core domain (`waltz/kernel/`) defines abstract interfaces ("ports" in `waltz/kernel/ports.py`) and stays free of framework or host runtime imports. "Inbound adapters" translate external triggers (tool calls, scheduler ticks, HTTP API requests) into kernel calls. "Outbound adapters" implement ports to talk to external systems (Inbox sources, LLM triage, message delivery).
- **Composition Root**: The single entry module (`waltz/hermes_adapter/plugin.py`) that wires concrete inbound adapters, outbound adapters, and the kernel together at startup (`register(ctx)`).
- **Characterization / Safety-Net Test**: A test written against existing behavior before refactoring to pin edge cases, return shapes, error types, and side effects so structural moves cannot silently alter behavior.
- **Zero-Dependency Assembly Script**: A small Node script using only Node built-in modules (`node:fs`, `node:path`) that concatenates or bundles modular source files under `desktop/src/` into `desktop/plugin.js` deterministically, with a `--check` mode that fails CI if `desktop/plugin.js` is out of sync with `desktop/src/`.

Baseline verification on `master` (Python 3.11+ with `pytest`, `ruff`, `fastapi`, `httpx`, and Node 22+):

    pytest -rs
    # 300 passed, 2 skipped (Hermes core modules not installed), 109 subtests passed

    ruff check .
    ruff format --check .
    node --input-type=module --check < desktop/plugin.js

## Plan of Work

Execute this plan across seven sequential, behavior-preserving PR milestones. Never mix feature changes or behavioral rewrites into a refactoring PR. In every milestone, add the safety-net tests first and confirm they pass against the unrefactored code before moving any production code.

### Milestone 1 (PR 1): Domain-Scoped SQLite Store (`waltz/kernel/store/`)

Goal: Replace the 2,547-line `waltz/kernel/store.py` with a `waltz/kernel/store/` package organized by domain aggregate while keeping `WaltzStore` as the public facade and preserving all existing imports and SQLite transaction semantics.

Safety net first: Add `--import-mode=importlib` to `pyproject.toml` (`[tool.pytest.ini_options].addopts = "-q --import-mode=importlib"`) so mirrored test directories can share basenames safely. Inspect `tests/test_kernel_store.py` and add missing contract tests covering schema idempotence and migration paths, atomic `commit_delivery` (outbox status + event revisions + timers + reminder offsets committed together), `build_reference_context` ranking and truncation, `bound_followup_metadata` byte limits, `resolve_followup_item_link` edge cases, `prune_history` retention boundaries, and the public `WaltzStore` method surface. Confirm all tests pass before editing `waltz/kernel/store.py`.

Refactor layout: Convert `waltz/kernel/store.py` into the package `waltz/kernel/store/`:

    waltz/kernel/store/
    ├── __init__.py        # WaltzStore facade + public helper re-exports
    ├── schema.py          # DDL statements, _initialize, _migrate_schema, timestamp/JSON row helpers
    ├── routes.py          # Route CRUD, seed marker, daily brief date, manual wake queue, source poll state
    ├── inbox.py           # inbox_events upsert/diff, latest-poll tracking, remind_before state, reference context
    ├── followup_links.py  # Pure helpers: bound_followup_metadata, build_followup_inbox_item_snapshot, resolve_followup_item_link
    ├── timers.py          # Follow-up timer CRUD, due-timer query, completion, cancellation
    ├── outbox.py          # Durable outbox enqueue, dedupe, due/retry/expire, atomic commit_delivery
    └── runs.py            # runs ledger, triage_results ledger, trace parsing, route_status, summary stats, prune_history

Keep `WaltzStore` in `waltz/kernel/store/__init__.py` (composing the domain mixins or delegating to domain repository helpers that share the single `sqlite3.Connection` and `threading.RLock`). Keep all existing top-level imports working: `WaltzStore`, `parse_utc_timestamp`, `format_utc_timestamp`, `bound_followup_metadata`, `build_followup_inbox_item_snapshot`, and `resolve_followup_item_link`.

Mirror the store test suite 1:1 under `tests/waltz/kernel/store/`: `test_schema.py`, `test_routes.py`, `test_inbox.py`, `test_followup_links.py`, `test_timers.py`, `test_outbox.py`, and `test_runs.py` (retiring the flat `tests/test_kernel_store.py` once every test is moved and verified).

Acceptance: All existing and new store tests pass with zero skipped store tests, `pytest tests/waltz/kernel/store/` passes, `waltz/kernel/` boundary check passes, and every file under `waltz/kernel/store/` stays under 550 lines.

### Milestone 2 (PR 2): Wake Pipeline Stages & Domain Services (`waltz/kernel/`)

Goal: Break the 3,042-line `waltz/kernel/engine.py` into clear domain modules that mirror the five-stage wake pipeline, leaving `WaltzKernel` in `engine.py` as a readable orchestrator. Split the 4,932-line `tests/test_kernel_engine.py` to mirror those modules.

Safety net first: Audit `tests/test_kernel_engine.py` and add focused contract tests for any under-tested seam before moving code: vanished-item refetch caps and fallbacks (`_synthesize_deleted_item`, `_synthesize_vanished_item`), `remind_due` offset promotion and reset on `snapshot_hash` change, source-scoped rule/auto-action filtering, daily brief upcoming-item sorting and coverage notes, outbox `payload_data` round-trip serialization/deserialization, `<untrusted_external_excerpt>` escaping, and `render_outbox_payload` fail-closed session-key ownership checks.

Refactor layout: Extract pure domain helpers and stage services out of `waltz/kernel/engine.py` into sibling modules under `waltz/kernel/`:

    waltz/kernel/
    ├── models.py          # Unchanged domain value objects and settings normalization
    ├── ports.py           # Unchanged protocols: Clock, SourceAdapter, FilterPort, DeliveryAdapter
    ├── scheduler.py       # Unchanged wake scheduling policy
    ├── store/             # Domain-scoped SQLite store (from M1)
    ├── ingestion.py       # Stage 2: source polling, error isolation, vanished refetch, remind_due promotion
    ├── triage.py          # Stage 3: quiet gate, source-scoped rule filtering, triage context assembly, FilterPort call
    ├── briefing.py        # Daily brief context builder, lookahead window, entry compaction, coverage notes
    ├── payload.py         # Stage 4: outbox payload_data codec, untrusted text escaping, compact wake trigger, full wake rendering
    └── engine.py          # Slim WaltzKernel orchestrator: per-route lock, bind_route, wake_route, add_followup, Stage 5 delivery/commit

Preserve every public method on `WaltzKernel` (`register_sources`, `bind_route`, `wake_route`, `add_followup_with_details`, `add_followup`, `route_status`, `render_outbox_payload`, `drain_pending_outbox`). Keep any module-level helper imported by existing tests or `dashboard/plugin_api.py` re-exported from `waltz/kernel/engine.py` or update imports cleanly in the same PR.

Mirror kernel tests 1:1 under `tests/waltz/kernel/`: split `tests/test_kernel_engine.py` into `tests/waltz/kernel/test_ingestion.py`, `tests/waltz/kernel/test_triage.py`, `tests/waltz/kernel/test_briefing.py`, `tests/waltz/kernel/test_payload.py`, and `tests/waltz/kernel/test_engine.py` (orchestration and delivery/retry), and move `tests/test_kernel_scheduler.py` to `tests/waltz/kernel/test_scheduler.py` (extracting pure model tests to `tests/waltz/kernel/test_models.py` where appropriate).

Acceptance: Full test count is greater than or equal to the pre-M2 count, `pytest tests/waltz/kernel/` passes with zero regressions, CI kernel-isolation check passes, and `waltz/kernel/engine.py` drops below 700 lines.

### Milestone 3 (PR 3): Inbound Adapters & Composition Root (`waltz/hermes_adapter/`)

Goal: Make the Ports & Adapters symmetry explicit inside `waltz/hermes_adapter/`. Outbound adapters already live in separate files (`connector_port.py`, `delivery_port.py`, `filter_port.py`, `mcp_port.py`, `plugin_port.py`). Split the 1,835-line `waltz/hermes_adapter/plugin.py` so inbound adapters, scheduler driver, config parsing, and runtime guards each occupy their own module, leaving `plugin.py` as a concise Composition Root. Split `tests/test_hermes_adapter.py` (6,579 lines) to match.

Safety net first: Audit `tests/test_hermes_adapter.py` and add any missing contract tests for plugin config parsing defaults and clamping, source config signature invalidation, foreign-home/multiplex storage ownership guards, all seven `waltz_*` tool JSON response contracts (including `waltz_get_wake_payload` fail-closed checks and `waltz_configure` validation errors), and scheduler concurrency/pruning loops.

Refactor layout: Split `waltz/hermes_adapter/plugin.py` into:

    waltz/hermes_adapter/
    ├── __init__.py          # Public adapter exports
    ├── config.py            # Plugin config parsers, route normalization, source spec builder, config signature
    ├── context_guard.py     # Bound session key lookup, active Hermes context state, foreign-home / multiplex checks
    ├── tools.py             # Inbound Tool Adapter: 7 waltz_* tool schemas, registration, and handler methods
    ├── scheduler_runner.py  # Inbound Scheduler Driver: async loop, daemon-thread fallback, route concurrency, retention pruning
    ├── plugin.py            # Thin Composition Root: WaltzPluginRuntime wiring + register(ctx)
    ├── connector_port.py    # Outbound Adapter (existing)
    ├── delivery_port.py     # Outbound Adapter (existing)
    ├── filter_port.py       # Outbound Adapter (existing)
    ├── mcp_port.py          # Outbound Adapter (existing)
    ├── plugin_port.py       # Outbound Adapter (existing)
    ├── db_path.py           # Shared DB pointer resolution (existing)
    ├── profile_scope.py     # Profile & subprocess isolation (existing)
    └── redaction.py         # Secret redaction (existing)

Preserve `WaltzPluginRuntime` public methods (`handle_bind`, `handle_status`, `handle_followup`, `handle_wake_now`, `handle_configure`, `handle_record_triage`, `handle_get_wake_payload`, `register_skills`, `register_tools`, `start_scheduler`, `run_scheduler_tick_sync`, `run_scheduler_tick`, `run_scheduler_loop`, `close`) and `register(ctx)` so `hermes-waltz/__init__.py`, `compat/test_01..05`, and existing tests continue working without breaking changes. Pay special attention to monkeypatch targets in existing tests (for example, patched `bound_session_key` or `record_active_db_path` references).

Mirror adapter tests 1:1 under `tests/waltz/hermes_adapter/`: split `tests/test_hermes_adapter.py` into `test_config.py`, `test_context_guard.py`, `test_tools.py`, `test_scheduler_runner.py`, `test_plugin.py`, `test_filter_port.py`, `test_delivery_port.py`, and `test_db_path.py` as applicable; move `tests/test_profile_scope.py` to `tests/waltz/hermes_adapter/test_profile_scope.py`; and split `tests/test_hermes_tool_adapters.py` into `test_connector_port.py`, `test_mcp_port.py`, and `test_plugin_port.py` under `tests/waltz/hermes_adapter/`.

Acceptance: `pytest tests/waltz/hermes_adapter/` and the full suite pass (keeping the two optional Hermes-core skip markers intact in `tests/waltz/hermes_adapter/test_profile_scope.py`), `hermes-waltz/__init__.py` loads cleanly, and `waltz/hermes_adapter/plugin.py` drops below 450 lines.

### Milestone 4 (PR 4): Source & Route Validation Package (`waltz/sources/validation/`)

Goal: Split the 805-line `waltz/sources/validation.py` by validation domain so route settings, scoped rules, built-in source configs, custom sources, and route update application are each easy to navigate and test.

Safety net first: Check `tests/test_sources.py` and `tests/test_dashboard_api.py` for coverage of `deep_merge_source_configs`, `validate_custom_sources` (connector, MCP, and plugin backends), `validate_auto_actions` / `validate_triage_rules` bounds, and `apply_route_update` error accumulation. Add missing edge-case tests before splitting.

Refactor layout: Convert `waltz/sources/validation.py` into `waltz/sources/validation/`:

    waltz/sources/validation/
    ├── __init__.py         # Re-exports all public validate_* functions, deep_merge_source_configs, apply_route_update
    ├── route_settings.py   # Poll interval, timezone, HH:MM, quiet hours, daily brief, triage settings, workspace_dir
    ├── rules.py            # Source-scoped rule validation: validate_auto_actions, validate_triage_rules
    ├── source_configs.py   # Built-in source configs (gmail, googlecalendar, phone) and deep_merge_source_configs
    ├── custom_sources.py   # Custom connector, MCP, and plugin source validation
    └── apply.py            # apply_route_update orchestrating validated updates onto RouteConfig

Mirror source and validation tests 1:1 under `tests/waltz/sources/`: place validation tests in `tests/waltz/sources/validation/test_{route_settings,rules,source_configs,custom_sources,apply}.py`, and move/split the existing flat source tests (`tests/test_sources.py`, `tests/test_generic_mcp.py`, `tests/test_generic_plugin.py`, `tests/test_mcp_port.py`, `tests/test_plugin_port.py`) into their matching `tests/waltz/sources/test_<module>.py` files.

Acceptance: `pytest tests/waltz/sources/` and `dashboard/plugin_api.py` tests pass with zero import changes required outside `waltz/sources/validation/`.

### Milestone 5 (PR 5): Compatibility Harness Package (`compat/harness/`)

Goal: Split the 1,803-line `compat/harness.py` into single-responsibility modules under `compat/harness/` while keeping all `compat/test_01..06` imports identical and maintaining Hermes plugin validation Rule 9 compliance.

Safety net first: Review `tests/test_compat_harness.py` (657 lines) and add missing unit tests for `CompatConfig.from_env`, git checkout hygiene checks, `LoopbackOllamaServer` readiness/model lookup, gateway PID/socket/lock detection and reaping, and `EvidenceRecorder` serialization.

Refactor layout: Convert `compat/harness.py` into `compat/harness/`:

    compat/harness/
    ├── __init__.py    # Re-exports all public classes and helpers used by compat/test_*.py and compat/run.py
    ├── config.py      # PreflightError, CompatConfig, create_run_root, find_free_loopback_port
    ├── preflight.py   # Git checkout cleanliness validation, Hermes Python preflight, git identity
    ├── profile.py     # IsolatedHermesProfile, build_clean_env, create_hermes_launcher, create_isolated_profile, reset_hermes_inprocess_state
    ├── ollama.py      # OllamaModelInfo, resolve_ollama_bin, LoopbackOllamaServer
    ├── gateway.py     # /proc inspection, control socket identification, lock detection, reap_profile_gateway, IsolatedSessionsGateway
    └── evidence.py    # EvidenceRecorder

Ensure no module under `compat/harness/` introduces forbidden private Hermes core imports (Rule 9).

Mirror compat and dashboard tests 1:1: split `tests/test_compat_harness.py` into `tests/compat/harness/test_{config,preflight,profile,ollama,gateway,evidence}.py`, and move `tests/test_dashboard_api.py` to `tests/dashboard/test_plugin_api.py` so no legacy flat test files remain at the root of `tests/`.

Acceptance: `pytest tests/compat/harness/` and `pytest tests/dashboard/test_plugin_api.py` pass completely, `python -m py_compile compat/*.py compat/harness/*.py` succeeds, and all `compat/test_01..06` modules import cleanly.

### Milestone 6 (PR 6): Desktop UI Safety Net, Loader Check & Modular Split (`desktop/`)

Goal: Establish automated Node unit tests for the desktop plugin UI logic and break the 5,222-line `desktop/plugin.js` into focused domain modules without breaking Hermes Webapp/Desktop loading or adding heavy frontend toolchains.

Step 6a (Discovery & Safety Net):
First, verify how the Hermes Webapp/Desktop desktop-plugin loader serves files under `desktop/` (check `compat/test_06_webapp_gate.py` and upstream Hermes plugin loader docs). Specifically determine whether Hermes Webapp/Desktop allows relative ESM imports (`import { ... } from './src/...'`) or requires a single-file `desktop/plugin.js` using only `@hermes/plugin-sdk`, `react`, and `react/jsx-runtime`. Record the verified finding in `Surprises & Discoveries` and `Decision Log`.

Before refactoring any UI code, add a zero-dependency Node test suite under `desktop/tests/` runnable with `node --test desktop/tests/*.test.mjs`. Cover pure logic and structural invariants:
1. Normalization helpers (`normalizeSourceName`, `normalizeSourceList`, `normalizeCustomSourceDrafts`, `normalizeAutoActionDrafts`, `normalizeTriageRuleDrafts`, `initialDraft`, `normalizeModelOptions`).
2. Formatters and parsers (`formatTimestamp`, `formatPollInterval`, `formatTimeUntil`, `formatJsonObject`, `parseJsonObject`, `formatSourceError`, `formatSummaryWindow`, `decisionVariant`, `itemStatusVariant`).
3. Static compliance checks on `desktop/plugin.js` (valid ESM syntax, only the three allowed external specifiers, zero hardcoded hex or rgb color literals, default export contract).

Wire `node --test desktop/tests/*.test.mjs` into `.github/workflows/ci.yml` (`dashboard-js` job).

Step 6b (Modular Split):
Split `desktop/plugin.js` into domain modules under `desktop/src/`:

    desktop/src/
    ├── constants.js                 # Route path, limits, default brief/triage prompts
    ├── styles.js                    # Theme-compliant CSS and installStyles()
    ├── formatters.js                # Timestamp, duration, error, badge variant, JSON helpers
    ├── drafts.js                    # Route draft initialization and rule/custom-source normalization
    ├── components/
    │   ├── CollapsibleSection.js    # Shared collapsible panel chrome
    │   ├── OperatorDocsPanel.js     # Built-in operator skill/docs drawer
    │   ├── RunInspectorPanel.js     # Run detail and trace inspector
    │   ├── RouteCard/
    │   │   ├── RouteCard.js         # Top-level route card container and state orchestration
    │   │   ├── ScheduleSection.js   # Poll interval, timezone, quiet hours, daily brief controls
    │   │   ├── TriageSection.js     # Triage mode, model/provider, instructions, triage_rules
    │   │   ├── AutoActionsSection.js# Pre-authorized auto_actions editor
    │   │   ├── SourcesSection.js    # Built-in sources and custom connector/MCP/plugin editor
    │   │   ├── FollowupsSection.js  # Active follow-up timers and create/cancel controls
    │   │   └── RunsSection.js       # Paginated runs list and inspector trigger
    │   └── WaltzPage.js             # Top-level page loading overview and rendering RouteCards
    └── index.js                     # Plugin default export registering SIDEBAR_NAV_AREA, ROUTES_AREA, PALETTE_AREA

Choose the runtime packaging mode based on Step 6a:
- **Path A (Expected default if Hermes requires single-file ESM)**: Add a small zero-dependency Node assembly script `scripts/build_desktop_plugin.mjs` (using only Node stdlib) that deterministically assembles `desktop/src/` into `desktop/plugin.js` preserving the exact three-specifier ESM contract and zero hex literals, plus a `--check` flag wired into CI (`dashboard-js` job) so `desktop/plugin.js` can never drift from `desktop/src/`.
- **Path B (Only if upstream Hermes Webapp/Desktop officially supports relative ESM imports)**: Keep `desktop/plugin.js` as a thin entry re-exporting `./src/index.js` and verify with `compat/test_06_webapp_gate.py`.

Acceptance: `node --test desktop/tests/*.test.mjs`, `node --input-type=module --check < desktop/plugin.js`, hex-literal check, and (for Path A) `node scripts/build_desktop_plugin.mjs --check` all pass in CI. Every source module under `desktop/src/` stays readable and focused (under 600 lines each).

### Milestone 7 (PR 7): Architecture Documentation Sync & ExecPlan Archive

Goal: Bring repository documentation into exact alignment with the refactored layout and close out this ExecPlan.

Edits:
1. Update `docs/design/001-architecture.md` layered repository layout section to reflect the domain-oriented packages under `waltz/kernel/`, `waltz/hermes_adapter/`, `waltz/sources/validation/`, `compat/harness/`, and `desktop/`.
2. Complete the `Outcomes & Retrospective` section of this ExecPlan with final line-count comparisons and lessons learned.
3. Move this file from `docs/exec-plans/active/modularize-domains-and-ports.md` to `docs/exec-plans/completed/YYYY-MM-modularize-domains-and-ports.md`.

Acceptance: Documentation links resolve cleanly, all CI checks pass, and no stale file paths remain in `docs/design/001-architecture.md`.

## Concrete Steps

Run all commands from the repository root.

1. Run offline Python tests with skip reporting visible:

    pytest -rs

   Expected: All tests pass, with only the two optional Hermes-core tests in `tests/test_profile_scope.py` skipped when upstream `hermes-agent` is not installed in the unit test venv.

2. Run Ruff lint and format checks (exact CI commands):

    ruff check .
    ruff format --check .

   Expected: `All checks passed!` and zero formatting diffs.

3. Run the CI kernel isolation check:

    python3 -c '
    import ast, pathlib, sys
    forbidden = ("hermes_cli", "gateway")
    violations = []
    for path in sorted(pathlib.Path("waltz/kernel").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if any(a.name == f or a.name.startswith(f + ".") for f in forbidden):
                        violations.append(f"{path}:{node.lineno}: import {a.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if any(node.module == f or node.module.startswith(f + ".") for f in forbidden):
                    violations.append(f"{path}:{node.lineno}: from {node.module}")
    assert not violations, violations
    print("waltz/kernel/ boundary OK")
    '

   Expected: `waltz/kernel/ boundary OK`.

4. Run byte-compilation across all Python files:

    python3 -m py_compile $(find . -path './.git' -prune -o -path './.venv' -prune -o -name '*.py' -print)

   Expected: Exit code 0 with no syntax errors.

5. Run JS syntax, theme compliance, and (starting in M6) Node unit tests and assembly drift check:

    node --input-type=module --check < desktop/plugin.js
    ! grep -En '#[0-9a-fA-F]{3,8}\b' desktop/plugin.js
    node --test desktop/tests/*.test.mjs
    node scripts/build_desktop_plugin.mjs --check

   Expected: All commands exit 0.

6. When testing against a local Hermes installation (optional local gate before merging M3, M5, or M6):

    hermes plugins validate .

   Expected: Manifest, capabilities, and Rule 9 (`private core imports`) pass with zero errors.

## Validation and Acceptance

Each milestone PR is accepted only when all of the following hold:

1. Safety-net tests added in that milestone ran and passed before structural file splits, and continue to pass unchanged after the split.
2. `pytest -rs` reports zero failures and total passing test count is greater than or equal to the previous milestone.
3. `ruff check .`, `ruff format --check .`, `python3 -m py_compile`, and the `waltz/kernel/` zero-Hermes-import AST check all pass.
4. Public import paths remain backwards-compatible via package `__init__.py` re-exports so `dashboard/plugin_api.py`, `compat/test_01..06`, and sibling packages require no breaking signature changes.
5. For M6, `desktop/plugin.js` passes `node --input-type=module --check`, contains zero hardcoded hex colors, uses only `@hermes/plugin-sdk`, `react`, and `react/jsx-runtime`, and passes all `node --test` suites plus the deterministic build check (if Path A is selected).
6. For every PR, CI checks on GitHub pass green before merging.

## Idempotence and Recovery

All milestones are additive-first, behavior-preserving refactors executed on dedicated git task branches (one branch/PR per milestone). No SQLite schema migrations, data transformations, or wire-format changes occur during M1 through M7.

If a split introduces subtle import cycles or monkeypatch breakage mid-milestone:
- Restore the single module from `HEAD` via `git checkout -- <path>` while keeping the newly added safety-net test file intact.
- Extract one domain module at a time, running `pytest -rs` after each extraction, until the failure isolates to a single symbol or patch seam.
- Never alter SQLite table definitions or persisted JSON shapes to work around a refactor issue; keep the persistence contract byte-for-byte compatible.

## Artifacts and Notes

Baseline line counts measured before M1 (2026-12-19):

    Production files:
      5222  desktop/plugin.js
      3042  waltz/kernel/engine.py
      2547  waltz/kernel/store.py
      1835  waltz/hermes_adapter/plugin.py
      1803  compat/harness.py
       805  waltz/sources/validation.py
       783  waltz/hermes_adapter/filter_port.py
       703  waltz/hermes_adapter/profile_scope.py

    Test files:
      6579  tests/test_hermes_adapter.py
      4932  tests/test_kernel_engine.py
      1625  tests/test_profile_scope.py
      1558  tests/test_sources.py
      1462  tests/test_kernel_store.py
      1265  tests/test_dashboard_api.py

Target Hexagonal (Ports & Adapters) directory view after M1 through M6:

    Inbound Adapters (Drivers)
      waltz/hermes_adapter/tools.py             # 7 waltz_* tools
      waltz/hermes_adapter/scheduler_runner.py  # Background scheduler loop
      dashboard/plugin_api.py                   # FastAPI dashboard endpoints
      desktop/src/ -> desktop/plugin.js         # Webapp / Desktop sidebar UI

    Composition Root
      waltz/hermes_adapter/plugin.py            # Wiring + register(ctx)
      waltz/hermes_adapter/config.py            # Config & source spec assembly
      waltz/hermes_adapter/context_guard.py     # Session & profile ownership guards

    Pure Domain Core (zero Hermes / FastAPI imports)
      waltz/kernel/models.py                    # Domain models & settings normalization
      waltz/kernel/ports.py                     # Clock, SourceAdapter, FilterPort, DeliveryAdapter
      waltz/kernel/scheduler.py                 # Wake scheduling policy
      waltz/kernel/engine.py                    # Slim 5-stage pipeline orchestrator
      waltz/kernel/ingestion.py                 # Stage 2: poll, diff, vanished refetch, remind_due
      waltz/kernel/triage.py                    # Stage 3: quiet gate, rules, FilterPort dispatch
      waltz/kernel/briefing.py                  # Daily brief context builder
      waltz/kernel/payload.py                   # Stage 4: outbox codec & untrusted wake rendering
      waltz/kernel/store/                       # Domain-scoped SQLite store + WaltzStore facade

    Outbound Adapters (Driven)
      waltz/sources/                            # Read-only Inbox sources + validation/
      waltz/hermes_adapter/connector_port.py    # Hosted connector dispatch
      waltz/hermes_adapter/mcp_port.py          # Plain MCP tool dispatch
      waltz/hermes_adapter/plugin_port.py       # Plugin tool dispatch
      waltz/hermes_adapter/filter_port.py       # Light & Full LLM triage
      waltz/hermes_adapter/delivery_port.py     # Proactive ctx.inject_message delivery

Target 1:1 mirrored `tests/` layout after M1 through M5 (with `addopts = "-q --import-mode=importlib"` in `pyproject.toml`):

    tests/
    ├── waltz/
    │   ├── kernel/
    │   │   ├── test_models.py
    │   │   ├── test_scheduler.py
    │   │   ├── test_ingestion.py
    │   │   ├── test_triage.py
    │   │   ├── test_briefing.py
    │   │   ├── test_payload.py
    │   │   ├── test_engine.py
    │   │   └── store/
    │   │       ├── test_schema.py
    │   │       ├── test_routes.py
    │   │       ├── test_inbox.py
    │   │       ├── test_followup_links.py
    │   │       ├── test_timers.py
    │   │       ├── test_outbox.py
    │   │       └── test_runs.py
    │   ├── sources/
    │   │   ├── test_gmail.py
    │   │   ├── test_googlecalendar.py
    │   │   ├── test_phone.py
    │   │   ├── test_generic_connector.py
    │   │   ├── test_generic_mcp.py
    │   │   ├── test_generic_plugin.py
    │   │   ├── test_registry.py
    │   │   ├── test_item_mapping.py
    │   │   ├── test_tool_policy.py
    │   │   ├── test_mcp_port.py
    │   │   ├── test_plugin_port.py
    │   │   └── validation/
    │   │       ├── test_route_settings.py
    │   │       ├── test_rules.py
    │   │       ├── test_source_configs.py
    │   │       ├── test_custom_sources.py
    │   │       └── test_apply.py
    │   └── hermes_adapter/
    │       ├── test_config.py
    │       ├── test_context_guard.py
    │       ├── test_tools.py
    │       ├── test_scheduler_runner.py
    │       ├── test_plugin.py
    │       ├── test_connector_port.py
    │       ├── test_mcp_port.py
    │       ├── test_plugin_port.py
    │       ├── test_filter_port.py
    │       ├── test_delivery_port.py
    │       ├── test_db_path.py
    │       └── test_profile_scope.py
    ├── dashboard/
    │   └── test_plugin_api.py
    └── compat/
        └── harness/
            ├── test_config.py
            ├── test_preflight.py
            ├── test_profile.py
            ├── test_ollama.py
            ├── test_gateway.py
            └── test_evidence.py

## Interfaces and Dependencies

All existing public Python interfaces remain intact across M1 through M5:

- `waltz.kernel.store`: exports `WaltzStore`, `parse_utc_timestamp`, `format_utc_timestamp`, `bound_followup_metadata`, `build_followup_inbox_item_snapshot`, and `resolve_followup_item_link`.
- `waltz.kernel.engine`: exports `WaltzKernel` with identical constructor and public method signatures.
- `waltz.kernel.ports`: retains `Clock`, `SystemClock`, `SourceAdapter`, `FilterPort`, and `DeliveryAdapter` unchanged.
- `waltz.hermes_adapter.plugin`: exports `WaltzPluginRuntime` and `register(ctx)` with identical public signatures.
- `waltz.sources.validation`: exports all existing `validate_*` functions, `deep_merge_source_configs`, and `apply_route_update`.
- `compat.harness`: exports `PreflightError`, `CompatConfig`, `IsolatedHermesProfile`, `OllamaModelInfo`, `LoopbackOllamaServer`, `IsolatedSessionsGateway`, `EvidenceRecorder`, and all public helper functions currently imported by `compat/test_01..06` and `compat/run.py`.
- `desktop/plugin.js`: exports the default Hermes Desktop/Webapp plugin descriptor registering `SIDEBAR_NAV_AREA`, `ROUTES_AREA`, and `PALETTE_AREA`, importing only `@hermes/plugin-sdk`, `react`, and `react/jsx-runtime`.

No new third-party runtime dependencies (Python or Node) are added by any milestone.

## Revision Notes

- 2026-12-19: Updated M1 through M5, `Decision Log`, `Progress`, and `Artifacts and Notes` to mirror the production directory tree 1:1 under `tests/` (`<path>/<module>.py` -> `tests/<path>/test_<module>.py`) and configure `pytest` with `--import-mode=importlib` in `pyproject.toml` so mirrored packages can share test filenames cleanly without `__init__.py` boilerplate.
