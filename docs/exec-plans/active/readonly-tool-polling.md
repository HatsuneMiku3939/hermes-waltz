# Support Plain MCP and Plugin Tools as Read-Only Inbox Sources (Issue #75)

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document must be maintained in accordance with `.agents/PLANS.md` from the repository root.


## Purpose / Big Picture

After this change, an operator can attach any explicitly approved Hermes plain MCP server tool (such as `github/list_notifications` from the official GitHub MCP server) or any explicitly approved Hermes plugin tool as a read-only Waltz Inbox source using `custom_sources`, with JSON arguments and field mappings for items, stable IDs, titles, timestamps, and snippets. Waltz polls these sources without a model turn, seeds a silent baseline on bind, detects new or updated items through snapshot hashing, and routes changed items through normal triage while isolating errors from sibling sources such as `gmail` and `googlecalendar`. Existing `phone_reminders` and `phone_calendar` sources move onto the same shared read-only tool polling layer while preserving their current configuration surface and behavior.

Operators control authorization strictly through per-profile `config.yaml` allowlists (`allowed_readonly_mcp_tools` and `allowed_readonly_plugin_tools`, both defaulting to `[]`). Neither `waltz_configure`, Dashboard route edits, nor prompt injection can self-approve a tool. Waltz validates policy at save time and reloads it before every poll so removing a tool from `config.yaml` revokes access immediately without a gateway restart.


## Progress

- [x] (2026-12-18 15:00Z) Milestone 1: Authored `docs/design/004-readonly-tool-polling.md`, updated `docs/design/README.md` and `docs/prd/003-sources-triage-automation.md`, and created this ExecPlan at `docs/exec-plans/active/readonly-tool-polling.md`.
- [ ] Milestone 2: Implement pure-Python `ReadOnlyToolPort`, `ToolPolicy`, shared item mapping helpers, `GenericToolSource`, and `SourceRegistry` / `validation.py` extensions with unit tests.
- [ ] Milestone 3: Implement `HermesReadOnlyToolAdapter`, per-profile `config.yaml` policy loaders, secret redaction, `plugin.yaml` `config_schema` keys, and runtime + Dashboard save-time and pre-dispatch wiring with isolation and revocation tests.
- [ ] Milestone 4: Refactor `PhoneRemindersSource`, `PhoneCalendarSource`, and `HermesDeviceAdapter` onto the shared read-only tool layer and verify full backward compatibility.
- [ ] Milestone 5: Verify one real read-only integration against `github/github-mcp-server` (`list_notifications`), add operator configuration documentation, and move this ExecPlan to `docs/exec-plans/completed/`.


## Surprises & Discoveries

- Observation: `PluginContext.call_mcp` in Hermes truncates raw responses above 65,536 characters by appending `"… [truncated]"` before calling `json.loads`, and returns `{"ok": True, "result": <raw or parsed>, "truncated": True}`.
  Evidence: Inspected Hermes `PluginContext._mcp_envelope` (`_MCP_RESULT_CHAR_CAP = 65536`). Treating `truncated: True` as a fail-closed `TRUNCATED_RESPONSE` source error prevents partially cut JSON or truncated lists from silently looking like empty polls.

- Observation: Hermes registers connected MCP server tools into the general tool registry under `mcp_<server>_<tool>` names, which `ctx.dispatch_tool` can invoke.
  Evidence: Blocking the `mcp_*` prefix on the `kind: "plugin"` path ensures MCP tools cannot bypass `ctx.call_mcp` and Hermes's server-level `mcp_allowlist`.

- Observation: `waltz/sources/validation.py` currently filters only `t != "connector"` out of `validate_sources`.
  Evidence: `waltz/sources/validation.py` line 45. Adding `"mcp"` and `"plugin"` factories to `SourceRegistry` requires excluding `{"connector", "mcp", "plugin"}` from built-in `route.sources` validation so custom-only kinds cannot be saved as built-in sources.

- Observation: `waltz/hermes_adapter/plugin.py` currently hardcodes `{"type": "connector"}` when building `custom_sources` adapters in `_configure_route_sources`.
  Evidence: `waltz/hermes_adapter/plugin.py` line 919. This must switch to `entry.get("kind") or "connector"` and pass `tool_port=self.tool_port`.


## Decision Log

- Decision: Store tool opt-in allowlists (`allowed_readonly_mcp_tools`, `allowed_readonly_plugin_tools`) in `config.yaml` via `plugin.yaml` `config_schema` instead of SQLite route settings.
  Rationale: Prevents self-approval via `waltz_configure`, Dashboard route edits, or prompt injection in untrusted Inbox content, and inherits per-profile isolation from `#100`.
  Date/Author: 2026-12-18 / Engineering

- Decision: Apply a three-layer defense (exact opt-in, safety deny-list with camelCase/delimiter tokenization, and save-time + pre-dispatch dynamic reload) rather than relying on tool names or MCP `readOnlyHint`.
  Rationale: Tool names and server-supplied hints are not authorization. Dynamic reload guarantees immediate revocation in `config.yaml` without restarting the gateway.
  Date/Author: 2026-12-18 / Engineering

- Decision: Keep the built-in device allowlist (`mobile_reminders_list`, `mobile_calendar_events`) isolated to `HermesDeviceAdapter` and never inherit it for general `custom_sources` `kind: "plugin"` entries.
  Rationale: Preserves backward compatibility for existing `phone_reminders` and `phone_calendar` routes without weakening default-deny for custom plugin sources.
  Date/Author: 2026-12-18 / Engineering

- Decision: Allow route restoration (`_init_configured_sources` / `_sync_route_sources_from_store`) to construct `GenericToolSource` instances even after an allowlist entry is revoked, enforcing revocation on every poll in pre-dispatch.
  Rationale: Prevents a revoked custom source from breaking route initialization or blocking sibling `gmail` and `googlecalendar` polling.
  Date/Author: 2026-12-18 / Engineering

- Decision: Exclude ambiguous nouns (`comment`, `pull`, `issue`) from the write/execution verb deny-list while keeping clear mutation verbs (such as `MARK`, `CREATE`, `DELETE`, `EXECUTE`, `RUN`, `CONFIGURE`).
  Rationale: Prevents false positives on legitimate read-only tools like `list_comments` and `list_pull_requests` while still blocking accidental write tools such as `mark_all_notifications_read`.
  Date/Author: 2026-12-18 / Engineering


## Outcomes & Retrospective

Milestone 1 is complete: the design contract (`docs/design/004-readonly-tool-polling.md`), product requirements (`docs/prd/003-sources-triage-automation.md`), and this execution plan are written and ready for review. Implementation outcomes for Milestones 2 through 5 will be recorded as each milestone lands.


## Context and Orientation

Hermes Waltz uses a four-layer Ports and Adapters architecture. The pure-Python kernel lives under `waltz/kernel/` and must never import `hermes_cli` or `gateway`. Inbox source adapters and their pure-Python ports live under `waltz/sources/`. Hermes runtime coupling lives under `waltz/hermes_adapter/`. The FastAPI dashboard service lives in `dashboard/plugin_api.py`.

Today, custom Inbox sources are handled by `waltz/sources/generic_connector.py` (`GenericConnectorSource`), which calls `ConnectorPort.call_readonly(tool_name, arguments, call_id)` implemented by `waltz/hermes_adapter/connector_port.py` (`HermesConnectorAdapter`). That path only accepts hosted connector tools named `connectors__<app>__<ACTION>`. Separately, Apple Reminders and Calendar sources live in `waltz/sources/phone.py` (`PhoneRemindersSource`, `PhoneCalendarSource`) and call `DevicePort.call_readonly(tool_name, arguments, call_id)` implemented by `waltz/hermes_adapter/device_port.py` (`HermesDeviceAdapter`), which wraps `ctx.dispatch_tool` for `mobile_reminders_list` and `mobile_calendar_events`.

Route configuration updates flow through `waltz/sources/validation.py` (`apply_route_update` and `validate_custom_sources`), which is shared by `WaltzPluginRuntime.handle_configure` in `waltz/hermes_adapter/plugin.py` and `WaltzDashboardService.update_route` in `dashboard/plugin_api.py`. Profile isolation (`#100`) lives in `waltz/hermes_adapter/profile_scope.py` (`bind_profile_scope`, `resolve_hermes_home`) and `waltz/hermes_adapter/db_path.py` (`infer_plugin_data_owner_home`). Error sanitization and token redaction currently live in `waltz/hermes_adapter/filter_port.py` (`_sanitize_error_detail`, `_SECRET_TOKEN_RE`).

Two Hermes runtime APIs power this feature. `ctx.call_mcp(server, tool, arguments=None, timeout=30)` calls a configured MCP server synchronously through Hermes's native MCP client after checking `plugins.entries.<plugin_id>.mcp_allowlist` (raising `PermissionError` when denied) and returns a normalized envelope containing `ok`, `result`, optional `structuredContent`, optional `error`, and optional `truncated`. `ctx.dispatch_tool(tool_name, args)` invokes any registered Hermes tool (including tools registered by other plugins) and returns a JSON string or dict. `ctx.get_config(key, default)` reads `plugins.entries.<plugin_id>.settings.<key>` freshly from the active profile's `config.yaml` on each call.


## Plan of Work

Work proceeds in five reviewable, PR-sized milestones.

### Milestone 1: Design Doc, PRD Update, and ExecPlan (Completed)

Create `docs/design/004-readonly-tool-polling.md`, register it in `docs/design/README.md`, update Section 1 of `docs/prd/003-sources-triage-automation.md` to cover `phone_reminders`, `phone_calendar`, and `custom_sources` kinds (`connector`, `mcp`, `plugin`) with operator-managed `config.yaml` opt-in, and author this ExecPlan.

### Milestone 2: Pure-Python Tool Port, Policy Engine, GenericToolSource, and Validation

Create `waltz/sources/tool_port.py` with zero Hermes imports. Define `ToolPolicy`, `EMPTY_TOOL_POLICY`, `ReadOnlyToolPort`, `tokenize_tool_name`, `validate_mcp_tool_policy`, `validate_plugin_tool_policy`, and `extract_tool_error`. Enforce exact opt-in matching, namespace blocks (`waltz_*`, `connectors__*`, and `mcp_*` on plugin tools), the high-risk core tool denylist, and tokenized write/execution verb blocking across camelCase and delimiter boundaries.

Extract shared item discovery, dotted-path extraction, participant extraction, bounded untrusted-data caps (`MAX_ITEMS_PER_POLL = 200`, `MAX_ID_LENGTH = 256`, `MAX_TITLE_LENGTH = 300`, `MAX_SNIPPET_LENGTH = 200`, `MAX_PARTICIPANTS = 15`), and `InboxItem` snapshot-hash construction from `waltz/sources/generic_connector.py` into reusable helpers in `waltz/sources/generic_tool.py` (or a dedicated private helper module imported by both). Keep `GenericConnectorSource` behavior unchanged for existing hosted connectors. Implement `GenericToolSource` in `waltz/sources/generic_tool.py` supporting `kind="mcp"` and `kind="plugin"` against `ReadOnlyToolPort`.

Extend `waltz/sources/registry.py` (`SourceRegistry`) to register `"mcp"` and `"plugin"` factories and accept `tool_port: ReadOnlyToolPort | None = None` in `build` and `build_many`. Extend `waltz/sources/validation.py` so `validate_sources` and `validate_source_configs` exclude `{"connector", "mcp", "plugin"}` from built-in source lists, and extend `validate_custom_sources` and `apply_route_update` to accept `tool_policy: ToolPolicy | None = None` (defaulting to `EMPTY_TOOL_POLICY`), validating `kind` (`"connector"`, `"mcp"`, `"plugin"`), required `server` for `"mcp"`, and policy checks at save time.

Add comprehensive unit tests covering policy approval/denial, camelCase/kebab-case write-verb blocking, reserved prefixes, core tool blocking, `GenericToolSource` polling and change detection, untrusted output caps, `SourceRegistry` factories, and `validation.py` save-time checks.

### Milestone 3: Hermes Adapter, Dynamic Policy Loading, Redaction, and Runtime/Dashboard Wiring

Add `allowed_readonly_mcp_tools` and `allowed_readonly_plugin_tools` (type `list`, default `[]`) to `plugin.yaml` under `config_schema`.

Extract `_SECRET_TOKEN_RE` and `_sanitize_error_detail` (or a shared redaction helper) so `filter_port.py` and the new tool adapter share one redaction path without duplication.

Create `waltz/hermes_adapter/tool_port.py` implementing `HermesReadOnlyToolAdapter`, `load_tool_policy_from_ctx`, and `load_tool_policy_for_home`. Inside `call_readonly_mcp`, reload the latest `ToolPolicy` under `bind_profile_scope(self._owner_home)`, run `validate_mcp_tool_policy`, invoke `ctx.call_mcp(server, tool, arguments=arguments, timeout=timeout)`, map `PermissionError` to `POLICY_DENIED`, fail closed on `truncated: True` (`TRUNCATED_RESPONSE`), prefer `structuredContent` over `result` (parsing JSON strings safely), and redact all error strings. Inside `call_readonly_plugin`, reload the latest `ToolPolicy` under `bind_profile_scope(self._owner_home)`, run `validate_plugin_tool_policy`, invoke `ctx.dispatch_tool(tool, arguments)`, normalize string JSON or dict payloads while preserving device status fields (`pending`, `running`, `expired`, `failed`), and redact all error strings.

Wire `HermesReadOnlyToolAdapter` into `WaltzPluginRuntime` in `waltz/hermes_adapter/plugin.py`: pass `tool_port=self.tool_port` when building `custom_sources` with `type = entry.get("kind") or "connector"`, pass the live `ToolPolicy` into `apply_route_update` in `handle_configure`, and update the `waltz_configure` tool schema description to document optional `kind` and `server` fields. Wire `load_tool_policy_for_home` into `WaltzDashboardService.update_route` in `dashboard/plugin_api.py` using `infer_plugin_data_owner_home(path)` (with an optional `tool_policy_loader` constructor hook for clean unit tests).

Add tests verifying multi-profile isolation (profile A allowlist does not authorize profile B), save-time rejection in both `waltz_configure` and Dashboard API, pre-dispatch revocation after `config.yaml` changes without recreating the adapter, `PermissionError` / `truncated: True` / invalid JSON handling, error redaction, and sibling source error isolation (failing MCP/plugin source does not block `gmail`/`googlecalendar`).

### Milestone 4: Refactor Phone Sources onto the Shared Read-Only Tool Layer

Refactor `waltz/hermes_adapter/device_port.py` (`HermesDeviceAdapter`) to delegate execution, profile binding, response normalization, and error redaction to `HermesReadOnlyToolAdapter` configured with `builtin_plugin_allowlist=READONLY_DEVICE_ALLOWLIST`. Keep `DevicePort`, `PhoneRemindersSource`, and `PhoneCalendarSource` signatures, route settings (`phone_reminders`, `phone_calendar`), and `DEVICE_PENDING` / status handling backward-compatible. Verify that `custom_sources` with `kind: "plugin"` still rejects `mobile_reminders_list` and `mobile_calendar_events` unless explicitly added to `allowed_readonly_plugin_tools`. Run all existing phone and device regression tests plus new boundary tests.

### Milestone 5: Live GitHub MCP Verification, Operator Documentation, and ExecPlan Completion

Configure the official `github/github-mcp-server` in a Hermes test environment with `plugins.entries.<plugin_id>.mcp_allowlist: ["github"]` and `allowed_readonly_mcp_tools: ["github/list_notifications"]`. Configure a `github_notifications` route custom source via `waltz_configure`, run a silent baseline seed (`waltz_bind` / `seed=True`), verify unchanged notifications produce zero alerts, trigger a new or updated notification and verify it reaches normal triage without a model turn during polling, and verify removing `github/list_notifications` from `config.yaml` produces an isolated `POLICY_DENIED` source error on the next poll without blocking Gmail/Calendar.

Document the operator configuration example (GitHub MCP `list_notifications`) in repository docs (`README.md` or `skills/hermes-waltz/SKILL.md` as appropriate) without adding any GitHub-specific code or private paths. Update `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective`, then move this plan to `docs/exec-plans/completed/2026-12-readonly-tool-polling.md`.


## Concrete Steps

All commands run from the repository root (`hermes-waltz` worktree).

To run the full test suite with skipped-test visibility:

    pytest -rs

To run lint and format checks matching CI:

    ruff check .
    ruff format --check .

To run targeted tests during Milestones 2 through 4:

    pytest -rs tests/test_tool_port.py tests/test_generic_tool.py tests/test_validation.py tests/test_dashboard_api.py tests/test_phone_sources.py

To validate the plugin manifest and Rule 9 (no private core imports) against an installed Hermes CLI:

    hermes plugins validate .


## Validation and Acceptance

Acceptance is met when all of the following behaviors are observed:

1. Saving a `custom_sources` entry with `kind: "mcp"` or `kind: "plugin"` through `waltz_configure` or `PUT /routes/{route_id}` succeeds only when the exact `"<server>/<tool>"` or `"<tool_name>"` is present in the owning profile's `config.yaml` allowlist and passes the safety deny-list. Unapproved tools, write/execution tools, `waltz_*`, `connectors__*`, `mcp_*` (under `kind: "plugin"`), and high-risk core tools are rejected with clear errors.
2. Polling an approved MCP or plugin source returns `InboxItem` objects without a model turn. Seeding records baseline items silently; subsequent polls with unchanged items emit zero notifications; new or modified items enter normal triage.
3. Removing an approved tool from `config.yaml` causes the very next poll to return an isolated `POLICY_DENIED` entry in `source_errors` without restarting the gateway and without blocking sibling `gmail` or `googlecalendar` polls.
4. A disconnected MCP server, `PermissionError` from Hermes `mcp_allowlist`, `truncated: True` response, or malformed JSON produces a redacted, isolated source error without exposing tokens or secrets.
5. Existing `phone_reminders` and `phone_calendar` routes work without extra `config.yaml` opt-in while sharing the `HermesReadOnlyToolAdapter` execution layer, and custom `kind: "plugin"` sources cannot invoke `mobile_reminders_list` without explicit opt-in.
6. One real read-only integration with `github/github-mcp-server` (`list_notifications`) is verified and documented.
7. `pytest -rs`, `ruff check .`, and `ruff format --check .` all pass with zero failures.


## Idempotence and Recovery

All code changes are additive and backward-compatible. No SQLite schema migration is needed because `custom_sources` is stored inside the existing JSON `settings` column and existing entries without `kind` default to `"connector"`. If a milestone fails verification, reverting its branch or commit leaves existing routes and `waltz.db` untouched. Operator allowlist changes in `config.yaml` can be reversed at any time by editing `config.yaml`, taking effect on the next poll.


## Artifacts and Notes

Reference documents for this plan:

- `docs/design/004-readonly-tool-polling.md` (architecture, trust boundaries, and policy specification)
- `docs/prd/003-sources-triage-automation.md` (product requirements for sources and safety guards)
- `docs/design/003-multi-profile-isolation.md` (multi-profile ownership and `bind_profile_scope` contract)


## Interfaces and Dependencies

In `waltz/sources/tool_port.py` (pure Python, zero Hermes imports), define:

    @dataclass(frozen=True)
    class ToolPolicy:
        allowed_mcp_tools: frozenset[str] = frozenset()
        allowed_plugin_tools: frozenset[str] = frozenset()

    EMPTY_TOOL_POLICY = ToolPolicy()

    class ReadOnlyToolPort(Protocol):
        def call_readonly_mcp(
            self,
            server: str,
            tool: str,
            arguments: dict[str, Any],
            call_id: str,
        ) -> dict[str, Any]: ...

        def call_readonly_plugin(
            self,
            tool: str,
            arguments: dict[str, Any],
            call_id: str,
        ) -> dict[str, Any]: ...

    def tokenize_tool_name(name: str) -> frozenset[str]: ...
    def validate_mcp_tool_policy(server: str, tool: str, policy: ToolPolicy) -> dict[str, Any] | None: ...
    def validate_plugin_tool_policy(
        tool: str,
        policy: ToolPolicy,
        *,
        builtin_allowlist: frozenset[str] = frozenset(),
    ) -> dict[str, Any] | None: ...
    def extract_tool_error(response: Any) -> str | None: ...

In `waltz/sources/generic_tool.py` (pure Python, zero Hermes imports), define:

    class GenericToolSource:
        def __init__(
            self,
            tool_port: ReadOnlyToolPort,
            *,
            kind: str,
            tool: str,
            name: str,
            server: str = "",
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

In `waltz/hermes_adapter/tool_port.py` (lazy Hermes imports only), define:

    def load_tool_policy_from_ctx(ctx: Any, owner_home: Path | str | None = None) -> ToolPolicy: ...
    def load_tool_policy_for_home(
        owner_home: Path | str | None,
        *,
        plugin_id: str | None = None,
    ) -> ToolPolicy: ...

    class HermesReadOnlyToolAdapter:
        def __init__(
            self,
            *,
            ctx: Any = None,
            owner_home: Path | str | None = None,
            policy_loader: Callable[[], ToolPolicy] | None = None,
            builtin_plugin_allowlist: frozenset[str] = frozenset(),
            timeout_sec: float = 30.0,
            call_mcp_fn: Callable[..., Any] | None = None,
            dispatch_tool_fn: Callable[..., Any] | None = None,
        ) -> None: ...

        def call_readonly_mcp(
            self,
            server: str,
            tool: str,
            arguments: dict[str, Any],
            call_id: str,
        ) -> dict[str, Any]: ...

        def call_readonly_plugin(
            self,
            tool: str,
            arguments: dict[str, Any],
            call_id: str,
        ) -> dict[str, Any]: ...
