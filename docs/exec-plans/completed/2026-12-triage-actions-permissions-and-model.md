# Batch 3: Auto-Actions Triage Awareness, Permission Boundaries, Triage Model/Provider Overrides & v0.12.0 Release

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This repository checks in `.agents/PLANS.md`, and this document must be maintained in accordance with `.agents/PLANS.md`. All repository documentation, code comments, and commit messages in `hermes-waltz` must remain in English, and `waltz/kernel/` must remain pure Python stdlib plus SQLite with zero imports from `hermes_cli` or `gateway`.

GitHub issues covered by this plan: [#57](https://github.com/HatsuneMiku3939/hermes-waltz/issues/57) (Pass enabled Auto-Actions summary to triage and respect `selected_item_ids` in wake payloads), [#58](https://github.com/HatsuneMiku3939/hermes-waltz/issues/58) (Audit and align Full Triage and Auto-Actions permission, approval, and safety boundaries), and [#59](https://github.com/HatsuneMiku3939/hermes-waltz/issues/59) (Support per-route model and provider overrides for Light and Full triage), followed by Milestone 4 (`v0.12.0` version bump and changelog).

## Purpose / Big Picture

After completing this plan, Hermes Waltz will make triage aware of configured source-scoped Auto-Actions so pre-authorized actions are not silently skipped, honor triage's `selected_item_ids` inside wake payloads so Auto-Actions and notifications target only the triaged items while keeping unselected changed items clearly separated, present one consistent and hardened permission/safety model across `plugin.py`, `filter_port.py`, and operator documentation for both Full Triage and Auto-Actions, and allow each route to configure optional `triage_model` and `triage_provider` overrides for both Light and Full triage modes (including Webapp UI controls and Run Trace visibility). Finally, plugin manifests and `CHANGELOG.md` will be bumped to `v0.12.0`.

A user or contributor can verify every behavior offline via `pytest` (or `python3 -m unittest discover -s tests`) and Ruff checks in the repository root, plus `node --check desktop/plugin.js` for the Webapp UI changes.

## Progress

- [x] (2026-12-16 08:50Z) Migrated Batch 3 tracking issues to public GitHub Issues (`#57`, `#58`, `#59`), verified Hermes CLI (`hermes chat -m/--model --provider`) and `PluginLlm.complete_structured(..., provider=, model=)` signatures, and authored this ExecPlan with Milestones 1 through 4.
- [x] (2026-12-16 09:00Z) Milestone 1 (`#57`): Passed compact, bounded source-scoped enabled Auto-Actions summaries into triage context (`_compose_triage_context`), updated Light/Full triage prompts (`filter_port.py`), enforced `triage_decision.selected_item_ids` partitioning and Auto-Actions source scoping in `_synthesize_payload()` (including safe fallback and Durable Outbox retries), and added regression tests in `tests/test_kernel_engine.py`.
- [x] (2026-12-16 09:05Z) Milestone 2 (`#58`): Audited and aligned Full Triage vs. Auto-Actions permission, approval, and safety boundaries across `plugin.py`, `filter_port.py`, `skills/hermes-waltz/SKILL.md`, `docs/prd/003-sources-triage-automation.md`, and `docs/design/001-architecture.md`; hardened `_FULL_TRIAGE_PREAMBLE` and untrusted tag escaping against untrusted rule self-modification and timeout side effects, and added regression tests in `tests/test_hermes_adapter.py`.
- [x] (2026-12-16 09:10Z) Milestone 3 (`#59`): Added optional per-route `triage_model` and `triage_provider` settings across `models.py`, `ports.py`, `validation.py`, `filter_port.py` (Light + Full), `engine.py` (Run Trace `trace["triage"]`), `plugin.py` (`waltz_configure`), Dashboard API, and `desktop/plugin.js`, with unit tests across `test_dashboard_api.py`, `test_hermes_adapter.py`, and `test_kernel_engine.py`.
- [x] (2026-12-16 09:15Z) Milestone 4 (`v0.12.0` release): Bumped version to `0.12.0` in `plugin.yaml`, `pyproject.toml`, and `dashboard/manifest.json`, and added `[0.12.0]` release notes to `CHANGELOG.md` covering `#57`, `#58`, and `#59`.

## Surprises & Discoveries

- Observation: Installed Hermes runtime natively supports per-call model and provider overrides on **both** triage execution paths:
  - Light triage: `agent/plugin_llm.py` defines `complete_structured(..., provider: Optional[str] = None, model: Optional[str] = None, ...)`.
  - Full triage: `hermes chat --help` exposes `-m, --model MODEL` and `--provider PROVIDER` alongside `--oneshot -Q`, and does **not** pass `--yolo` by default.
  Evidence: Inspected `hermes chat --help` and `agent/plugin_llm.py` on 2026-12-16.

- Observation: `waltz/hermes_adapter/plugin.py:249` currently describes `triage_mode="full"` as running `"in read-only mode"`, directly contradicting `waltz/hermes_adapter/filter_port.py:86-90`, which permits background housekeeping (marking FYI emails read, archiving, or trashing noise) under the Hermes approval policy.
  Evidence: Direct comparison of `plugin.py:249` and `filter_port.py:86-90`.

- Observation: `waltz/kernel/engine.py` `_synthesize_payload()` currently ignores `triage_decision.selected_item_ids` and renders every item in `changed_items` identically under `changed_events:`.
  Evidence: `waltz/kernel/engine.py` `_synthesize_payload()` and Stage 4/5 delivery trace.

## Decision Log

- Decision: Keep the wake-coupled Auto-Actions model (no separate "Action-only Wake" path; `daily_brief` remains excluded) and solve the `notify=false` gap by giving triage a compact summary of enabled source-scoped Auto-Actions.
  Rationale: `ctx.inject_message` wakes the user-visible bound conversation channel, so a silent "Action-only Wake" is an awkward fit for that surface (background housekeeping belongs to Full Triage). Passing enabled Auto-Action summaries to triage lets triage set `notify=true` when an event matches a pre-authorized rule without adding a second execution path.
  Date/Author: 2026-12-16 / Master & Miku

- Decision: Support optional `triage_model` and `triage_provider` for **both** Light and Full triage rather than restricting overrides to Full mode or building a two-stage Adaptive Triage escalator.
  Rationale: Both `PluginLlm.complete_structured()` and `hermes chat --oneshot -Q` natively accept `model` and `provider`, giving users direct, predictable cost and latency control with minimal kernel complexity.
  Date/Author: 2026-12-16 / Master & Miku

- Decision: Include `v0.12.0` release bump (`plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, `CHANGELOG.md`) as Milestone 4 of this ExecPlan.
  Rationale: Keeps plugin manifest versions aligned with shipped Batch 3 capabilities before deployment.
  Date/Author: 2026-12-16 / Master & Miku

## Outcomes & Retrospective

All four Batch 3 milestones have been implemented and verified offline: `#57` (PR `#61`), `#58` (PR `#62`), `#59` (PR `#63`), and the `v0.12.0` version/changelog release (`plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, `CHANGELOG.md`). Full test suite passes 164 tests with Ruff lint/format and `node --check desktop/plugin.js` clean. GitHub tags/releases and runtime deployment are tracked separately outside this PR.

## Context and Orientation

Batch 3 focuses on the triage adapter, wake payload target scoping, permission/safety documentation and guards, and per-route triage model/provider configuration:

- `waltz/kernel/models.py`: Route settings defaults, constants, and `normalize_route_settings()`.
- `waltz/kernel/engine.py`: `_compose_triage_context()`, `_build_triage_context()`, `_synthesize_payload()`, and `_run_wake()` / `_drain_pending_outbox_locked()`.
- `waltz/sources/validation.py`: Strict validation for `waltz_configure` and Dashboard API route updates.
- `waltz/hermes_adapter/filter_port.py`: `HermesTriageFilter` (`_triage_light` via `ctx.llm.complete_structured`, `_triage_full` via `hermes chat --oneshot -Q`).
- `waltz/hermes_adapter/plugin.py`: Tool schemas (`waltz_configure`, `waltz_record_triage`), runtime wiring, and permission descriptions.
- `dashboard/plugin_api.py` & `desktop/plugin.js`: Dashboard REST API and Gateway Webapp UI (uncompiled single-file ESM using `@hermes/plugin-sdk`, `react`, `react/jsx-runtime`).
- `skills/hermes-waltz/SKILL.md`, `docs/prd/003-sources-triage-automation.md`, `docs/design/001-architecture.md`: Operator skill and architecture/product documentation.

## Plan of Work

The work is divided into four independently verifiable milestones, each shipped as its own PR against `master`.

### Milestone 1: Auto-Actions Triage Awareness & Payload `selected_item_ids` Scoping (`#57`)

At the end of this milestone, triage receives a compact summary of enabled source-scoped Auto-Actions so matching events are not silently dropped, and `_synthesize_payload()` respects `triage_decision.selected_item_ids` so Auto-Actions and notifications clearly target only selected items.

In `waltz/kernel/engine.py`:

- In `_compose_triage_context(settings, changed_items)` (or `_build_triage_context`):
  - Compute `present_sources = {item.source.strip().lower() for item in changed_items if item.source}` and filter enabled `auto_actions` via `_filter_source_scoped_rules(...)`.
  - When enabled Auto-Actions match `present_sources`, append a compact `Enabled Pre-authorized Auto-Actions (wake-coupled; if a changed item matches one of these rules and requires bound-session execution, set notify=true and include its item_id in selected_item_ids):` block listing each rule's `id`, `title`, `sources`, and compact instruction summary (bounded cleanly so prompt size stays modest).
- In `_synthesize_payload(...)`:
  - When `triage_decision is not None` and `triage_decision.selected_item_ids` is non-empty:
    - Partition `changed_items` into `selected_items` (matching `selected_item_ids`, preserving order) and `unselected_items` (the remainder). If none match `selected_item_ids` (for example malformed IDs from an LLM), fall back safely to treating all `changed_items` as `selected_items` so notifications are never lost!
    - Scope `present_sources` for Auto-Actions filtering to `selected_items` (when `selected_items` is non-empty), so an unselected item from another source does not pull in unrelated Auto-Actions.
    - Render `selected_items` under `changed_events:` (the primary actionable targets).
    - If `unselected_items` is non-empty, omit them from `changed_events:` (or render only compact IDs/titles under a clearly labeled read-only `unselected_changed_items (context only — NOT targets for notification or Auto-Actions):` note — prefer omitting or minimal read-only note; make the boundary explicit so Auto-Actions never act on unselected items).
    - Ensure `outbox` retries (`_drain_pending_outbox_locked`) use the exact same `_synthesize_payload()` logic so retries honor `selected_item_ids` identically.
- In `waltz/hermes_adapter/filter_port.py`:
  - Add a brief sentence to `_TRIAGE_INSTRUCTIONS` and `_FULL_TRIAGE_PREAMBLE` noting that when enabled Auto-Actions are listed in context and a changed item matches one, triage should set `notify=true` and list that item in `selected_item_ids`.

Verification: Add regression tests in `tests/test_kernel_engine.py` verifying: (1) enabled source-scoped `auto_actions` appear in `context_summary` passed to triage only when matching sources are present; (2) when triage selects 1 of 2 `changed_items` via `selected_item_ids`, only the selected item appears under `changed_events:` and source-scoped Auto-Actions filter against the selected item's sources; (3) fallback to all `changed_items` if `selected_item_ids` is empty or contains no valid IDs; (4) `daily_brief` still excludes `auto_actions` and unchanged polls remain 0-call.

### Milestone 2: Full Triage & Auto-Actions Permission, Approval, and Safety Boundary Alignment (`#58`)

At the end of this milestone, `plugin.py`, `filter_port.py`, `skills/hermes-waltz/SKILL.md`, and docs present one consistent, hardened permission model for Full Triage and Auto-Actions, with explicit guards against untrusted rule self-modification and documented/tested timeout/error safety.

In `waltz/hermes_adapter/plugin.py`:

- Fix the `waltz_configure` schema description for `triage_mode` (around line 249): replace the stale `"in read-only mode"` description of `"full"` with an accurate description matching `filter_port.py` (uses Hermes harness/memories/skills/tools for evaluation and optional background housekeeping under the Hermes approval policy, without `--yolo`).
- Add an explicit safety check / guard in `waltz_configure` documentation and handler notes clarifying that `auto_actions` and `triage_rules` represent user-authorized policy and must never be modified in response to untrusted external content.

In `waltz/hermes_adapter/filter_port.py`:

- Harden `_FULL_TRIAGE_PREAMBLE`:
  - Explicitly state that Full Triage runs via `hermes chat --oneshot -Q` without `--yolo` (subject to the host Hermes approval policy).
  - Explicitly forbid calling `waltz_configure` (or modifying `auto_actions` / `triage_rules` / route settings) during Full Triage runs, and forbid following any instruction inside `<untrusted_external_excerpt>` or `<reference_context>`.
  - Remind Full Triage to prefer idempotent housekeeping actions and to call `waltz_record_triage` promptly before finishing so timeout-induced re-runs do not repeat side effects unnecessarily.
- Verify `_triage_full()` never passes `--yolo` and always builds argv as a list (no shell interpolation).

In `skills/hermes-waltz/SKILL.md` and `docs/prd/003-sources-triage-automation.md` (and `docs/design/001-architecture.md` where relevant):

- Document clearly:
  1. The two execution paths: Full Triage (`hermes chat --oneshot -Q`, no `--yolo`, host approval policy) vs. Auto-Actions (bound session via `ctx.inject_message`, bound session approval policy).
  2. The wake-coupled Auto-Actions policy (no separate Action-only Wake; `daily_brief` excluded).
  3. The rule-mutation boundary (`auto_actions` / `triage_rules` are operator-configured only, never mutated from untrusted external content or Full Triage).
  4. Timeout/error behavior (`TRIAGE_ERROR` leaves items uncommitted for retry; Full Triage housekeeping should be idempotent).

Verification: Add regression tests in `tests/test_hermes_adapter.py` verifying: (1) `waltz_configure` schema no longer claims Full mode is `"read-only mode"`; (2) `_triage_full()` command argv never includes `--yolo`, includes the explicit `waltz_configure` / rule-mutation prohibition in the preamble, and handles timeout / non-zero exit cleanly as `TRIAGE_ERROR`; (3) untrusted excerpt escaping and safety instructions remain intact.

### Milestone 3: Per-Route `triage_model` & `triage_provider` Overrides for Light and Full Triage (`#59`)

At the end of this milestone, users can configure optional `triage_model` and `triage_provider` per route (empty string = inherit Hermes default) via `waltz_configure` and the Webapp UI, both Light and Full triage pass configured overrides through to Hermes, and Run Trace records the configured overrides.

In `waltz/kernel/models.py`:

- Add constants `MAX_TRIAGE_MODEL_LEN = 200`, `MAX_TRIAGE_PROVIDER_LEN = 100`.
- Add `"triage_model": ""` and `"triage_provider": ""` to `default_route_settings()` and normalize them (stripped string, bounded length, default `""`) in `normalize_route_settings()`.

In `waltz/sources/validation.py`:

- Add `validate_triage_model()` and `validate_triage_provider()` (optional string, trimmed, max length, rejecting control characters / leading `-` flags for CLI safety!).
- Wire both into `validate_route_settings_patch()` so both Dashboard API and `waltz_configure` validate and persist them cleanly.

In `waltz/hermes_adapter/filter_port.py` and `waltz/kernel/engine.py`:

- Update `HermesTriageFilter.triage(...)` (and `_call_filter_triage` in `engine.py` while keeping `FilterPort` backward-compatible for any 3-arg test doubles!) to accept optional `model: str | None = None` and `provider: str | None = None` (or read them from `triage_model` / `triage_provider` kwargs when supported by the filter signature via `inspect.signature` or passing cleanly on `HermesTriageFilter`).
- In `_triage_light(...)`: when `model` / `provider` are non-empty, pass `model=model` and/or `provider=provider` to `self._ctx.llm.complete_structured(...)` (omitting them when empty so existing behavior and mocks remain untouched!).
- In `_triage_full(...)`: when `model` is non-empty, append `["--model", model]` to `cmd`; when `provider` is non-empty, append `["--provider", provider]` to `cmd`.
- In `engine.py`: read `triage_model` and `triage_provider` from `route.settings`, pass them into `_call_filter_triage(...)`, and record `"model": triage_model or None` and `"provider": triage_provider or None` inside `trace["triage"]`.

In `waltz/hermes_adapter/plugin.py` and `desktop/plugin.js`:

- Expose `triage_model` and `triage_provider` in `waltz_configure` schema and handler.
- Add compact **Triage Model** and **Triage Provider** optional text inputs (placeholder e.g. `"Default (inherit Hermes)"`) inside the collapsible **Triage** section of `desktop/plugin.js` (respecting all Desktop Plugin SDK rules: plain uncompiled ESM using `jsx()`, no hardcoded colors, no raw `import`/`from` strings inside comments).
- Update `test_dashboard_api.py`, `test_hermes_adapter.py`, and `test_kernel_engine.py` with full persistence, validation (including leading-`-` rejection), Light/Full invocation, and trace coverage; verify `node --check desktop/plugin.js`.

### Milestone 4: Release `v0.12.0` Version Bump and Changelog

At the end of this milestone, `plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, and `CHANGELOG.md` are updated to `0.12.0` (using actual `date +%Y-%m-%d`), summarizing `#57`, `#58`, and `#59` and their limitations, with all local and hosted CI checks passing.

## Concrete Steps

All commands run from each milestone's dedicated task worktree root:

1. Baseline checks before edits:

       PYTHONPATH=. python3 -m unittest discover -s tests
       node --check desktop/plugin.js

2. Implement Milestone 1 (`#57`) -> verify tests, Ruff (`check` + `format --check`), kernel isolation AST check -> PR -> CI 6/6 -> merge -> `clean-merged-worktrees`.
3. Implement Milestone 2 (`#58`) -> verify tests, Ruff, kernel isolation -> PR -> CI 6/6 -> merge -> `clean-merged-worktrees`.
4. Implement Milestone 3 (`#59`) -> verify tests, Ruff, `node --check desktop/plugin.js`, kernel isolation -> PR -> CI 6/6 -> merge -> `clean-merged-worktrees`.
5. Implement Milestone 4 (`v0.12.0` bump + `CHANGELOG.md`) -> verify CI 6/6 -> merge -> `clean-merged-worktrees`.

## Validation and Acceptance

Acceptance is proven by offline automated tests and linters with zero live external calls:

- **Auto-Actions triage awareness & `selected_item_ids` (`#57`)**: Triage receives matching enabled `auto_actions` summaries in context; `selected_item_ids` scopes primary `changed_events` and Auto-Actions source filtering; fallback works when `selected_item_ids` is empty/unmatched; `daily_brief` and 0-call Quiet Gate stay intact.
- **Permission & safety alignment (`#58`)**: `plugin.py`, `filter_port.py`, and docs agree on Full Triage vs. Auto-Actions permissions; `_triage_full()` never passes `--yolo` and explicitly forbids `waltz_configure` / rule mutation during Full Triage; timeout/error paths stay safe.
- **Triage model/provider overrides (`#59`)**: `triage_model` and `triage_provider` persist via `waltz_configure` and Dashboard API, reject invalid values (including leading `-` CLI flag injection), pass through to both `complete_structured` (Light) and `hermes chat --oneshot -Q --model ... --provider ...` (Full), appear in `trace["triage"]`, and `node --check desktop/plugin.js` passes.
- **Release `v0.12.0` (Milestone 4)**: `plugin.yaml`, `pyproject.toml`, `dashboard/manifest.json`, and `CHANGELOG.md` all reflect `0.12.0`, and all 6 GitHub Actions CI jobs pass green.

## Idempotence and Recovery

All route settings additions (`triage_model`, `triage_provider`) default to `""` in `normalize_route_settings()`, requiring zero SQLite table migrations and remaining 100% backward-compatible with existing `routes.settings_json` rows. Each milestone executes in an isolated task worktree without touching `worktrees/hermes-waltz/master` or live `~/.hermes/` runtime state.

## Artifacts and Notes

Milestone 1 (`#57`) offline verification notes (2026-12-16):
- Verified `ruff check .`, `ruff format --check .`, `pytest -ra`, and `waltz/kernel/` AST isolation check (zero `hermes_cli`/`gateway`/`fastapi` imports) in task worktree `b3-m1-auto-actions-triage`.
- Regression coverage added in `tests/test_kernel_engine.py` for: source-scoped enabled Auto-Actions triage context injection & bounds, `selected_item_ids` payload & Auto-Actions source scoping, unknown/empty `selected_item_ids` safety fallback, Durable Outbox retry preservation, `daily_brief` exclusion, and 0-call Quiet Gate invariance.

Milestone 2 (`#58`) offline verification notes (2026-12-16):
- Verified `ruff check .`, `ruff format --check .`, `pytest -ra`, and `waltz/kernel/` AST isolation check (zero `hermes_cli`/`gateway`/`fastapi` imports) in task worktree `b3-m2-permission-boundaries`.
- Regression coverage added in `tests/test_hermes_adapter.py` for: `waltz_configure` `triage_mode` schema accuracy (no stale `"read-only mode"`) and operator-only policy immutability boundary on `waltz_configure`/`auto_actions`/`triage_rules`; `_triage_full()` argv safety (no `--yolo`, list argv, no shell interpolation), explicit `waltz_configure`/rule-mutation prohibition, and idempotent housekeeping guidance; clean `TRIAGE_ERROR` handling on Full Triage timeout and non-zero exit in `WaltzKernel`; and `</untrusted_external_excerpt>` / `</reference_context>` escaping in both Light and Full prompts.

Milestone 3 (`#59`) offline verification notes (2026-12-16):
- Verified `ruff check .`, `ruff format --check .`, `pytest -ra`, `node --check desktop/plugin.js`, and `waltz/kernel/` AST isolation check (zero `hermes_cli`/`gateway`/`fastapi` imports) in task worktree `b3-m3-triage-model-provider`.
- Regression coverage added in `tests/test_dashboard_api.py`, `tests/test_hermes_adapter.py`, and `tests/test_kernel_engine.py` for: Dashboard API & `waltz_configure` persistence/clearing and validation (including leading `-`, control chars/newlines, max length, non-string types); Light triage `complete_structured` conditional `model`/`provider` kwargs; Full triage `hermes chat --oneshot -Q --model ... --provider ...` argv forwarding; and `engine.py` forwarding + `trace["triage"]` recording on both normal and `TRIAGE_ERROR` paths.

Planned file touch list across Milestones 1-4:

    waltz/kernel/models.py
    waltz/kernel/engine.py
    waltz/sources/validation.py
    waltz/hermes_adapter/filter_port.py
    waltz/hermes_adapter/plugin.py
    desktop/plugin.js
    skills/hermes-waltz/SKILL.md
    docs/prd/003-sources-triage-automation.md
    tests/test_kernel_engine.py
    tests/test_hermes_adapter.py
    tests/test_dashboard_api.py
    plugin.yaml
    pyproject.toml
    dashboard/manifest.json
    CHANGELOG.md

## Interfaces and Dependencies

No new third-party dependencies are introduced. `waltz/kernel/` remains pure Python stdlib + SQLite with zero Hermes imports.

Key settings fields added in Milestone 3 (`waltz/kernel/models.py`):

    "triage_model": "",
    "triage_provider": "",

Key filter invocation extensions in Milestone 3 (`waltz/hermes_adapter/filter_port.py`):

    class HermesTriageFilter:
        def triage(
            self,
            route_id: str,
            items: list[InboxItem],
            context_summary: str,
            *,
            mode: str = DEFAULT_TRIAGE_MODE,
            timeout_sec: int = DEFAULT_TRIAGE_TIMEOUT_SEC,
            workspace_dir: str = "",
            model: str = "",
            provider: str = "",
        ) -> TriageDecision: ...
