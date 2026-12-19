# Enforce PEP 484 Type Hints with mypy --strict

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This repository maintains its ExecPlan standard in `.agents/PLANS.md`. This document must be maintained in accordance with `.agents/PLANS.md`.

## Purpose / Big Picture

After this work is complete, every production Python module in `hermes-waltz` (`__init__.py`, `waltz/`, `dashboard/`, and `compat/`) passes `mypy --strict` cleanly, and GitHub Actions enforces that check on every pull request and push to `master`. Contributors gain static verification of port contracts, mixin host attributes, nullability, and return types before runtime, without adding runtime dependencies or slowing down test authoring.

You can observe the result by running `mypy __init__.py waltz dashboard compat` from the repository root and seeing `Success: no issues found` with exit code 0, alongside the full pytest suite and Ruff checks passing.

## Progress

- [x] (2026-12-19 13:38Z) Baseline dry-run of `mypy --strict` across `__init__.py`, `waltz/`, `dashboard/`, and `compat/` (56 total errors: 0 in `__init__.py`, 0 in `waltz/sources/`, 11 in `waltz/kernel/`, 31 in `waltz/hermes_adapter/`, 3 in `dashboard/`, 11 in `compat/`).
- [x] (2026-12-19 13:45Z) Milestone 1: Configured `[tool.mypy]` in `pyproject.toml`, added `mypy>=1.14` and `types-PyYAML` to dev dependencies, and resolved all 11 errors in `waltz/kernel/` (`mypy waltz/kernel waltz/sources`: 0 errors across 36 source files).
- [x] (2026-12-19 13:50Z) Milestone 2: Resolved all 34 errors across `waltz/hermes_adapter/` (31) and `dashboard/` (3), added explicit `outbox_id` validation in `_handle_get_wake_payload`, and removed all `# type: ignore` comments from `dashboard/plugin_api.py` (`mypy __init__.py waltz dashboard`: 0 errors across 53 source files).
- [x] (2026-12-19 13:55Z) Milestone 3: Resolved all 10 remaining errors in `compat/` with zero new private core imports, verified `mypy` across all 69 source files (`Success: no issues found in 69 source files`), and archived this ExecPlan.
- [ ] CI Follow-up: Add `mypy` gate to `.github/workflows/ci.yml` (`lint` job) on branch `ci/mypy-strict-gate` (prepared locally for user push with `workflow` scope).

## Surprises & Discoveries

- Observation: Running `mypy` from a worktree checkout fails immediately with `Source file found twice under different module names` because the repository root contains `__init__.py` (the Hermes plugin entrypoint), causing mypy to map `waltz/kernel/engine.py` under both `<repo-dir>.waltz.kernel.engine` and `waltz.kernel.engine`.
  Evidence: `waltz/kernel/engine.py: error: Source file found twice under different module names: "<dir>.waltz.kernel.engine" and "waltz.kernel.engine"`. Setting `explicit_package_bases = true` and `mypy_path = "."` in `[tool.mypy]` resolves this cleanly.

- Observation: All 51 files in `waltz/`, 1 file in `dashboard/`, and 16 files in `compat/` already have 100% function argument and return annotations. `waltz/sources/` and root `__init__.py` already pass `mypy --strict` with 0 errors.
  Evidence: Baseline AST scan (`waltz`: 377/377 functions annotated; `dashboard`: 24/24; `compat`: 123/123) and `mypy --strict` dry-run showing 56 total errors, 28 of which are `attr-defined` on split Mixin classes.

- Observation: Dry-run surfaced real type-safety bugs hidden by dynamic typing, including `waltz/hermes_adapter/tools.py:1091` passing `Any | None` where `int` is required, `compat/harness/ollama.py:227-228` calling `.get()` on a `None`-able value, and `waltz/kernel/store/runs.py:349` reassigning a `list[int]` variable to `list[str]`.
  Evidence: Captured from baseline `mypy --strict --show-error-codes` run.

- Observation: Typing optional FastAPI imports in `dashboard/plugin_api.py` as `Any` triggers `untyped-decorator` on every `@api_router.get(...)` handler, whereas annotating `APIRouter: type[_FastAPIRouter] | None` under `TYPE_CHECKING` preserves both full decorator typing and the runtime `None` fallback while eliminating all 3 legacy `# type: ignore` comments.
  Evidence: Verified by `mypy __init__.py waltz dashboard` (0 errors) and runtime import test with `sys.modules["fastapi"] = None`.

- Observation: Using `setattr(module, "const", value)` in `compat/harness/profile.py` triggers Ruff rule `B010`; annotating the `sys.modules[...]` handle as `Any` satisfies both `mypy --strict` and Ruff without `# type: ignore`.
  Evidence: Verified by `.venv/bin/mypy` and `.venv/bin/ruff check .` exiting 0.

## Decision Log

- Decision: Apply `mypy --strict` to `__init__.py`, `waltz/`, `dashboard/`, and `compat/`, and exclude `tests/` from strict type checking.
  Rationale: Unit tests rely heavily on monkeypatching, dynamic fixtures, and minimal stub objects. Forcing `--strict` on `tests/` adds `# type: ignore` noise without meaningful defect prevention, whereas enforcing strict mode on all production and compatibility harness code protects every runtime boundary.
  Date/Author: 2026-12-19 / User & Agent

- Decision: Keep `dict[str, Any]` and `Mapping[str, Any]` at dynamic external I/O boundaries (JSON payloads, MCP tool arguments, SQLite row serialization), and tighten `Any` only where it leaks across internal domain boundaries or triggers `no-any-return` / `warn_return_any`.
  Rationale: Matches KISS and YAGNI. Typing every dynamic JSON/MCP blob with speculative TypedDicts would add boilerplate and churn without improving runtime safety.
  Date/Author: 2026-12-19 / User & Agent

- Decision: Resolve Mixin `attr-defined` errors using `if TYPE_CHECKING:` host attribute and method declarations (or narrow host Protocols) rather than rewriting the Mixin class hierarchy.
  Rationale: Zero runtime overhead, minimal diff, and preserves the modular store/engine/adapter structure established in the prior modularization refactor.
  Date/Author: 2026-12-19 / Agent

- Decision: Whitelist only unbundled Hermes host modules (`hermes_cli.*`, `gateway.*`, `tools.*`, `agent.*`, `hermes_constants`, `hermes_yaml`, `tui_gateway.*`, `plugins.*`) and optional `uvicorn` with `ignore_missing_imports = true` in `[[tool.mypy.overrides]]`.
  Rationale: CI runs offline without the Hermes core package installed. Narrowing `ignore_missing_imports` to the exact host/optional modules ensures `waltz/kernel/` and `waltz/sources/` remain 100% pure strict with zero ignored imports.
  Date/Author: 2026-12-19 / Agent

## Outcomes & Retrospective

All three code milestones (PR #135, PR #136, and Milestone 3) completed with 0 regressions:

- `.venv/bin/mypy` passes cleanly across all 69 production and compatibility source files (`__init__.py`, `waltz/`, `dashboard/`, `compat/`) under `strict = true` on Python 3.11.
- `waltz/kernel/` and `waltz/sources/` pass strict mode with zero `ignore_missing_imports` overrides and zero Hermes core imports.
- All 3 legacy `# type: ignore` comments in `dashboard/plugin_api.py` and the unused `# type: ignore` in `compat/test_06_webapp_gate.py` were removed; zero new `# type: ignore` comments were introduced anywhere in the codebase.
- `.venv/bin/pytest -rs` passes (`319 passed, 2 skipped, 109 subtests passed`) alongside `.venv/bin/ruff check .` and `.venv/bin/ruff format --check .`.
- Remaining operational step: push the prepared `ci/mypy-strict-gate` branch (touching `.github/workflows/ci.yml`) with `workflow` scope and merge its PR so GitHub Actions enforces `mypy` on every commit.

## Context and Orientation

`hermes-waltz` is a Python 3.11+ plugin for Hermes Agent. Its Python source layout separates pure domain logic from host runtime glue:

- `__init__.py` at the repository root is the Hermes plugin entrypoint (`register(ctx)`).
- `waltz/kernel/` contains pure Python and SQLite logic (`models.py`, `engine.py`, `ingestion.py`, `triage.py`, `briefing.py`, `payload.py`, `scheduler.py`, `store/`). It must never import `hermes_cli` or `gateway`.
- `waltz/sources/` defines source port protocols, built-in read-only source adapters, and validation modules (`validation/`).
- `waltz/hermes_adapter/` bridges Hermes runtime APIs (`plugin.py`, `tools.py`, `scheduler_runner.py`, `context_guard.py`, `config.py`, `profile_scope.py`, `connector_port.py`, `mcp_port.py`, etc.).
- `dashboard/plugin_api.py` implements optional FastAPI routes for the local dashboard.
- `compat/` contains live compatibility tests and the harness package (`compat/harness/`). Hermes plugin validation Rule 9 scans non-test files in `compat/` for private core imports.
- `tests/` contains offline unit tests mirrored 1:1 with the source tree.

`pyproject.toml` currently configures Ruff (`target-version = "py311"`) and pytest (`--import-mode=importlib`) under `[dependency-groups].dev`, with no `[tool.mypy]` section. `.github/workflows/ci.yml` runs Ruff, the `waltz/kernel/` zero-Hermes-import AST check, `py_compile`, `pytest` on Python 3.11/3.12/3.13, `plugin.yaml` sanity checks, and desktop JS checks.

## Plan of Work

Work proceeds in three code milestones followed by a CI workflow follow-up branch. Each milestone is delivered as a separate pull request following the standard PR workflow (dedicated branch, local test/lint/mypy verification, independent code review, green CI, squash merge, and `master` fast-forward).

### Milestone 1: mypy Configuration and Kernel Strict Typing

Add `mypy>=1.14` and `types-PyYAML` to `[dependency-groups].dev` in `pyproject.toml`, and add `[tool.mypy]` with `python_version = "3.11"`, `strict = true`, `show_error_codes = true`, `explicit_package_bases = true`, `mypy_path = "."`, and `files = ["__init__.py", "waltz", "dashboard", "compat"]`. Add targeted `[[tool.mypy.overrides]]` entries with `ignore_missing_imports = true` only for Hermes host modules (`hermes_cli.*`, `gateway.*`, `tools.*`, `agent.*`, `hermes_constants`, `hermes_yaml`, `tui_gateway.*`, `plugins.*`) and optional `uvicorn`.

Fix the 11 mypy errors in `waltz/kernel/`:

- `waltz/kernel/store/routes.py` (2 errors): declare host helper `_parse_settings_json` under `if TYPE_CHECKING:` on `_RoutesStoreMixin`.
- `waltz/kernel/store/runs.py` (5 errors): fix `list[int]` vs `list[str]` variable reuse and any missing Mixin host declarations or narrowing.
- `waltz/kernel/briefing.py` (2 errors): narrow `Any | None` before assigning to `str` variables and declare any Mixin host attributes under `if TYPE_CHECKING:`.
- `waltz/kernel/payload.py` (1 error): resolve `no-redef` on `timer_entry`.
- `waltz/kernel/engine.py` (1 error): resolve the remaining strict error.

Verify `mypy waltz/kernel waltz/sources` passes with 0 errors, `pytest -rs`, `ruff check .`, `ruff format --check .`, and the `waltz/kernel/` zero-Hermes-import AST check all pass. (`__init__.py` imports `waltz.hermes_adapter.plugin` and is verified in Milestone 2.)

### Milestone 2: Hermes Adapter and Dashboard Strict Typing

Fix the 31 mypy errors in `waltz/hermes_adapter/` and 3 errors in `dashboard/plugin_api.py`:

- `waltz/hermes_adapter/scheduler_runner.py` (16 errors): declare host attributes (`_scheduler_thread`, `_last_prune_monotonic`, `_stop_event`, `store`, `engine`, etc.) under `if TYPE_CHECKING:` on `_SchedulerRunnerMixin` and annotate local variables where `has-type` fires.
- `waltz/hermes_adapter/tools.py` (7 errors): declare host attributes on `_ToolsAdapterMixin` and fix line 1091 where an `Any | None` value is passed as `int` to `render_outbox_payload` (validate/narrow to `int` explicitly rather than ignoring).
- `waltz/hermes_adapter/profile_scope.py` (4 errors): tighten `no-any-return` on helper factories using explicit narrowing or `cast` only at the untyped Hermes module boundary.
- `waltz/hermes_adapter/plugin.py` (2 errors), `connector_port.py` (1 error), `context_guard.py` (1 error): fix remaining strict typing issues.
- `dashboard/plugin_api.py` (3 errors): fix optional FastAPI/Starlette fallback type reassignments (`misc: Cannot assign to a type` and `assignment`) cleanly using `TYPE_CHECKING` or separate runtime alias variables.

Verify `mypy __init__.py waltz dashboard` passes with 0 errors, alongside `pytest -rs` and Ruff checks.

### Milestone 3: Compat Strict Typing and Plan Archival

Fix the 11 mypy errors in `compat/`:

- `compat/harness/profile.py` (4 errors): resolve `attr-defined` and typing issues without introducing any new Hermes private core imports (preserve Rule 9 compliance).
- `compat/harness/ollama.py` (3 errors): guard `None` before `.get()` on lines 227-228 (`union-attr`) and fix remaining error.
- `compat/test_06_webapp_gate.py` (2 errors): verify `uvicorn` override removes `import-not-found` and remove the unused `# type: ignore` comment.
- `compat/test_03_gateway_injection.py` (1 error) and `compat/conftest.py` (1 error): fix remaining strict errors.

Verify `mypy` (default configured targets: `__init__.py`, `waltz`, `dashboard`, `compat`) passes with 0 errors. Update this ExecPlan's living sections (`Progress`, `Surprises & Discoveries`, `Decision Log`, `Outcomes & Retrospective`) and move it to `docs/exec-plans/completed/2026-12-mypy-strict-typing.md`.

### CI Follow-up: Workflow Gate

Because pushing edits under `.github/workflows/` requires the GitHub `workflow` token scope, prepare a dedicated branch `ci/mypy-strict-gate` off `master` that installs `mypy` and `types-PyYAML` in the `lint` job of `.github/workflows/ci.yml` and runs `mypy`. Hand the branch to the user for `git push`, then open and merge the PR once CI passes green.

## Concrete Steps

All commands run from the repository root using the project Python 3.11 virtual environment (`.venv/bin/...`).

Milestone 1 verification:

    .venv/bin/mypy waltz/kernel waltz/sources
    .venv/bin/pytest -rs
    .venv/bin/ruff check .
    .venv/bin/ruff format --check .

Milestone 2 verification:

    .venv/bin/mypy __init__.py waltz dashboard
    .venv/bin/pytest -rs
    .venv/bin/ruff check .
    .venv/bin/ruff format --check .

Milestone 3 verification:

    .venv/bin/mypy
    .venv/bin/pytest -rs
    .venv/bin/ruff check .
    .venv/bin/ruff format --check .

Expected final mypy output:

    Success: no issues found in 69 source files

## Validation and Acceptance

Acceptance criteria for the completed plan:

1. Running `.venv/bin/mypy` from the repository root exits 0 and reports `Success: no issues found` across `__init__.py`, `waltz/`, `dashboard/`, and `compat/`.
2. `waltz/kernel/` and `waltz/sources/` have zero `ignore_missing_imports` overrides and zero Hermes core imports.
3. No production behavior regresses: `.venv/bin/pytest -rs` passes all offline tests (expected: 319+ passed, 2 skipped for optional Hermes core), and any bug fixes surfaced by mypy (such as `tools.py` `None` handling or `ollama.py` `None` guard) are covered by unit tests where appropriate.
4. `.venv/bin/ruff check .` and `.venv/bin/ruff format --check .` exit 0.
5. `compat/` introduces no new Hermes private core imports (Rule 9 compliance preserved).
6. `.github/workflows/ci.yml` runs `mypy` in the `lint` job and passes on GitHub Actions.

## Idempotence and Recovery

All type annotation and configuration edits are pure static typing or small defensive guards. Every milestone runs on its own git branch off `master` and is verified locally before pushing. If a milestone causes unexpected runtime test regressions, revert or adjust the branch commit before opening the PR without affecting `master`.

## Artifacts and Notes

Baseline dry-run summary (2026-12-19, mypy 2.5.0, Python 3.11):

    Total errors: 56
      waltz/hermes_adapter : 31 (attr-defined:17, no-any-return:6, assignment:4, has-type:3, arg-type:1)
      waltz/kernel         : 11 (attr-defined:6, assignment:4, no-redef:1)
      compat               : 11 (attr-defined:5, union-attr:3, no-any-return:1, import-not-found:1, unused-ignore:1)
      dashboard            :  3 (misc:2, assignment:1)
      waltz/sources        :  0
      __init__.py          :  0

## Interfaces and Dependencies

- Static type checker: `mypy>=1.14` (configured via `[tool.mypy]` in `pyproject.toml`, dev dependency only, zero runtime dependency added to the Hermes plugin).
- Type stubs: `types-PyYAML` (dev dependency only).
- Existing dev dependencies already providing inline type stubs: `fastapi`, `httpx`, `pytest`.
- Unbundled host overrides in `pyproject.toml` (`ignore_missing_imports = true`): `hermes_cli.*`, `gateway.*`, `tools.*`, `agent.*`, `hermes_constants`, `hermes_yaml`, `tui_gateway.*`, `plugins.*`, and `uvicorn`.
