# Triage Sandbox & Historical Replay (`waltz_list_inbox` and `waltz_preview_triage`)

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This repository maintains execution plans in accordance with `.agents/PLANS.md`.

## Purpose / Big Picture

Operators who edit `triage_instructions`, `triage_rules`, or `auto_actions` currently have to wait for live Inbox events to see whether a new rule matches and have no way to check for conflicts against recent stored events before saving through `waltz_configure`.

After this plan is implemented, an operator in Hermes chat can use two read-only, deterministic, zero-LLM tools. First, `waltz_list_inbox` browses or searches recent stored `inbox_events` (including non-ASCII queries such as Korean or Japanese text) and optional recent `runs` summaries for a bound route. Second, `waltz_preview_triage` validates unsaved `draft_settings` (`triage_instructions`, `triage_rules`, `auto_actions`) with `waltz_configure` parity and previews each item's exact Stage 3 `triage_context` (with `<reference_context>`), matched rules, Stage 4 `wake_payload_preview`, and a compact `diff` against saved settings.

The active Hermes chat session simulates triage decisions from `triage_context` and Auto-Action behavior from `wake_payload_preview`, with zero SQLite writes, zero `ctx.inject_message` wakes, zero LLM calls, and zero subprocesses inside Waltz.

## Progress

- [x] (2026-12-29 03:27Z) Authored PRD section `[TRG-004]` in `docs/prd/003-sources-triage-automation.md` and technical design in `docs/design/011-triage-sandbox.md`.
- [x] (2026-12-29 04:30Z) Authored active ExecPlan in `docs/exec-plans/active/triage-sandbox.md` and incorporated independent codebase review fixes.
- [x] (2026-12-29 04:45Z) Milestone 1: Implemented read-only `list_recent_inbox_events` in `waltz/kernel/store/inbox.py`, module-level `synthesize_payload` in `waltz/kernel/payload.py`, pure `waltz/kernel/sandbox.py`, and L1 kernel tests (`tests/waltz/kernel/test_sandbox.py`).
- [x] (2026-12-29 05:00Z) Milestone 2: Registered `waltz_list_inbox` and `waltz_preview_triage` in `waltz/hermes_adapter/tools.py`, `waltz/hermes_adapter/tool_schemas.py`, and `plugin.yaml`, and updated L1 adapter tests (`test_sandbox_tools.py`, `test_tool_schemas.py`, `test_plugin.py`) plus `compat/test_01_plugin_lifecycle.py` (7 -> 9 tools).
- [x] (2026-12-29 06:05Z) Milestone 3: Updated `skills/hermes-waltz/SKILL.md`, `docs/testing/acceptance-criteria.md` (`TRG-AC-005`, `SEC-AC-005`), and archived this plan to `docs/exec-plans/completed/2026-12-triage-sandbox.md`.

## Surprises & Discoveries

- Observation: `waltz/kernel/store/inbox.py` serializes `inbox_events.metadata_json` using `json.dumps(item.metadata, sort_keys=True, default=str)` with default `ensure_ascii=True`. Non-ASCII characters (such as Korean or Japanese titles and snippets) are stored as `\uXXXX` escape sequences in SQLite.
  Evidence: `waltz/kernel/store/inbox.py` line 423. Because of this, SQL `LIKE` on `metadata_json` misses non-ASCII queries; `list_recent_inbox_events` must decode `metadata_json` in Python and match with `str.casefold()`.

- Observation: `runs.changed_events` is an integer count column, not a JSON array in `runs.trace_json`. Regular wake traces store up to 50 items under `trace["items"]` (mixing `"seeded"`, `"unchanged"`, `"historical_absorbed"`, `"changed"`, and `"remind_due"`), while `outbox_retry` traces store `trace["items"] == []` with `trace["delivery"]["outbox_id"]`. Transient reminder fields (`remind_before_triggered`, `minutes_until_start`) live only in `trace["items"]` or `outbox.payload_data`, not in `inbox_events.metadata_json`.
  Evidence: `waltz/kernel/wake_stages.py:108-140, 488-503` and `waltz/kernel/outbox_drain.py:45-58`. `resolve_run_replay_items` must filter `trace["items"]` by `status in ("changed", "remind_due")`, fall back to `store.get_outbox_by_id(outbox_id)` + `_unpack_outbox_payload_data` when `trace["items"]` is empty, and overlay transient reminder keys onto fresh `inbox_events` rows.

- Observation: `waltz/sources/validation/rules.py` (`_validate_source_scoped_rules`) assigns random `uuid4().hex[:8]` IDs to rules missing `id`, and both `triage_context` and `wake_payload_preview` embed `id={rule_id}` verbatim.
  Evidence: `waltz/sources/validation/rules.py:63-80`, `waltz/kernel/triage.py:114-115`, `waltz/kernel/payload.py:409`. Assigning deterministic preview-only IDs (`draft-rule-<1-based-index>`, `draft-action-<1-based-index>`) before calling `apply_route_update` keeps preview outputs and `diff` flags deterministic across repeated calls.

- Observation: `.github/workflows/ci.yml` runs `compat/test_01_plugin_lifecycle.py` on every PR, and `tests/waltz/hermes_adapter/test_plugin.py` hardcodes the exact 7 registered tool names.
  Evidence: `tests/waltz/hermes_adapter/test_plugin.py:52-63` and `.github/workflows/ci.yml:196-255`. Updating `plugin.yaml`, `test_plugin.py`, and `compat/test_01_plugin_lifecycle.py` must land in Milestone 2 alongside tool registration rather than waiting for Milestone 3.

## Decision Log

- Decision: Keep the Triage Sandbox purely deterministic and zero-LLM (`waltz_list_inbox` + `waltz_preview_triage`) rather than invoking `ctx.llm` or `hermes chat --oneshot -Q` inside Waltz.
  Rationale: The active Hermes chat session can simulate triage and Auto-Action behavior directly from the exact Stage 3 `triage_context` and Stage 4 `wake_payload_preview`. Avoiding subprocesses removes latency, extra token spend, recursion-guard complexity, and the soft-guard risk of `full`-mode subprocesses executing external housekeeping tools.
  Date/Author: 2026-12-28 / Operator & Agent

- Decision: Limit `waltz_preview_triage` to 5 top-level inputs (`route_id`, `item_ids`, `run_id`, `synthetic_items`, `draft_settings`) and 3 `draft_settings` keys (`triage_instructions`, `triage_rules`, `auto_actions`), always evaluating per item with `<reference_context>` included.
  Rationale: Per-item evaluation prevents one urgent item from masking rule conflicts on routine items, makes `selected_item_ids` unambiguous (`[item.item_id]`) without a `simulated_decision` knob, and drops dead LLM-runtime keys (`triage_mode`, `triage_model`, `triage_provider`, `triage_timeout_sec`) that have no effect on deterministic previews.
  Date/Author: 2026-12-29 / Operator & Agent

- Decision: Return one effective preview per item (draft when `draft_settings` is supplied, otherwise saved settings) plus a lightweight `diff` against saved settings, rather than returning full `before` and `after` strings together.
  Rationale: Returning both full `before` and `after` strings for up to 10 items duplicates large `<reference_context>` and wake payload blocks in chat context. Compact `diff` metadata verifies rule matching changes deterministically without token bloat.
  Date/Author: 2026-12-29 / Operator & Agent

- Decision: Wrap all untrusted external text fields (`title`, `snippet`, non-empty `status`) in `<untrusted_external_excerpt>` with both `</untrusted_external_excerpt>` and `</reference_context>` escaped in `waltz_list_inbox` and `waltz_preview_triage` item summaries.
  Rationale: Both tools run inside the bound operator session right before `waltz_configure`; wrapping only `snippet` would leave attacker-controlled email subjects or custom-source statuses unwrapped.
  Date/Author: 2026-12-29 / Operator & Agent

- Decision: Keep `MAX_SNIPPET_LENGTH = 200` unchanged in this plan and track raising it separately in GitHub issue #197.
  Rationale: Snippet truncation happens at source ingestion time across six source adapters; `waltz_list_inbox` simply returns stored snippets as ingested.
  Date/Author: 2026-12-28 / Operator & Agent

## Outcomes & Retrospective

All three milestones are complete and verified:

- Design and ExecPlan landed in PR #196 (`docs/prd/003-sources-triage-automation.md`, `docs/design/011-triage-sandbox.md`, `docs/exec-plans/active/triage-sandbox.md`).
- Milestone 1 landed in PR #198 (`waltz/kernel/store/inbox.py`, `waltz/kernel/payload.py`, `waltz/kernel/sandbox.py`, `tests/waltz/kernel/test_sandbox.py`) with zero SQLite mutations and verified kernel layer isolation.
- Milestone 2 landed in PR #199 (`waltz/hermes_adapter/tool_schemas.py`, `waltz/hermes_adapter/tools.py`, `plugin.yaml`, `tests/waltz/hermes_adapter/test_sandbox_tools.py`, `test_tool_schemas.py`, `test_plugin.py`, `compat/test_01_plugin_lifecycle.py`) with L1 and L2 Hermes Compat suites passing for all 9 registered tools.
- Milestone 3 updated `skills/hermes-waltz/SKILL.md`, recorded `TRG-AC-005` and updated `SEC-AC-005` in `docs/testing/acceptance-criteria.md`, and archived this plan.

Key lesson: shifting from a subprocess-executing sandbox to pure deterministic kernel previews (`waltz_list_inbox` + `waltz_preview_triage` returning single effective per-item outputs plus compact `diff`) cut complexity and eliminated `full`-mode external side-effect risks while preserving exact Stage 3/Stage 4 fidelity. Follow-up `MAX_SNIPPET_LENGTH` tuning remains tracked separately in GitHub issue #197.

## Context and Orientation

Hermes Waltz is organized into four layers: `waltz/kernel/` holds pure Python and SQLite logic (with zero imports from `hermes_cli`, `gateway`, `waltz/sources/`, or `waltz/hermes_adapter/`); `waltz/sources/` holds Inbox source adapters and route configuration validators (`waltz/sources/validation/apply.py` exposes `apply_route_update(existing, update_body, available_source_types, *, merge_source_configs=True)`, which returns a validated copy of `RouteConfig` without touching SQLite); `waltz/hermes_adapter/` binds the kernel to the Hermes Agent plugin host (`tools.py` registers inbound `waltz_*` tools, `tool_schemas.py` stores their static JSON schemas, `context_guard.py` provides `_resolve_bound_session_key()`, and `profile_scope.py` provides `bind_profile_scope(owner_home)`); and `skills/hermes-waltz/SKILL.md` provides agent workflow instructions.

Existing kernel helpers already implement the exact formatting and context rules required for previews:

- `waltz/kernel/triage.py` defines `_filter_source_scoped_rules(raw_rules, present_sources)` and `_TriageStageMixin._build_triage_context(route, trigger, changed_items, reference_context=...)`.
- `waltz/kernel/store/inbox.py` defines `get_inbox_event(route_id, source, item_id)` and keyword-only `build_reference_context(route_id, *, changed_items, now_utc, route_timezone=None)`.
- `waltz/kernel/payload.py` defines `PayloadSynthesisInput` (with required `started_iso` and `digest_hash` fields), `_PayloadStageMixin._synthesize_payload(...)` (which uses `self._store` to render due timers via `_format_due_timers_lines`), `_PayloadStageMixin._compute_digest_hash(...)`, and `_unpack_outbox_payload_data(...)`.
- `waltz/kernel/formatting.py` defines `_extract_item_title(metadata, fallback="")` (`title -> subject -> summary -> label`, capped at 160 chars) and `waltz/kernel/lifecycle.py` defines `extract_item_lifecycle(metadata)`.
- `waltz/kernel/store/runs.py` defines `list_runs(route_id, *, limit=20, offset=0) -> tuple[list[dict[str, Any]], int]` (where each row uses keys `"id"`, `"started_at"`, `"trigger"`, `"decision"`, `"changed_events"`) and `get_run_detail(route_id, run_id)`. `waltz/kernel/store/outbox.py` defines `get_outbox_by_id(outbox_id)`.

## Plan of Work

Execute the work in three reviewable, PR-sized milestones. Each milestone must leave the repository green under `make check` and CI.

### Milestone 1: Pure Kernel Preview Module & Read-Only Inbox Search

At the end of Milestone 1, `WaltzStore` supports Unicode-safe read-only inbox search, `waltz/kernel/payload.py` exposes a standalone `synthesize_payload` helper, and `waltz/kernel/sandbox.py` runs deterministic per-item previews and `run_id` replays with full L1 test coverage.

In `waltz/kernel/store/inbox.py`, add `list_recent_inbox_events(self, route_id: str, *, source: str | None = None, query: str | None = None, limit: int = 20, max_scan: int = 2000) -> list[dict[str, Any]]` on `_InboxStoreMixin`. Filter `inbox_events` by `route_id` and, when `source` is non-empty, `LOWER(source) = LOWER(?)` so mixed-case `custom_sources` names match cleanly (mirroring `get_inbox_event`). Order by `last_seen_at DESC, source ASC, item_id ASC`, scanning up to `max_scan` rows when `query` is non-empty (or `limit` rows when `query` is empty). When `query` is non-empty, decode `metadata_json` in Python and match `query.strip().casefold()` against `item_id` and all string values (including strings inside list values such as `participants`) until `limit` matches are collected. Return parsed metadata alongside `source`, `item_id`, `kind`, `last_seen_at`, and `in_latest_poll` without writing to SQLite.

In `waltz/kernel/payload.py`, extract a pure module-level function `synthesize_payload(spec: PayloadSynthesisInput, *, store: WaltzStore | None = None, injected_auto_actions_out: list[dict[str, str]] | None = None, selection_counts_out: dict[str, int] | None = None) -> tuple[str, str]` and delegate `_PayloadStageMixin._synthesize_payload` to it (passing `store=self._store`). When `spec.due_timers` is empty, `store` is not required for timer formatting, though callers may still pass `store`.

Create `waltz/kernel/sandbox.py` with zero imports from `hermes_cli`, `gateway`, `waltz/sources/`, or `waltz/hermes_adapter/`. Define constants `MAX_PREVIEW_ITEMS = 10`, `MAX_LIST_INBOX_LIMIT = 50`, `MAX_QUERY_CHARS = 200`, and `ALLOWED_DRAFT_SETTINGS_KEYS = frozenset({"triage_instructions", "triage_rules", "auto_actions"})`, along with frozen dataclasses `TriagePreviewSnapshot`, `TriagePreviewDiff`, and `ItemPreviewResult`. Implement `resolve_run_replay_items(store, route_id, run_id) -> list[InboxItem]` to load `get_run_detail(route_id, run_id)`, filter `trace["items"]` for entries with `status in ("changed", "remind_due")`, fall back to `store.get_outbox_by_id(outbox_id)` + `_unpack_outbox_payload_data` when `trace["items"]` is empty (`outbox_retry` runs), prefer fresh `store.get_inbox_event(...)` metadata when present, and overlay transient reminder keys (`remind_before_triggered`, `minutes_until_start`) from the trace or outbox snapshot. Implement `build_synthetic_item(raw, index) -> InboxItem` to validate non-empty `source`, assign 1-based `sandbox-{index}` when `item_id` is omitted, and build an `InboxItem` with normalized metadata. Implement `preview_triage(store, route, items, *, now_utc, draft_route=None) -> list[ItemPreviewResult]`: for each item independently, call `store.build_reference_context(route.route_id, changed_items=[item], now_utc=now_utc, route_timezone=route.timezone)`, build `triage_context` and normalized `{"id", "title"}` matched rule lists via `_TriageStageMixin._build_triage_context` and `_filter_source_scoped_rules`, and synthesize `wake_payload_preview` via `synthesize_payload` using a hypothetical `TriageDecision(should_notify=True, urgency="normal", reason="sandbox preview", brief_hint="", selected_item_ids=(item.item_id,))` and identical deterministic `started_iso = format_utc_timestamp(now_utc)` and `digest_hash` across baseline and draft snapshots. When `draft_route` is provided, return the draft snapshot and compute `TriagePreviewDiff` (boolean `triage_context_changed` and `wake_payload_changed` plus `added_*`/`removed_*` title deltas) against the baseline snapshot without returning duplicate baseline full-text strings.

Add L1 tests in `tests/waltz/kernel/test_sandbox.py` and extend `tests/waltz/kernel/store/test_inbox.py`. Cover Unicode `query` search, mixed-case `source` filtering, `run_id` replay (both `trace["items"]` and `outbox_retry` fallback plus `remind_due` field overlay), per-item preview, `diff` accuracy (including instruction-only edits keeping the same title), `MAX_PREVIEW_ITEMS` enforcement, zero row-count changes across all SQLite tables, and an explicit AST/import-graph assertion verifying `waltz/kernel/sandbox.py` has zero imports from `waltz.sources`, `waltz.hermes_adapter`, `hermes_cli`, or `gateway`.

### Milestone 2: Adapter Tools (`waltz_list_inbox`, `waltz_preview_triage`), Manifest & CI Lifecycle Parity

At the end of Milestone 2, both tools are registered in the Hermes plugin with validated JSON schemas, `plugin.yaml` declares all 9 tools, and both L1 adapter tests and L2 `compat/test_01_plugin_lifecycle.py` pass.

In `waltz/hermes_adapter/tool_schemas.py`, define `_WALTZ_LIST_INBOX_SCHEMA` (properties: `route_id: string`, `source: string`, `query: string`, `limit: integer (1..50)`, `include_runs: boolean`) and `_WALTZ_PREVIEW_TRIAGE_SCHEMA` (properties: `route_id: string`, `item_ids: array[{source, item_id}]`, `run_id: integer`, `synthetic_items: array[object]`, `draft_settings: object` with `triage_instructions`, `triage_rules`, `auto_actions` and `additionalProperties: false`). Include tool descriptions stating that both tools are read-only and must not be called from Full Triage background runs.

In `waltz/hermes_adapter/tools.py`, declare `_owner_home: Path` on `_ToolsAdapterMixin` (already set by `WaltzPluginRuntime`) and wrap both new handlers in `with bind_profile_scope(self._owner_home):`. Add `_resolve_route_for_read(self, raw_route_id: Any)` that looks up an explicit `route_id` (`UNKNOWN_ROUTE` if missing) or resolves an omitted `route_id` strictly from `_resolve_bound_session_key()` (`SESSION_KEY_REQUIRED` if empty, `UNKNOWN_ROUTE` if unbound, `AMBIGUOUS_ROUTE` if multiple routes share the key). Implement `handle_list_inbox(self, args, **kwargs) -> str`: validate `limit` (`1..50`) and `query` (`<= 200` chars), call `self.store.list_recent_inbox_events(...)`, extract `title` via `_extract_item_title`, `timestamp` via `timestamp -> start -> due_at -> updated`, and `lifecycle` via `extract_item_lifecycle`, wrap untrusted text fields (`title`, `snippet`, and non-empty `status`) in `<untrusted_external_excerpt>...</untrusted_external_excerpt>` escaping both `</untrusted_external_excerpt>` and `</reference_context>`, and when `include_runs` is true unpack `runs, _total = self.store.list_runs(route_id, limit=10)` into `{"run_id": r["id"], "started_at": r["started_at"], "trigger": r.get("trigger", ""), "decision": r["decision"], "changed_count": r.get("changed_events", 0)}`.

Implement `handle_preview_triage(self, args, **kwargs) -> str`: resolve items in deterministic order (`item_ids` -> `run_id` -> `synthetic_items`, 1-based `sandbox-1..N` IDs), return `NOT_FOUND` for missing `item_ids` or unknown `run_id`, enforce `1 <= len(items) <= MAX_PREVIEW_ITEMS` (`INVALID_ARGUMENT` otherwise), treat `draft_settings: None` or `{}` as no draft (`has_draft: false`, `diff: null`), reject unknown `draft_settings` keys with `INVALID_ARGUMENT`, assign deterministic preview-only IDs (`draft-rule-<index>`, `draft-action-<index>`) to draft rules omitting `id`, validate via `apply_route_update(existing, prepared_draft, self.registry.available_types(), merge_source_configs=True)` without calling `upsert_route`, call `preview_triage(...)`, and flatten each `ItemPreviewResult` into `{"item": {"source", "item_id", "kind", "title": <wrapped>}, "triage_context", "matched_triage_rules", "matched_auto_actions", "wake_payload_preview", "diff"}`. Register both tools in `register_tools()`.

Update `plugin.yaml` (`provides_tools`), `tests/waltz/hermes_adapter/test_plugin.py` (`test_register_reexport_and_cleanup`), and `compat/test_01_plugin_lifecycle.py` from 7 tools to 9 tools so every CI job stays green on the Milestone 2 PR. Add L1 adapter tests in `tests/waltz/hermes_adapter/test_tools.py` and `tests/waltz/hermes_adapter/test_tool_schemas.py` covering schema validation, `waltz_list_inbox` search/escaping/run projection, `waltz_preview_triage` allowlist, `apply_route_update` parity, deterministic draft IDs, error codes (`SESSION_KEY_REQUIRED`, `AMBIGUOUS_ROUTE`, `UNKNOWN_ROUTE`, `NOT_FOUND`, `INVALID_ARGUMENT`), and zero calls to `FilterPort`, `DeliveryPort`, or `upsert_route`.

### Milestone 3: Operator Skill Guide, Acceptance Criteria Map & Plan Archival

At the end of Milestone 3, Hermes has operator guidance for the sandbox loop, `docs/testing/acceptance-criteria.md` tracks `TRG-AC-005` and updated `SEC-AC-005`, and this ExecPlan is archived under `docs/exec-plans/completed/`.

In `skills/hermes-waltz/SKILL.md`, document `waltz_list_inbox` and `waltz_preview_triage` in Section 1 and add a concise rule-testing workflow subsection: gather recent stored items via `waltz_list_inbox` plus 1-3 `synthetic_items`, call `waltz_preview_triage` with `draft_settings`, simulate triage from `triage_context` + `diff` and Auto-Actions from `wake_payload_preview`, and call `waltz_configure` only after operator confirmation. In `docs/testing/acceptance-criteria.md`, add `TRG-AC-005` under Section 3 (`TRG`) and update `SEC-AC-005` from "all 7 tools" to "all 9 tools". After all milestones merge and pass CI, move this file to `docs/exec-plans/completed/2026-12-triage-sandbox.md` (using the completion month) and update `docs/exec-plans/active/README.md` and `docs/exec-plans/completed/README.md`.

## Concrete Steps

All commands run from the repository root in a dedicated git worktree.

1. Bootstrap the worktree virtualenv if `.venv/` does not exist:

       uv venv --python 3.12 .venv
       uv pip install --python .venv/bin/python --group dev

2. Run full local lint, typecheck, JS checks, and L1 tests with skip reporting:

       PATH="$PWD/.venv/bin:$PATH" make check PYTHON="$PWD/.venv/bin/python" RUFF="$PWD/.venv/bin/ruff" MYPY="$PWD/.venv/bin/mypy"
       .venv/bin/python -m pytest -rs

   Expected output: `ruff check`, `ruff format --check`, `mypy`, `js-check`, and `pytest` all exit with code 0 and zero unexpected skipped tests.

3. Run targeted kernel and adapter tests during Milestone 1 and Milestone 2:

       .venv/bin/python -m pytest -rs tests/waltz/kernel/test_sandbox.py tests/waltz/kernel/store/test_inbox.py tests/waltz/kernel/test_import_graph.py tests/waltz/hermes_adapter/test_tools.py tests/waltz/hermes_adapter/test_tool_schemas.py tests/waltz/hermes_adapter/test_plugin.py

4. Run the L2 plugin lifecycle test against an installed Hermes compatibility checkout:

       .venv/bin/python compat/run.py --hermes-src <path-to-hermes-agent> --hermes-python <path-to-hermes-venv-python> --suite core -- -k test_01_plugin_lifecycle

   Expected output: `test_01_plugin_lifecycle` passes with 9 registered tools and zero unexpected `hermes plugins validate` warnings.

## Validation and Acceptance

Acceptance is verified by the following observable behaviors:

1. Calling `waltz_list_inbox(route_id="personal", source="gmail", query="항공편", limit=5, include_runs=True)` returns matching Korean-titled `inbox_events` stored as ASCII-escaped JSON in SQLite, wraps `title`, `snippet`, and non-empty `status` in `<untrusted_external_excerpt>` with closing-tag escaping, returns mapped `recent_runs` summaries, and leaves SQLite unchanged.
2. Calling `waltz_preview_triage` with `item_ids`, `run_id` (both normal wake and `outbox_retry` runs), or `synthetic_items` and a `draft_settings` patch containing `triage_instructions`, `triage_rules`, and `auto_actions` rejects invalid rules or disallowed keys with `waltz_configure` parity, produces deterministic preview IDs for rules omitting `id`, returns one effective per-item `triage_context` (with `<reference_context>` using `route.timezone`), `matched_triage_rules`, `matched_auto_actions`, `synthesize_payload`-generated `wake_payload_preview`, and compact `diff`, and leaves every SQLite table (`routes`, `inbox_events`, `outbox`, `triage_results`, `runs`, `timers`) untouched with zero calls to `FilterPort` or `DeliveryPort`.
3. All existing and new tests pass under `make check` and `pytest -rs`, including the explicit `waltz/kernel/sandbox.py` layer-boundary test.
4. `compat/test_01_plugin_lifecycle.py` verifies all 9 tools register cleanly and pass `hermes plugins validate`.

## Idempotence and Recovery

Both new tools are strictly read-only and perform no schema migrations or state mutations, so every step and test run is safe to repeat indefinitely. If a milestone fails mid-way, fix the failing module or revert the branch commit without any database migration rollback.

## Artifacts and Notes

- PRD specification: `docs/prd/003-sources-triage-automation.md` (`Section 6. [TRG-004]`)
- Technical design: `docs/design/011-triage-sandbox.md`
- Related follow-up issue (out of scope): GitHub issue #197 (`MAX_SNIPPET_LENGTH` increase)

## Interfaces and Dependencies

In `waltz/kernel/store/inbox.py`:

    def list_recent_inbox_events(
        self,
        route_id: str,
        *,
        source: str | None = None,
        query: str | None = None,
        limit: int = 20,
        max_scan: int = 2000,
    ) -> list[dict[str, Any]]: ...

In `waltz/kernel/payload.py`:

    def synthesize_payload(
        spec: PayloadSynthesisInput,
        *,
        store: WaltzStore | None = None,
        injected_auto_actions_out: list[dict[str, str]] | None = None,
        selection_counts_out: dict[str, int] | None = None,
    ) -> tuple[str, str]: ...

In `waltz/kernel/sandbox.py`:

    MAX_PREVIEW_ITEMS = 10
    MAX_LIST_INBOX_LIMIT = 50
    MAX_QUERY_CHARS = 200
    ALLOWED_DRAFT_SETTINGS_KEYS = frozenset(
        {"triage_instructions", "triage_rules", "auto_actions"}
    )

    @dataclass(frozen=True)
    class TriagePreviewSnapshot:
        triage_context: str
        matched_triage_rules: list[dict[str, str]]
        matched_auto_actions: list[dict[str, str]]
        wake_payload_preview: str

    @dataclass(frozen=True)
    class TriagePreviewDiff:
        triage_context_changed: bool
        wake_payload_changed: bool
        added_triage_rules: list[str]
        removed_triage_rules: list[str]
        added_auto_actions: list[str]
        removed_auto_actions: list[str]

    @dataclass(frozen=True)
    class ItemPreviewResult:
        item: InboxItem
        preview: TriagePreviewSnapshot
        diff: TriagePreviewDiff | None

    def resolve_run_replay_items(
        store: WaltzStore,
        route_id: str,
        run_id: int,
    ) -> list[InboxItem]: ...

    def build_synthetic_item(
        raw: Mapping[str, Any],
        index: int,
    ) -> InboxItem: ...

    def preview_triage(
        store: WaltzStore,
        route: RouteConfig,
        items: Sequence[InboxItem],
        *,
        now_utc: datetime,
        draft_route: RouteConfig | None = None,
    ) -> list[ItemPreviewResult]: ...

---

Revision note (2026-12-29): Incorporated independent Carbon codebase review findings across PRD 003, Design 011, and this ExecPlan: corrected `runs.trace_json` replay semantics (`trace["items"]` + `outbox_retry` fallback + `remind_due` field overlay), fixed `build_reference_context` keyword-only args and `route_timezone`, corrected `_PayloadStageMixin` / `PayloadSynthesisInput` / `store` signature, replaced non-existent `_run_in_profile_scope` with `with bind_profile_scope(self._owner_home):`, moved `plugin.yaml`, `test_plugin.py`, and `compat/test_01_plugin_lifecycle.py` into Milestone 2 for green per-PR CI, added deterministic preview rule IDs, tightened `[SEC-001]` wrapping for `title`/`status`/`snippet`, and aligned `compat/run.py` CLI invocation and `docs/exec-plans/active/README.md`.
