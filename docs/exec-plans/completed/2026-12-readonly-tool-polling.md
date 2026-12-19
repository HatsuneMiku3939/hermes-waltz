# Support Plain MCP and Plugin Tools as Read-Only Inbox Sources (Issue #75)

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document must be maintained in accordance with `.agents/PLANS.md` from the repository root.


## Purpose / Big Picture

After this change, an operator can dynamically attach any read-only Hermes plain MCP server tool (such as `github/list_notifications` from the official GitHub MCP server) or any read-only Hermes plugin tool as a Waltz Inbox source using `custom_sources`, with JSON arguments and field mappings for items, stable IDs, titles, timestamps, and snippets. Waltz polls these sources without a model turn, seeds a silent baseline on bind, detects new or updated items through snapshot hashing, and routes changed items through normal triage while isolating errors from sibling sources such as `gmail` and `googlecalendar`. Existing `phone_reminders` and `phone_calendar` sources move onto `PluginToolPort` / `HermesPluginToolAdapter` while preserving their current configuration surface and behavior.

Route-level `custom_sources` entries act as the dynamic explicit opt-in, matching the existing `GenericConnectorSource` workflow without maintaining a duplicate static tool allowlist in `plugin.yaml` / `config.yaml`. Plain MCP calls remain gated by Hermes's per-profile `plugins.entries.<plugin_id>.mcp_allowlist` in `config.yaml` (default-deny), and every MCP or plugin tool must pass deterministic read-only policy validation (required read-only verb tokens, write/execution verb denial, high-risk core tool blocking, and reserved prefix blocking) both at save time and immediately before every dispatch.


## Progress

- [x] (2026-12-18 15:00Z) Milestone 1: Authored `docs/design/004-readonly-tool-polling.md`, updated `docs/design/README.md` and `docs/prd/003-sources-triage-automation.md`, and created this ExecPlan at `docs/exec-plans/active/readonly-tool-polling.md`.
- [x] (2026-12-19 10:15Z) Revised Milestone 1 docs during review: removed retired `weather` reference, simplified the trust model to dynamic `custom_sources` opt-in + Hermes `mcp_allowlist`, generalized first-class `builtin_allowlist`, retired `DevicePort` / `HermesDeviceAdapter` in M4, and established full three-way symmetry (`connector` / `mcp` / `plugin`) across ports, generic sources, and Hermes adapters.
- [x] (2026-12-19 10:42Z) Milestone 2: Implemented pure-Python `tool_policy.py`, `mcp_port.py`, `plugin_port.py`, `item_mapping.py`, `generic_mcp.py`, `generic_plugin.py`, and `SourceRegistry` / `validation.py` extensions with unit tests.
- [x] (2026-12-19 10:52Z) Milestone 3: Implemented `HermesMcpToolAdapter` (`waltz/hermes_adapter/mcp_port.py`), `HermesPluginToolAdapter` (`waltz/hermes_adapter/plugin_port.py`), shared `redaction.py`, runtime + Dashboard wiring, unit tests, and offline `compat/test_02_connector_dispatch.py` runtime contract tests.
- [x] (2026-12-19 10:58Z) Milestone 4: Refactored `PhoneRemindersSource` and `PhoneCalendarSource` onto `PluginToolPort`, retired `DevicePort` and `HermesDeviceAdapter`, and migrated/expanded regression tests.
- [x] (2026-12-19 11:45Z) Milestone 5: Added operator docs (`README.md` GitHub MCP example, `skills/hermes-waltz/SKILL.md` `custom_sources` + `mcp_allowlist` + 64 KB `perPage`/`limit` sizing guidance), verified live GitHub MCP polling (`search_pull_requests` + `TRUNCATED_RESPONSE` fail-closed at `perPage: 100` -> `DELIVERED` at `perPage: 20` with reduced fields), and archived this ExecPlan to `docs/exec-plans/completed/2026-12-readonly-tool-polling.md`.


## Surprises & Discoveries

- Observation: `PluginContext.call_mcp` in Hermes truncates raw responses above 65,536 characters by appending `"… [truncated]"` before calling `json.loads`, and returns `{"ok": True, "result": <raw or parsed>, "truncated": True}`.
  Evidence: Inspected Hermes `PluginContext._mcp_envelope` (`_MCP_RESULT_CHAR_CAP = 65536`). Treating `truncated: True` as a fail-closed `TRUNCATED_RESPONSE` source error prevents partially cut JSON or truncated lists from silently looking like empty polls.

- Observation: Hermes registers connected MCP server tools into the general tool registry under `mcp_<server>_<tool>` names, which `ctx.dispatch_tool` can invoke.
  Evidence: Blocking the `mcp_*` prefix on the `kind: "plugin"` path ensures MCP tools cannot bypass `ctx.call_mcp` and Hermes's server-level `mcp_allowlist`.

- Observation: `waltz/sources/validation.py` currently filters only `t != "connector"` out of `validate_sources`.
  Evidence: `waltz/sources/validation.py` line 45. Adding `"mcp"` and `"plugin"` factories to `SourceRegistry` requires excluding `{"connector", "mcp", "plugin"}` from built-in `route.sources` validation so custom-only kinds cannot be saved as built-in sources.

- Observation: Live GitHub MCP verification (`search_pull_requests`) confirmed Hermes's 64 KB `ctx.call_mcp` truncation guard in practice.
  Evidence: Polling with `perPage: 100` returned `TRUNCATED_RESPONSE: MCP tool response was truncated and rejected fail-closed.` as designed; lowering `perPage` to `20` and projecting required fields (`number`, `title`, `state`, `draft`, `html_url`, `updated_at`) succeeded with `changed_events: 20`, `decision: DELIVERED`, and `source_errors: []`. Added page-size and field-projection guidance to `skills/hermes-waltz/SKILL.md`.

- Observation: `waltz/hermes_adapter/plugin.py` currently hardcodes `{"type": "connector"}` when building `custom_sources` adapters in `_configure_route_sources`.
  Evidence: `waltz/hermes_adapter/plugin.py` line 919. This must switch to `entry.get("kind") or "connector"` and pass `mcp_port` and `plugin_port`.


## Decision Log

- Decision: Split generic sources into `GenericMcpSource` (`waltz/sources/generic_mcp.py`) and `GenericPluginSource` (`waltz/sources/generic_plugin.py`) sharing `waltz/sources/item_mapping.py` with `GenericConnectorSource`, instead of a single branching `GenericToolSource`.
  Rationale: Matches `GenericConnectorSource` constructor signatures without optional port/server branching, keeps each generic source thin and strongly typed, and preserves complete three-way symmetry (`connector` / `mcp` / `plugin`) across ports, sources, and Hermes adapters.
  Date/Author: 2026-12-19 / Review revision

- Decision: Split MCP and plugin ports and adapters into separate modules (`waltz/sources/mcp_port.py`, `waltz/sources/plugin_port.py`, `waltz/hermes_adapter/mcp_port.py`, `waltz/hermes_adapter/plugin_port.py`) with shared pure policy helpers in `waltz/sources/tool_policy.py`.
  Rationale: MCP (`ctx.call_mcp`, `_mcp_envelope`, `truncated: True`, `PermissionError`, `timeout_sec`) and plugin tools (`ctx.dispatch_tool`, plain JSON/dict) have distinct contracts. Separating them mirrors `connector_port.py`, keeps constructors minimal, and lets `PhoneRemindersSource` / `PhoneCalendarSource` depend only on `PluginToolPort`.
  Date/Author: 2026-12-19 / Review revision

- Decision: Retire `DevicePort` (`waltz/sources/device_port.py`) and `HermesDeviceAdapter` (`waltz/hermes_adapter/device_port.py`) in Milestone 4 instead of keeping thin wrapper shims around `HermesPluginToolAdapter`.
  Rationale: `HermesDeviceAdapter` duplicates `HermesPluginToolAdapter.call_readonly`, and `waltz/sources/phone.py` already handles mobile `status` (`succeeded`/`pending`/`running`/`expired`) and `result.data` unwrapping directly. Removing the duplicate port and adapter simplifies `SourceRegistry` and `WaltzPluginRuntime` while preserving 100% backward compatibility for `phone_reminders` and `phone_calendar` route configurations.
  Date/Author: 2026-12-19 / Review revision

- Decision: Allow first-class source adapters to declare code-reviewed `builtin_allowlist` entries on their dedicated `HermesMcpToolAdapter` / `HermesPluginToolAdapter` instance while keeping dynamic `custom_sources` strictly filtered by `READONLY_ACTION_VERBS` + deny-list.
  Rationale: First-class sources (starting with `phone_reminders` and `phone_calendar`, where `mobile_calendar_events` has no read verb token) can freely target vetted read-only tools regardless of naming convention, while dynamic `custom_sources` remain protected by deterministic read-verb filtering without inheriting any first-class allowlist.
  Date/Author: 2026-12-19 / Review revision

- Decision: Use dynamic route-level `custom_sources` entries (plus Hermes's existing `mcp_allowlist` for MCP servers) as the explicit opt-in instead of adding duplicate `allowed_readonly_mcp_tools` / `allowed_readonly_plugin_tools` keys to `plugin.yaml` / `config.yaml`.
  Rationale: Operators expect to add and remove custom sources dynamically through `waltz_configure` or the Dashboard UI, matching `GenericConnectorSource`. Requiring separate static tool allowlists in `config.yaml` on top of Hermes's `mcp_allowlist` and `custom_sources` added friction and required fragile direct `config.yaml` parsing from the Dashboard backend. Security is preserved by requiring a read-only verb token, blocking write/execution verbs and high-risk core tools/reserved prefixes at both save time and pre-dispatch, and relying on Hermes's `mcp_allowlist` for MCP server revocation.
  Date/Author: 2026-12-19 / Review revision

- Decision: Require at least one `READONLY_ACTION_VERBS` token in addition to blocking write/execution verbs across camelCase and delimiter boundaries, and never treat server-supplied `readOnlyHint` as authorization.
  Rationale: Without a separate static `config.yaml` allowlist, a deny-list alone would permit non-standard write tool names. Requiring a read verb (`LIST`, `GET`, `FETCH`, `SEARCH`, `QUERY`, `READ`, `FIND`, `RETRIEVE`, `SHOW`, `CHECK`, `LOOKUP`) aligns plain MCP and plugin tools with `is_readonly_connector_tool`. Ambiguous nouns (`comment`, `pull`, `issue`) stay out of the deny-list so tools like `list_comments` and `list_pull_requests` remain allowed.
  Date/Author: 2026-12-19 / Review revision


## Outcomes & Retrospective

All five milestones for issue `#75` are complete and merged (`#115`, `#119`, `#120`, `#121`, `#122`, plus this closure PR). Waltz now provides full three-way symmetry across hosted connectors (`connector_port.py`, `generic_connector.py`), plain MCP tools (`mcp_port.py`, `generic_mcp.py`, `HermesMcpToolAdapter`), and plugin tools (`plugin_port.py`, `generic_plugin.py`, `HermesPluginToolAdapter`), using only public `PluginContext` APIs (`ctx.call_mcp`, `ctx.dispatch_tool`) with zero new private core imports. `PhoneRemindersSource` and `PhoneCalendarSource` run directly on `PluginToolPort` via a first-class `builtin_allowlist` (`READONLY_PHONE_TOOLS`), retiring `DevicePort` and `HermesDeviceAdapter` without breaking existing route configurations. Live end-to-end verification against a connected GitHub MCP server confirmed `mcp_allowlist` gating, `TRUNCATED_RESPONSE` fail-closed protection on oversized payloads (`perPage: 100`), field mapping, snapshot tracking, and wake delivery (`perPage: 20`).


## Context and Orientation

Hermes Waltz uses a four-layer Ports and Adapters architecture. The pure-Python kernel lives under `waltz/kernel/` and must never import `hermes_cli` or `gateway`. Inbox source adapters and their pure-Python ports live under `waltz/sources/`. Hermes runtime coupling lives under `waltz/hermes_adapter/`. The FastAPI dashboard service lives in `dashboard/plugin_api.py`.

Today, custom Inbox sources are handled by `waltz/sources/generic_connector.py` (`GenericConnectorSource`), which calls `ConnectorPort.call_readonly(tool_name, arguments, call_id)` implemented by `waltz/hermes_adapter/connector_port.py` (`HermesConnectorAdapter`). That path only accepts hosted connector tools named `connectors__<app>__<ACTION>`. Separately, Apple Reminders and Calendar sources live in `waltz/sources/phone.py` (`PhoneRemindersSource`, `PhoneCalendarSource`) and call `DevicePort.call_readonly(tool_name, arguments, call_id)` implemented by `waltz/hermes_adapter/device_port.py` (`HermesDeviceAdapter`), which wraps `ctx.dispatch_tool` for `mobile_reminders_list` and `mobile_calendar_events`.

Route configuration updates flow through `waltz/sources/validation.py` (`apply_route_update` and `validate_custom_sources`), which is shared by `WaltzPluginRuntime.handle_configure` in `waltz/hermes_adapter/plugin.py` and `WaltzDashboardService.update_route` in `dashboard/plugin_api.py`. Profile isolation (`#100`) lives in `waltz/hermes_adapter/profile_scope.py` (`bind_profile_scope`, `resolve_hermes_home`). Error sanitization and token redaction currently live in `waltz/hermes_adapter/filter_port.py` (`_sanitize_error_detail`, `_SECRET_TOKEN_RE`).

Two Hermes runtime APIs power this feature. `ctx.call_mcp(server, tool, arguments=None, timeout=30)` calls a configured MCP server synchronously through Hermes's native MCP client after checking `plugins.entries.<plugin_id>.mcp_allowlist` from the active profile's `config.yaml` (raising `PermissionError` when denied) and returns a normalized envelope containing `ok`, `result`, optional `structuredContent`, optional `error`, and optional `truncated`. `ctx.dispatch_tool(tool_name, args)` invokes any registered Hermes tool (including tools registered by other plugins) and returns a JSON string or dict.


## Plan of Work

Work proceeds in five reviewable, PR-sized milestones.

### Milestone 1: Design Doc, PRD Update, and ExecPlan (Completed)

Create `docs/design/004-readonly-tool-polling.md`, register it in `docs/design/README.md`, update Section 1 of `docs/prd/003-sources-triage-automation.md` to cover `phone_reminders`, `phone_calendar`, and `custom_sources` kinds (`connector`, `mcp`, `plugin`) with deterministic read-only validation, and author this ExecPlan.

### Milestone 2: Pure-Python Policy, MCP/Plugin Ports, Generic Sources, and Validation

Create three pure-Python policy and port modules with zero Hermes imports: `waltz/sources/tool_policy.py` (`tokenize_tool_name`, shared write/execution verb and high-risk core tool constants, `extract_tool_error`), `waltz/sources/mcp_port.py` (`McpToolPort`, `validate_mcp_tool_policy`), and `waltz/sources/plugin_port.py` (`PluginToolPort`, `validate_plugin_tool_policy`). Enforce identifier checks, reserved prefix blocks (`waltz_*`, `connectors__*`, and `mcp_*` on plugin tools), the high-risk core tool denylist, tokenized write/execution verb blocking across camelCase and delimiter boundaries, and required `READONLY_ACTION_VERBS` token presence (with `builtin_allowlist` bypass available only on first-class source adapter instances).

Extract shared item discovery, dotted-path extraction, participant extraction, bounded untrusted-data caps (`MAX_ITEMS_PER_POLL = 200`, `MAX_ID_LENGTH = 256`, `MAX_TITLE_LENGTH = 300`, `MAX_SNIPPET_LENGTH = 200`, `MAX_PARTICIPANTS = 15`), and `InboxItem` snapshot-hash construction from `waltz/sources/generic_connector.py` into `waltz/sources/item_mapping.py` (`FieldMapping`, `discover_items`, `normalize_mapped_items`). Keep `GenericConnectorSource` behavior unchanged for existing hosted connectors. Create `waltz/sources/generic_mcp.py` (`GenericMcpSource`, emitting `kind="mcp_item"`) and `waltz/sources/generic_plugin.py` (`GenericPluginSource`, emitting `kind="plugin_item"`), both mirroring `GenericConnectorSource`'s constructor signature and calling `validate_mcp_tool_policy` / `validate_plugin_tool_policy` before polling.

Extend `waltz/sources/registry.py` (`SourceRegistry`) to register `"mcp"` (`GenericMcpSource`) and `"plugin"` (`GenericPluginSource`) factories and accept `mcp_port: McpToolPort | None = None` and `plugin_port: PluginToolPort | None = None` in `build` and `build_many`. Extend `waltz/sources/validation.py` so `validate_sources` and `validate_source_configs` exclude `{"connector", "mcp", "plugin"}` from built-in source lists, and extend `validate_custom_sources` to validate `kind` (`"connector"`, `"mcp"`, `"plugin"`), required `server` for `"mcp"`, and deterministic read-only policy checks at save time.

Add comprehensive unit tests covering read-only verb enforcement, camelCase/kebab-case write-verb blocking, reserved prefixes, core tool blocking, `GenericMcpSource` and `GenericPluginSource` polling and change detection, untrusted output caps, `SourceRegistry` factories, and `validation.py` save-time checks.

### Milestone 3: Hermes MCP & Plugin Adapters, Redaction, and Runtime/Dashboard Wiring

Extract `_SECRET_TOKEN_RE` and `_sanitize_error_detail` (or a shared redaction helper) so `filter_port.py`, `mcp_port.py`, and `plugin_port.py` share one redaction path without duplication.

Create `waltz/hermes_adapter/mcp_port.py` implementing `HermesMcpToolAdapter`. Inside `call_readonly(server, tool, arguments, call_id)`, run `validate_mcp_tool_policy(server, tool, builtin_allowlist=self._builtin_allowlist)`, enter `bind_profile_scope(self._owner_home)`, invoke `ctx.call_mcp(server, tool, arguments=arguments, timeout=timeout)`, map `PermissionError` (Hermes `mcp_allowlist` denial or revocation) to `POLICY_DENIED`, fail closed on `truncated: True` (`TRUNCATED_RESPONSE`), prefer `structuredContent` over `result` (parsing JSON strings safely), and redact all error strings.

Create `waltz/hermes_adapter/plugin_port.py` implementing `HermesPluginToolAdapter`. Inside `call_readonly(tool, arguments, call_id)`, run `validate_plugin_tool_policy(tool, builtin_allowlist=self._builtin_allowlist)`, enter `bind_profile_scope(self._owner_home)`, invoke `ctx.dispatch_tool(tool, arguments)`, normalize string JSON or dict payloads, and redact all error strings (leaving source-specific envelope checks such as mobile `pending`/`running`/`expired` inside `waltz/sources/phone.py`).

Wire `HermesMcpToolAdapter` and `HermesPluginToolAdapter` into `WaltzPluginRuntime` in `waltz/hermes_adapter/plugin.py`: pass `connector=self.connector`, `mcp_port=self.mcp_port`, and `plugin_port=self.plugin_port` when building `custom_sources` with `type = entry.get("kind") or "connector"`, and update the `waltz_configure` tool schema description to document optional `kind` and `server` fields. Verify `dashboard/plugin_api.py` shares the exact same `apply_route_update` / `validate_custom_sources` validation path.

Add tests verifying multi-profile isolation (`bind_profile_scope`), save-time rejection in both `waltz_configure` and Dashboard API, pre-dispatch rejection and `mcp_allowlist` / `custom_sources` revocation without restarting the gateway, `PermissionError` / `truncated: True` / invalid JSON handling, error redaction, and sibling source error isolation (failing MCP/plugin source does not block `gmail`/`googlecalendar`). Also add lightweight, offline-safe runtime contract tests to `compat/test_02_connector_dispatch.py` verifying real Hermes `ctx.call_mcp` (`mcp_allowlist` default-deny `PermissionError` mapped to `POLICY_DENIED` plus multi-profile `mcp_allowlist` isolation) and real Hermes `ctx.dispatch_tool` via `HermesPluginToolAdapter`.

### Milestone 4: Refactor Phone Sources onto `PluginToolPort` and Retire `DevicePort` / `HermesDeviceAdapter`

Move phone tool constants (`PHONE_REMINDERS_TOOL`, `PHONE_CALENDAR_TOOL`, `PHONE_LOOKAHEAD_HOURS_MAX`, `READONLY_PHONE_TOOLS`) into `waltz/sources/phone.py` and delete `waltz/sources/device_port.py` and `waltz/hermes_adapter/device_port.py` (removing their re-exports from `waltz/sources/__init__.py` and `waltz/hermes_adapter/__init__.py`). Update `PhoneRemindersSource` and `PhoneCalendarSource` to accept `PluginToolPort` directly, validate with `validate_plugin_tool_policy(..., builtin_allowlist=READONLY_PHONE_TOOLS)`, and invoke `call_readonly(...)`, preserving their existing `_extract_error` / `_extract_list` status handling (`succeeded`, `pending`, `running`, `expired`, `result.data`) and route configuration keys (`phone_reminders`, `phone_calendar`, `include_undated`, `lookahead_hours`, `max_results`, `wait_seconds`, `status`). Remove `device` and `_needs_device` from `SourceRegistry` so built-in phone sources and dynamic `plugin` sources both take `plugin_port: PluginToolPort`; have `WaltzPluginRuntime` pass a first-class `HermesPluginToolAdapter(builtin_allowlist=READONLY_PHONE_TOOLS)` for built-in sources and a strict `HermesPluginToolAdapter()` (empty `builtin_allowlist`) for dynamic `custom_sources`. Migrate existing `HermesDeviceAdapter` and `DevicePort` tests to `HermesPluginToolAdapter` and `PluginToolPort` and verify that `custom_sources` with `kind: "plugin"` still rejects `mobile_calendar_events` while built-in `phone_reminders` and `phone_calendar` keep working identically.

### Milestone 5: Live GitHub MCP Verification, Operator Documentation, and ExecPlan Completion

Configure the official `github/github-mcp-server` in a Hermes test environment with `plugins.entries.<plugin_id>.mcp_allowlist: ["github"]`. Add a `github_notifications` route custom source dynamically via `waltz_configure`, run a silent baseline seed (`waltz_bind` / `seed=True`), verify unchanged notifications produce zero alerts, trigger a new or updated notification and verify it reaches normal triage without a model turn during polling, and verify removing `github` from `mcp_allowlist` produces an isolated `POLICY_DENIED` source error on the next poll without blocking Gmail/Calendar.

Document the operator configuration example (GitHub MCP `list_notifications`) in repository docs (`README.md`) and update the bundled operator skill (`skills/hermes-waltz/SKILL.md`) to document Waltz's `custom_sources` (`kind: "mcp" | "plugin"`) schema and the required `plugins.entries.<plugin_id>.mcp_allowlist` entry in `config.yaml` (leaving `mcp_servers` setup and authentication to Hermes's own docs/skills), without adding any GitHub-specific code or private paths. Update `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective`, then move this plan to `docs/exec-plans/completed/2026-12-readonly-tool-polling.md`.


## Concrete Steps

All commands run from the repository root (`hermes-waltz` worktree).

To run the full test suite with skipped-test visibility:

    pytest -rs

To run lint and format checks matching CI:

    ruff check .
    ruff format --check .

To run targeted tests during Milestones 2 through 4:

    pytest -rs tests/test_mcp_port.py tests/test_plugin_port.py tests/test_generic_mcp.py tests/test_generic_plugin.py tests/test_validation.py tests/test_dashboard_api.py tests/test_phone_sources.py

To validate the plugin manifest and Rule 9 (no private core imports) against an installed Hermes CLI:

    hermes plugins validate .


## Validation and Acceptance

Acceptance is met when all of the following behaviors are observed:

1. Saving a `custom_sources` entry with `kind: "mcp"` or `kind: "plugin"` through `waltz_configure` or `PUT /routes/{route_id}` succeeds for valid read-only tools and rejects write/execution tools, tools lacking a read-only verb token, `waltz_*`, `connectors__*`, `mcp_*` (under `kind: "plugin"`), and high-risk core tools.
2. Polling a configured MCP or plugin source returns `InboxItem` objects without a model turn. Seeding records baseline items silently; subsequent polls with unchanged items emit zero notifications; new or modified items enter normal triage.
3. Removing a server from Hermes's `mcp_allowlist` or removing the entry from `custom_sources` takes effect on the next poll without restarting the gateway, producing an isolated `POLICY_DENIED` entry in `source_errors` (or stopping the poll) without blocking sibling `gmail` or `googlecalendar` polls.
4. A disconnected MCP server, `PermissionError` from Hermes `mcp_allowlist`, `truncated: True` response, or malformed JSON produces a redacted, isolated source error without exposing tokens or secrets.
5. Existing `phone_reminders` and `phone_calendar` routes keep working identically on `PluginToolPort` / `HermesPluginToolAdapter`, and custom `kind: "plugin"` sources do not inherit the first-class `builtin_allowlist`.
6. One real read-only integration with `github/github-mcp-server` (`list_notifications`) is verified and documented.
7. `pytest -rs`, `ruff check .`, and `ruff format --check .` all pass with zero failures.


## Idempotence and Recovery

All code changes are additive and backward-compatible. No SQLite schema migration is needed because `custom_sources` is stored inside the existing JSON `settings` column and existing entries without `kind` default to `"connector"`. If a milestone fails verification, reverting its branch or commit leaves existing routes and `waltz.db` untouched.


## Artifacts and Notes

Reference documents for this plan:

- `docs/design/004-readonly-tool-polling.md` (architecture, trust boundaries, and policy specification)
- `docs/prd/003-sources-triage-automation.md` (product requirements for sources and safety guards)
- `docs/design/003-multi-profile-isolation.md` (multi-profile ownership and `bind_profile_scope` contract)


## Interfaces and Dependencies

In `waltz/sources/tool_policy.py` (pure Python, zero Hermes imports), define:

    def tokenize_tool_name(name: str) -> frozenset[str]: ...
    def extract_tool_error(response: Any) -> str | None: ...

In `waltz/sources/item_mapping.py` (pure Python, zero Hermes imports), define:

    @dataclass(frozen=True)
    class FieldMapping:
        items_path: str = ""
        id_field: str = "id"
        title_field: str = "title"
        timestamp_field: str = ""
        snippet_field: str = ""
        thread_field: str = ""
        participants_field: str = ""
        due_field: str = ""

    def discover_items(payload: Any, items_path: str) -> tuple[list[Any] | None, str | None]: ...
    def normalize_mapped_items(
        raw_items: list[Any],
        *,
        source_name: str,
        item_kind: str,
        mapping: FieldMapping,
    ) -> list[InboxItem]: ...

In `waltz/sources/mcp_port.py` (pure Python, zero Hermes imports), define:

    class McpToolPort(Protocol):
        def call_readonly(
            self,
            server: str,
            tool: str,
            arguments: dict[str, Any],
            call_id: str,
        ) -> dict[str, Any]: ...

    def validate_mcp_tool_policy(
        server: str,
        tool: str,
        *,
        builtin_allowlist: frozenset[str] = frozenset(),
    ) -> dict[str, Any] | None: ...

In `waltz/sources/plugin_port.py` (pure Python, zero Hermes imports), define:

    class PluginToolPort(Protocol):
        def call_readonly(
            self,
            tool: str,
            arguments: dict[str, Any],
            call_id: str,
        ) -> dict[str, Any]: ...

    def validate_plugin_tool_policy(
        tool: str,
        *,
        builtin_allowlist: frozenset[str] = frozenset(),
    ) -> dict[str, Any] | None: ...

In `waltz/sources/generic_mcp.py` (pure Python, zero Hermes imports), define:

    class GenericMcpSource:
        def __init__(
            self,
            mcp_port: McpToolPort,
            server: str,
            tool: str,
            name: str,
            params: dict[str, Any] | None = None,
            items_path: str = "",
            id_field: str = "id",
            title_field: str = "title",
            timestamp_field: str = "",
            snippet_field: str = "",
            thread_field: str = "",
            participants_field: str = "",
            due_field: str = "",
            clock: Clock | None = None,
        ) -> None: ...

        def poll(self) -> tuple[list[InboxItem], str | None]: ...

In `waltz/sources/generic_plugin.py` (pure Python, zero Hermes imports), define:

    class GenericPluginSource:
        def __init__(
            self,
            plugin_port: PluginToolPort,
            tool: str,
            name: str,
            params: dict[str, Any] | None = None,
            items_path: str = "",
            id_field: str = "id",
            title_field: str = "title",
            timestamp_field: str = "",
            snippet_field: str = "",
            thread_field: str = "",
            participants_field: str = "",
            due_field: str = "",
            clock: Clock | None = None,
        ) -> None: ...

        def poll(self) -> tuple[list[InboxItem], str | None]: ...

In `waltz/hermes_adapter/mcp_port.py` (lazy Hermes imports only), define:

    class HermesMcpToolAdapter:
        def __init__(
            self,
            *,
            ctx: Any = None,
            owner_home: Path | str | None = None,
            builtin_allowlist: frozenset[str] = frozenset(),
            timeout_sec: float = 30.0,
            call_mcp_fn: Callable[..., Any] | None = None,
        ) -> None: ...

        def call_readonly(
            self,
            server: str,
            tool: str,
            arguments: dict[str, Any],
            call_id: str,
        ) -> dict[str, Any]: ...

In `waltz/hermes_adapter/plugin_port.py` (lazy Hermes imports only), define:

    class HermesPluginToolAdapter:
        def __init__(
            self,
            *,
            ctx: Any = None,
            owner_home: Path | str | None = None,
            builtin_allowlist: frozenset[str] = frozenset(),
            dispatch_tool_fn: Callable[..., Any] | None = None,
        ) -> None: ...

        def call_readonly(
            self,
            tool: str,
            arguments: dict[str, Any],
            call_id: str,
        ) -> dict[str, Any]: ...


## Revision Notes

- 2026-12-19: Recorded live GitHub MCP verification results (`search_pull_requests` with `TRUNCATED_RESPONSE` fail-closed at `perPage: 100` and `DELIVERED` at `perPage: 20`), added 64 KB response-sizing guidance to `skills/hermes-waltz/SKILL.md`, and archived this plan to `docs/exec-plans/completed/2026-12-readonly-tool-polling.md`.
- 2026-12-19: Split `GenericToolSource` into `GenericMcpSource` (`generic_mcp.py`) and `GenericPluginSource` (`generic_plugin.py`) sharing `item_mapping.py` with `GenericConnectorSource`, completing three-way symmetry across ports, generic sources, signatures, and adapters.
- 2026-12-19: Split MCP and plugin ports/adapters into dedicated `mcp_port.py` and `plugin_port.py` modules (with shared pure policy helpers in `waltz/sources/tool_policy.py`), mirroring `connector_port.py`.
- 2026-12-19: Retired `DevicePort` and `HermesDeviceAdapter` in the Milestone 4 plan so `PhoneRemindersSource` and `PhoneCalendarSource` use `PluginToolPort` / `HermesPluginToolAdapter` directly without duplicate wrapper layers.
- 2026-12-19: Replaced duplicate `config.yaml` tool allowlists (`allowed_readonly_mcp_tools`, `allowed_readonly_plugin_tools`) with dynamic route-level `custom_sources` opt-in + Hermes `mcp_allowlist` + strict `READONLY_ACTION_VERBS` / write-verb / reserved-prefix enforcement, matching `GenericConnectorSource` UX while keeping save-time and pre-dispatch read-only guarantees.
