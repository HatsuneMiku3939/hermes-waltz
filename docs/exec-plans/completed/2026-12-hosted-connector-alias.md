# First-Class `connector_alias` Across All Built-In Hosted Connectors

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

Maintain this document in accordance with `.agents/PLANS.md` from the repository root.

## Purpose / Big Picture

PR #219 added `extra_params.connector_alias` persistence and refetch forwarding for the three Google sources (`gmail`, `googlecalendar`, and `googletasks`). Two gaps remain. First, `linear` and `notion` do not participate in alias persistence, pinned-alias immutability, or refetch forwarding, and `LinearSource._resolve_assignee_id()` calls `connectors__linear__GET_CURRENT_USER` with `{}` instead of the route's alias. Second, hiding `connector_alias` inside `extra_params` mixes account routing with arbitrary upstream list parameters and forces operators to type raw JSON in the Webapp UI.

After this plan is complete, operators will configure `connector_alias` as a first-class top-level option across all five built-in hosted connectors (`gmail`, `googlecalendar`, `googletasks`, `linear`, and `notion`) via `waltz_bind`, `waltz_configure`, or the Webapp sidebar UI. Waltz will trim and persist `connector_alias`, forward it on list polls, `LinearSource` `GET_CURRENT_USER` lookups, and single-item refetches, and block changing or clearing a pinned alias on the same route. Routes already configured with PR #219's `extra_params.connector_alias` will continue working through automatic normalization on validation, restore, and Desktop UI saves.

## Progress

- [x] (2026-12-30 12:40Z) M1: Updated `docs/prd/004-built-in-connectors.md`, `docs/design/007-built-in-connectors.md`, `docs/design/README.md`, and `docs/exec-plans/active/README.md` with the first-class `connector_alias` contract across all five built-in hosted connectors, authored this ExecPlan at `docs/exec-plans/active/hosted-connector-alias.md`, and incorporated Carbon codebase-verified design review fixes.
- [x] (2026-12-31 06:20Z) M2: Implemented top-level `connector_alias` across all five hosted connector adapters (`resolve_connector_alias()` in `connector_helpers.py`, `poll()` / `GET_CURRENT_USER` / `refetch_items()`), `SourceRegistry`, `source_configs` validation and cross-format `deep_merge_source_configs()`, `apply_route_update()`, and `waltz_bind` persistence (`_persist_hosted_connector_specs()`) with PR #219 `extra_params.connector_alias` backward compatibility and offline regression tests in `tests/waltz/hermes_adapter/test_hosted_connector_alias.py`.
- [x] (2026-12-31 06:25Z) M3: Exposed `connector_alias` across all five hosted connector Desktop UI subpanels (`desktop/src/` -> `desktop/plugin.js`) with pinned read-only state and legacy `extra_params.connector_alias` migration, updated `tool_schemas.py`, `skills/hermes-waltz/SKILL.md`, and `README.md`, verified all checks green, and archived this ExecPlan to `docs/exec-plans/completed/2026-12-hosted-connector-alias.md`.

## Surprises & Discoveries

- Observation: `LinearSource._resolve_assignee_id()` (`waltz/sources/linear.py:154-183`) calls `connectors__linear__GET_CURRENT_USER` with an empty dict `{}` (`waltz/sources/linear.py:167-171`) whenever `assignee_id == "me"`. Without forwarding `connector_alias` on that auxiliary call, a multi-account Linear route would resolve `"me"` against the host's default account instead of the selected alias.
  Evidence: Direct inspection of `waltz/sources/linear.py:154-183` on `master` (`08670b8`).

- Observation: `GenericConnectorSource` (`custom_sources` with `kind: "connector"`) only performs a single `poll()` call with persisted `params` and has no `refetch_items()` or auxiliary lookups; `GenericPluginSource` (`phone_*` and custom plugins) and `GenericMcpSource` do not dispatch through hosted connectors at all.
  Evidence: Direct inspection of `waltz/sources/generic_connector.py`, `waltz/sources/generic_plugin.py`, `waltz/sources/generic_base.py`, and `waltz/sources/validation/custom_sources.py` on `master` (`08670b8`).

- Observation: Desktop UI (`desktop/src/components/route-card/settingsValidation.mjs`) replaces `source_configs` on `PUT /routes/{route_id}` (`merge_source_configs=False`). If `desktop/src/drafts.mjs` does not read legacy `extra_params.connector_alias` into the top-level draft field (and strip it from the `extra_params` JSON textarea), saving an upgraded PR #219 route from the Webapp would fail `check_hosted_connector_bindings()` or leave duplicate keys.
  Evidence: Direct inspection of `desktop/src/drafts.mjs` and `desktop/src/components/route-card/settingsValidation.mjs` on `master` (`08670b8`).

## Decision Log

- Decision: Promote `connector_alias` to a first-class top-level option on `source_configs.<source>` and on all five built-in hosted connector constructors instead of keeping it inside `extra_params`.
  Rationale: Separates account selection from upstream list API parameters, makes adapter constructors and schemas explicit, and enables a dedicated Webapp UI input field with read-only pinned state.
  Date/Author: 2026-12-30 / maintainer decision.

- Decision: Keep `docs/design/007-built-in-connectors.md` strictly focused on the canonical top-level `connector_alias` contract, and document PR #219 `extra_params.connector_alias` backward-compatibility normalization here in the ExecPlan.
  Rationale: Keeps the long-lived design document free of transitional migration details while guaranteeing zero breakage for routes created under PR #219.
  Date/Author: 2026-12-30 / maintainer decision.

- Decision: Scope first-class `connector_alias` enforcement to the five built-in hosted connectors (`HOSTED_CONNECTOR_SOURCES = {"gmail", "googlecalendar", "googletasks", "linear", "notion"}`), excluding `phone_reminders`, `phone_calendar`, `mcp`, `plugin`, and generic `custom_sources`.
  Rationale: Local/plugin and MCP sources do not use hosted connector dispatch, and generic `custom_sources` (`kind: "connector"`) already persist `params` and have no refetch or auxiliary calls.
  Date/Author: 2026-12-30 / maintainer decision.

## Outcomes & Retrospective

All three milestones (M1 docs PR #220, M2 backend first-class `connector_alias` + PR #219 compatibility PR #221, and M3 Desktop UI + operator docs/schemas + ExecPlan archival) are complete and verified against offline Python tests, strict mypy, ruff, Desktop UI unit tests and bundle drift checks, Dashboard JS syntax checks, and `tests/waltz/kernel/test_import_graph.py`. Promoting `connector_alias` to a top-level field cleanly separated account routing from upstream list parameters while keeping PR #219 `extra_params.connector_alias` routes backward-compatible across validation, SQLite restores, cross-format merges, and Desktop UI saves. This ExecPlan is archived at `docs/exec-plans/completed/2026-12-hosted-connector-alias.md`.

## Context and Orientation

Hermes Waltz is organized into four layers: pure-Python kernel and SQLite store (`waltz/kernel/`), read-only Inbox source adapters and config validation (`waltz/sources/`), Hermes runtime glue (`waltz/hermes_adapter/`), and operator UI (`dashboard/`, `desktop/`).

In `waltz/sources/`:
- `connector_helpers.py` defines `refetch_connector_items(..., connector_alias: str | None = None)`.
- `gmail.py` (`GmailSource`), `googlecalendar.py` (`GoogleCalendarSource`), and `googletasks.py` (`GoogleTasksSource`) currently read `self._extra_params.get("connector_alias")` when calling `refetch_connector_items()`.
- `linear.py` (`LinearSource`) calls `LINEAR_GET_CURRENT_USER_TOOL` in `_resolve_assignee_id()`, `LINEAR_LIST_ISSUES_TOOL` in `poll()`, and `LINEAR_GET_ISSUE_TOOL` via `refetch_connector_items()` in `refetch_items()`, none of which forward `connector_alias` yet.
- `notion.py` (`NotionSource`) calls `NOTION_QUERY_DATABASE_TOOL` in `poll()` and `NOTION_FETCH_ROW_TOOL` via `refetch_connector_items()` in `refetch_items()`, without `connector_alias` forwarding yet.
- `registry.py` wires `_build_googlecalendar`, `_build_gmail`, `_build_googletasks`, `_build_linear`, and `_build_notion`.
- `validation/source_configs.py` currently defines `GOOGLE_SOURCES` and `check_google_bindings()` checking `extra_params["connector_alias"]`, and `validation/apply.py` invokes `check_google_bindings()`.

In `waltz/hermes_adapter/`:
- `tools_config.py` defines `_persist_google_specs()` invoked inside `handle_bind()` before `_configure_route_sources()`.
- `tool_schemas.py` defines `WALTZ_BIND_SCHEMA` and `WALTZ_CONFIGURE_SCHEMA`.

In `desktop/src/`:
- `drafts.mjs` initializes route form drafts from persisted `route.settings.source_configs`.
- `components/route-card/settingsValidation.mjs` validates and builds the `PUT /routes/{route_id}` payload.
- `components/route-card/sources/` contains the five source subpanels (`GmailSourceSubpanel.mjs`, `GoogleCalendarSourceSubpanel.mjs`, `GoogleTasksSourceSubpanel.mjs`, `LinearSourceSubpanel.mjs`, `NotionSourceSubpanel.mjs`), bundled into `desktop/plugin.js` via `node scripts/build_desktop_plugin.mjs`.

Key terms used in this plan:
- `connector_alias`: Optional opaque string passed to Hermes hosted connector tool calls to select one account among multiple connected accounts for the same app.
- Pinned alias: A `connector_alias` already saved on a route's `source_configs.<source>`. Because `inbox_events` keys items by `(route_id, source, item_id)`, a pinned alias cannot be changed or removed on the same route.

## Plan of Work

Work proceeds in three milestones, each delivered as a reviewable PR merged to `master` with a merge commit.

### Milestone 1: Design Documentation and Execution Plan

Update `docs/prd/004-built-in-connectors.md` (shared invariant, dedicated options across all five built-in hosted connectors, and user-visible acceptance criteria), `docs/design/007-built-in-connectors.md` (Purpose, Section 3, Sections 4.1–4.3, Sections 5.1, 5.4–5.5, and Section 7), `docs/design/README.md`, and `docs/exec-plans/active/README.md`, and author this ExecPlan at `docs/exec-plans/active/hosted-connector-alias.md`. No runtime code changes in M1.

### Milestone 2: Backend First-Class `connector_alias`, Generalization, and PR #219 Compatibility

First, add a small shared helper `resolve_connector_alias(connector_alias: str | None, extra_params: dict[str, Any] | None) -> tuple[str | None, dict[str, Any]]` in `waltz/sources/connector_helpers.py`. The helper copies `extra_params` (default `{}`), strips and prefers an explicit `connector_alias` when non-empty, and falls back to popping a non-empty string `extra_params.pop("connector_alias", None)` on the shallow copy when `connector_alias` is omitted (always removing `"connector_alias"` from the returned list-only `extra_params` copy so `extra_params` cannot shadow `self._connector_alias`). Calling this helper inside `__init__` on all five adapters (`GmailSource`, `GoogleCalendarSource`, `GoogleTasksSource`, `LinearSource`, and `NotionSource`) keeps direct Python callers and legacy PR #219 routes consistent across `poll()`, `LinearSource._resolve_assignee_id()`, and `refetch_items()`. In each adapter's `poll()`, apply `arguments["connector_alias"] = self._connector_alias` last when non-`None`. In `LinearSource._resolve_assignee_id()`, build `arguments = {"connector_alias": self._connector_alias}` when `self._connector_alias` is set, else `{}`. In `refetch_items()` across all five adapters, pass `connector_alias=self._connector_alias` to `refetch_connector_items()`. In `waltz/sources/registry.py`, update `_build_googlecalendar`, `_build_gmail`, `_build_googletasks`, `_build_linear`, and `_build_notion` to pass `connector_alias=config.get("connector_alias")` (without `str(...)` coercion so `None` stays `None`).

Second, generalize validation and binding guards in `waltz/sources/validation/source_configs.py` and `waltz/sources/validation/apply.py`. Replace `GOOGLE_SOURCES` with `HOSTED_CONNECTOR_SOURCES = frozenset({"gmail", "googlecalendar", "googletasks", "linear", "notion"})` and replace `check_google_bindings` with `check_hosted_connector_bindings` (exporting it from `waltz/sources/validation/__init__.py` as well). Add `extract_connector_alias(cfg: Mapping[str, Any]) -> str | None` that reads top-level `cfg.get("connector_alias")` and falls back to `(cfg.get("extra_params") or {}).get("connector_alias")`, returning `val.strip()` when `isinstance(val, str) and val.strip()` else `None`.

Update `deep_merge_source_configs()` for `source_name in HOSTED_CONNECTOR_SOURCES` so cross-format updates between legacy `extra_params.connector_alias` and top-level `connector_alias` reach `check_hosted_connector_bindings()` cleanly instead of triggering a false single-payload conflict: before applying `raw_cfg`, promote any legacy `base["extra_params"]["connector_alias"]` to `base["connector_alias"]` (popping it from a copied `base["extra_params"]`); and if `raw_cfg` supplies `extra_params.connector_alias` without top-level `"connector_alias"`, clear `base.pop("connector_alias", None)` before merging `extra_params`.

Inside `_validate_common_source_fields()` for `source_name in HOSTED_CONNECTOR_SOURCES`, implement PR #219 backward-compatibility normalization:
- Validate top-level `"connector_alias"` if present: must be a non-empty string (`isinstance(val, str) and val.strip()`); trim whitespace.
- Validate legacy `extra_params["connector_alias"]` if present: must be a non-empty string; trim whitespace.
- If both are present and their trimmed values differ, raise `ValueError(f"{source_name}: conflicting connector_alias values between top-level config and extra_params.")`.
- Promote the validated trimmed alias to `cleaned["connector_alias"]`. If `"extra_params"` was present in input, pop `"connector_alias"` from `cleaned["extra_params"]` and leave `{}` when empty (matching `validate_extra_params`); do not insert `"extra_params"` when absent from input.
- Enforce `cleaned.get("name", source_name) == source_name` whenever `connector_alias` is configured.

In `check_hosted_connector_bindings(previous, updated)`, compare `extract_connector_alias(previous.get(name, {}))` against `extract_connector_alias(updated.get(name, {}))`. If `previous` had a pinned alias (at top level or in legacy `extra_params`) and the updated alias differs or is `None`, raise `ValueError(f"{name}: use a new route to change or remove connector_alias.")`.

Third, generalize `waltz/hermes_adapter/tools_config.py`. Rename `_persist_google_specs()` to `_persist_hosted_connector_specs()` covering `HOSTED_CONNECTOR_SOURCES`. Detect account-bound specs using explicit key-presence checks on `inline` so invalid explicit values (`None`, `""`, `"  "`, `42`) are never skipped before seeding:

    extract_connector_alias(previous) is not None
    or "connector_alias" in inline
    or (isinstance(params, dict) and "connector_alias" in params)

Preserve fail-closed duplicate detection (`names.count(name) != 1`), deep-merge onto `previous`, run `validate_source_configs()` and `check_hosted_connector_bindings()`, write `settings["source_configs"] = configs` when `configs` is non-empty (or `"source_configs"` was already in `settings`), and normalize the spec entry to `name`. On a top-level pinned route, passing `{"connector_alias": None}` (or `""`) attempts to clear the pinned alias and fails closed in `validate_source_configs()` / `check_hosted_connector_bindings()`, whereas passing `{"extra_params": None}` clears only upstream list `extra_params` while preserving top-level `connector_alias` (on an un-migrated legacy SQLite route whose alias still lives only in `previous["extra_params"]["connector_alias"]`, passing `{"extra_params": None}` attempts to drop the legacy alias and is rejected).

Fourth, add and update offline tests. Rename or expand `tests/waltz/hermes_adapter/test_google_connector_alias.py` into `tests/waltz/hermes_adapter/test_hosted_connector_alias.py` covering all five `HOSTED_CONNECTOR_SOURCES`:
- Top-level `connector_alias` on list polls and refetch (verifying no list-only `extra_params` leak into refetch, and `extra_params={"connector_alias": "shadow"}` cannot override top-level `connector_alias="work"`).
- `LinearSource` with `assignee_id="me"`, `connector_alias="work"`, and `extra_params={"list_only": True}` forwarding only `{"connector_alias": "work"}` to `GET_CURRENT_USER` (and caching `_resolved_me_id`), plus zero `GET_CURRENT_USER` calls when `assignee_id=""` or an explicit UUID.
- `NotionSource` multi-database and multi-page polls forwarding `connector_alias` on every database/page call and refetch.
- SQLite reopen and partial `waltz_bind` rebind persistence (including whitespace trimming).
- PR #219 `extra_params.connector_alias` promotion, single-payload conflict rejection, legacy persisted SQLite route restore, cross-format `waltz_configure` / `waltz_bind` mutation rejection (`"use a new route"`), and `waltz_configure` (`merge_source_configs=True`) pinning for the first time vs. rejecting changes/removal.
- Invalid/blank/non-string/renamed/duplicate rejection before seeding, and top-level `{"connector_alias": None}` rejection vs. `{"extra_params": None}` preserving top-level pinned alias while still rejecting legacy-only removal.

### Milestone 3: Desktop UI Field, Tool Schemas, Operator Docs, and Archival

Place any shared connector-alias helper (such as reading canonical or legacy `extra_params.connector_alias` and stripping it from formatted `extra_params`) in `desktop/src/formatters.mjs` so the zero-dependency concatenation bundler (`scripts/build_desktop_plugin.mjs`) avoids duplicate top-level identifier collisions.

Update `desktop/src/drafts.mjs` to expose `gmailConnectorAlias`, `gcalConnectorAlias`, `gtConnectorAlias`, `linearConnectorAlias`, and `notionConnectorAlias` plus matching pinned-state flags derived from the saved route's `connector_alias` or legacy `extra_params.connector_alias`, stripping legacy `connector_alias` from the formatted `extra_params` JSON string so saving migrates cleanly.

Update `desktop/src/components/route-card/settingsValidation.mjs`:
- Trim and include top-level `connector_alias` when non-empty on all five hosted source payloads.
- Reject any `"connector_alias"` key entered inside the `extra_params` JSON editor with a clear validation message directing operators to the dedicated `connector_alias` field.
- In `buildRouteSettingsPayload(draft, route, availableSources)`, enforce pinned-alias immutability against `route.settings.source_configs` and preserve pinned `connector_alias` when a previously pinned source chip is unchecked (`!draft.sources.includes(source)`), so `PUT /routes/{route_id}` (`merge_source_configs=False`) does not fail `check_hosted_connector_bindings()`.

Update all five subpanels under `desktop/src/components/route-card/sources/` (`GmailSourceSubpanel.mjs`, `GoogleCalendarSourceSubpanel.mjs`, `GoogleTasksSourceSubpanel.mjs`, `LinearSourceSubpanel.mjs`, `NotionSourceSubpanel.mjs`) to render a `connector_alias` text input with helper text explaining that aliases are pinned per route and rendering the input disabled/read-only once pinned.

Rebuild `desktop/plugin.js` with `node scripts/build_desktop_plugin.mjs` and add round-trip, legacy-migration, JSON-editor rejection, and unchecked-pinned-chip unit tests in `desktop/tests/drafts.test.mjs` and `desktop/tests/routeCardSettingsValidation.test.mjs`.

Update `waltz/hermes_adapter/tool_schemas.py` (`WALTZ_BIND_SCHEMA` and `WALTZ_CONFIGURE_SCHEMA`), `skills/hermes-waltz/SKILL.md`, and `README.md` (generalizing the `Selecting a Google account` section to cover all five built-in hosted connectors using top-level `connector_alias`). Move this ExecPlan to `docs/exec-plans/completed/2026-12-hosted-connector-alias.md` and update both `docs/exec-plans/active/README.md` and `docs/exec-plans/completed/README.md` once M3 is verified.

## Concrete Steps

All commands run from the repository root (or the dedicated task worktree). In a fresh worktree without `.venv`, bootstrap Python 3.12 with dev dependencies first:

    uv venv --python 3.12 .venv
    uv pip install --python .venv/bin/python --group dev

For M1 (docs-only verification):

    git status -sb
    git diff --stat

For M2 and M3 (full lint, format, strict typing, Desktop JS bundle/tests, dashboard syntax, and pytest):

    node scripts/build_desktop_plugin.mjs
    PATH="$PWD/.venv/bin:$PATH" make check PYTHON="$PWD/.venv/bin/python" RUFF="$PWD/.venv/bin/ruff" MYPY="$PWD/.venv/bin/mypy"
    .venv/bin/python -m pytest -rs

Expected outcome: `ruff check`, `ruff format --check`, `mypy`, `node scripts/build_desktop_plugin.mjs --check`, `desktop/tests/**/*.test.mjs`, `node --check dashboard/dist/index.js`, and `pytest -rs` (including `tests/waltz/kernel/test_import_graph.py`) all pass with zero errors.

## Validation and Acceptance

- M1: `docs/design/007-built-in-connectors.md`, `docs/design/README.md`, and `docs/exec-plans/active/hosted-connector-alias.md` are internally consistent, have valid repository-relative paths, and reflect the pure top-level design in `007` plus PR #219 compatibility in this ExecPlan.
- M2: Running `.venv/bin/python -m pytest -rs tests/waltz/hermes_adapter/test_hosted_connector_alias.py tests/waltz/sources/test_linear.py tests/waltz/sources/test_notion.py` passes all new cases:
  - All five built-in hosted connectors pass `connector_alias` on list polls and pass only `connector_alias` (no list-only `extra_params`) on `refetch_items()`.
  - `LinearSource` passes `{"connector_alias": "<alias>"}` on `GET_CURRENT_USER` when `assignee_id="me"`.
  - Top-level `connector_alias` and legacy `extra_params.connector_alias` both normalize to trimmed top-level `connector_alias`, persist across SQLite reopen and partial `waltz_bind`, and reject conflicting values or pinned-alias mutations.
  - `make check` and `pytest -rs` pass with zero regressions.
- M3: `node scripts/build_desktop_plugin.mjs --check`, `node --test 'desktop/tests/**/*.test.mjs'`, and `make check` pass; Desktop drafts round-trip `connector_alias` (including legacy `extra_params.connector_alias` migration) across all five built-in hosted connectors.

## Idempotence and Recovery

All changes are additive and backward-compatible with no SQLite schema migration. Running `node scripts/build_desktop_plugin.mjs` and `make check` is idempotent. If a milestone PR needs revision before merge, edit files on the milestone branch and re-run `make check` and `pytest -rs`. Legacy routes stored with `extra_params.connector_alias` remain readable at runtime and upgrade cleanly to top-level `connector_alias` on the next validated save.

## Artifacts and Notes

No runtime artifacts are produced in M1. M2 and M3 test outputs will be summarized here upon completion.

## Interfaces and Dependencies

In `waltz/sources/connector_helpers.py`:

    def resolve_connector_alias(
        connector_alias: str | None,
        extra_params: dict[str, Any] | None,
    ) -> tuple[str | None, dict[str, Any]]: ...

In `waltz/sources/validation/source_configs.py`:

    HOSTED_CONNECTOR_SOURCES: frozenset[str] = frozenset(
        {"gmail", "googlecalendar", "googletasks", "linear", "notion"}
    )

    def extract_connector_alias(cfg: Mapping[str, Any]) -> str | None: ...
    def check_hosted_connector_bindings(previous: dict[str, Any], updated: dict[str, Any]) -> None: ...

In `waltz/hermes_adapter/tools_config.py`:

    def _persist_hosted_connector_specs(
        specs: list[Any], settings: dict[str, Any], available_types: tuple[str, ...]
    ) -> list[Any]: ...

In `waltz/sources/{gmail,googlecalendar,googletasks,linear,notion}.py`, each built-in hosted connector constructor adds:

    connector_alias: str | None = None
