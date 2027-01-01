# 004 — Read-Only Tool Polling (Plain MCP & Plugin Tools)

## Purpose & Problem Statement

Waltz currently polls external data through three paths: first-class adapters (`gmail`, `googlecalendar`), hosted connector polling (`GenericConnectorSource` for `connectors__<app>__<ACTION>`), and dedicated device adapters (`phone_reminders`, `phone_calendar` via `DevicePort`).

Two common Hermes tool classes remain outside the generic polling layer:

- **Plain MCP servers**: Tools exposed by configured Hermes MCP servers, such as `github/list_notifications` from the official GitHub MCP server, cannot be configured as Waltz Inbox sources.
- **Other Hermes plugin tools**: External plugins such as `hermes-mobile-app-connector` register regular Hermes tools rather than `connectors__*` tools. Adding a dedicated port and adapter per external plugin does not scale.

This design for [issue #75](https://github.com/HatsuneMiku3939/hermes-waltz/issues/75) defines symmetric read-only MCP and plugin tool ports, generic sources, and Hermes adapters (`mcp_port.py`, `plugin_port.py`, `generic_mcp.py`, `generic_plugin.py`) alongside `connector_port.py` and `generic_connector.py`, reuses one shared item-mapping layer (`item_mapping.py`), and refactors `phone_reminders` and `phone_calendar` onto `PluginToolPort`.

---

## Scope & Non-Goals

### In Scope

- Pure-Python shared policy helpers (`waltz/sources/tool_policy.py`) and separate port protocols (`waltz/sources/mcp_port.py` for `McpToolPort`, `waltz/sources/plugin_port.py` for `PluginToolPort`).
- Shared item mapping and snapshot-hash extraction (`waltz/sources/item_mapping.py`) reused by `GenericConnectorSource`, `GenericMcpSource` (`waltz/sources/generic_mcp.py`), and `GenericPluginSource` (`waltz/sources/generic_plugin.py`).
- Dedicated Hermes runtime adapters in `waltz/hermes_adapter/mcp_port.py` (`HermesMcpToolAdapter` backed by `ctx.call_mcp`) and `waltz/hermes_adapter/plugin_port.py` (`HermesPluginToolAdapter` backed by `ctx.dispatch_tool`), both executing inside `bind_profile_scope(owner_home)`.
- Save-time validation in both `waltz_configure` and `dashboard/plugin_api.py`, plus pre-dispatch policy re-validation on every poll.
- Refactoring `PhoneRemindersSource` and `PhoneCalendarSource` onto `PluginToolPort` and retiring `DevicePort` / `HermesDeviceAdapter` while keeping route configuration backward-compatible.
- Verification and documentation of one real read-only integration using the official `github/github-mcp-server` `list_notifications` tool.

### Out of Scope

- **Kernel changes**: `waltz/kernel/` remains pure Python + SQLite with zero Hermes imports. No SQLite schema migration is required.
- **Hosted connector changes**: `GenericConnectorSource` and `HermesConnectorAdapter` keep their existing `connectors__<app>__<ACTION>` contract unchanged.
- **Write actions or MCP auth management**: Waltz does not add GitHub-specific adapters, mark-as-read/done actions, or MCP server credential management. Authentication, server lifecycle, and `mcp_allowlist` remain in Hermes.
- **Vanished item refetch for generic tools**: `track_vanished` remains restricted to query-scoped first-class sources (`googlecalendar`, `gmail`).

---

## Trust & Policy Model

### Dynamic Explicit Opt-In (`custom_sources` + Hermes `mcp_allowlist`)

Operators add and remove read-only MCP or plugin sources dynamically per route through `custom_sources` (via `waltz_configure` or the Dashboard UI), matching the existing `GenericConnectorSource` workflow without maintaining a duplicate tool list in `plugin.yaml` / `config.yaml`:

- **Explicit route-level opt-in**: Only the exact `server` + `tool` (for `kind: "mcp"`) or `tool` (for `kind: "plugin"`) explicitly configured in a route's `custom_sources` is polled.
- **Hermes server-level gate for MCP**: Plain MCP calls go through `ctx.call_mcp(server, tool, ...)`, which enforces Hermes's own per-profile `plugins.entries.<plugin_id>.mcp_allowlist` in `config.yaml` (default-deny). Removing a server from `mcp_allowlist` revokes access immediately on the next poll without restarting the gateway.
- **First-class source `builtin_allowlist` extension**: First-class built-in source adapters (starting with `phone_reminders` and `phone_calendar`, which call `mobile_reminders_list` and `mobile_calendar_events`) may declare an explicit, code-reviewed `builtin_allowlist` on their dedicated adapter instance (`HermesMcpToolAdapter(builtin_allowlist=...)` for `"<server>/<tool>"` or `HermesPluginToolAdapter(builtin_allowlist=...)` for `"<tool>"`). Tools listed in a first-class adapter's `builtin_allowlist` bypass the read-verb naming requirement so first-class adapters can call vetted read-only tools whose names do not contain a standard read verb (such as `mobile_calendar_events`). Dynamic `custom_sources` entries never inherit any first-class `builtin_allowlist`.

### Deterministic Read-Only Policy (Save-Time + Pre-Dispatch)

Every plain MCP or plugin tool configured in `custom_sources` must pass deterministic policy checks at save time (`waltz_configure` and `dashboard/plugin_api.py`), inside the source (`GenericMcpSource.poll` / `GenericPluginSource.poll`), and immediately before every dispatch (`HermesMcpToolAdapter` / `HermesPluginToolAdapter`). Server-supplied `readOnlyHint` metadata is never treated as authorization.

1. **Identifier & Namespace Checks**:
   - `tool` (and `server` when `kind == "mcp"`) must be non-empty strings without leading/trailing or internal whitespace.
   - **Reserved prefix blocks**:
     - `waltz_*`: prevents self-recursion into Waltz tools.
     - `connectors__*`: prevents bypassing the hosted connector path.
     - `mcp_*` (on `kind: "plugin"`): prevents invoking Hermes-registered MCP tools via `ctx.dispatch_tool` and bypassing `ctx.call_mcp` and Hermes's `mcp_allowlist`.
   - **High-risk core tool denylist**: blocks core execution, file, memory, and control tools (`terminal`, `write_file`, `patch`, `execute_code`, `delegate_task`, `memory`, `cronjob`, `cronjob_manage`, `manage_connections`, `browser_exec`, `computer_use`, `skill_manage`, `send_message`, `clarify`, `read_file`, `search_files`).

2. **Tokenized Read-Only Verb Requirement & Write/Execution Deny-List**:
   - Tokenize `tool` across camelCase boundaries and delimiters (`_`, `-`, `.`, `/`, `:`) into uppercase tokens.
   - **Write/execution deny-list (checked first)**: reject if any token matches `WRITE_ACTION_VERBS` or execution/mutation verbs (`EXECUTE`, `EXEC`, `RUN`, `EVAL`, `SHELL`, `BASH`, `INSTALL`, `UNINSTALL`, `AUTHORIZE`, `CONNECT`, `DISCONNECT`, `BIND`, `UNBIND`, `CONFIGURE`, `MARK`, `MUTE`, `UNMUTE`, `SUBSCRIBE`, `UNSUBSCRIBE`, `TRIGGER`, `INVOKE`, `SPAWN`, `KILL`, `STOP`, `START`, `RESTART`, `ENABLE`, `DISABLE`, `REVOKE`, `GRANT`, `SUBMIT`, `ASSIGN`, `UNASSIGN`, `EDIT`, `RENAME`, `COPY`, `UPLOAD`, `IMPORT`, `MUTATE`, `PUSH`, `COMMIT`, `FORK`, `LOCK`, `UNLOCK`, `REOPEN`). Ambiguous nouns (`comment`, `pull`, `issue`) stay out of the deny-list so read tools like `list_comments` and `list_pull_requests` remain allowed.
   - **Read-only verb allowlist (required for dynamic `custom_sources`)**: at least one token must match `READONLY_ACTION_VERBS` (`LIST`, `GET`, `FETCH`, `SEARCH`, `QUERY`, `READ`, `FIND`, `RETRIEVE`, `SHOW`, `CHECK`, `LOOKUP`), matching `is_readonly_connector_tool`. Non-standard noun-only tool names without a read verb are rejected fail-closed for dynamic `custom_sources`, while first-class source adapters may permit specific vetted tools via their `builtin_allowlist` option (for example, `mobile_calendar_events` on the first-class `HermesPluginToolAdapter` instance used by `phone_calendar`).

3. **Save-Time + Pre-Dispatch Enforcement & Revocation**:
   - **Save-time (`waltz_configure` and `dashboard/plugin_api.py`)**: Reject unknown kinds, missing `server` on `kind: "mcp"`, and any tool failing policy validation before writing to SQLite.
   - **Pre-dispatch (before every poll)**: Re-run the policy check in `GenericMcpSource` / `GenericPluginSource` and in `HermesMcpToolAdapter` / `HermesPluginToolAdapter` before calling `ctx.call_mcp` or `ctx.dispatch_tool` (defending against direct DB edits or stale source instances). For MCP tools, `ctx.call_mcp` also re-reads `plugins.entries.<plugin_id>.mcp_allowlist` from the owning profile's `config.yaml` on every call; removing a server from `mcp_allowlist` or removing the entry from `custom_sources` takes effect immediately on the next poll without a gateway restart.

### Profile Isolation, Redaction & Untrusted Data

- **Profile binding**: Every tool dispatch executes inside `bind_profile_scope(self._owner_home)` without mutating `os.environ`, ensuring `ctx.call_mcp` and `ctx.dispatch_tool` resolve credentials and `mcp_allowlist` against the owning profile only.
- **Error redaction**: All adapter errors, exceptions, and invalid-response diagnostics pass through a shared secret-redaction and single-line truncation helper before entering `source_errors`, logs, or briefings.
- **Untrusted output bounds**: Tool outputs are untrusted external data. Shared item normalization caps item count per poll (`MAX_ITEMS_PER_POLL = 200`), `item_id` length (`MAX_ID_LENGTH = 256`), `title` length (`MAX_TITLE_LENGTH = 300`), `snippet` length (default `MAX_SNIPPET_LENGTH = 400`, configurable per route via `triage_context_detail` preset `low`=200 / `medium`=400 / `high`=800), and `participants` count (`MAX_PARTICIPANTS = 15`). Triage continues wrapping every `InboxItem` inside `<untrusted_external_excerpt>`.

---

## Architecture & Module Layout

Every layer keeps full three-way symmetry across Hosted Connectors, Plain MCP tools, and Plugin tools:

| Layer | Hosted Connector (existing) | Plain MCP | Plugin Tool |
| --- | --- | --- | --- |
| Port (`waltz/sources/`) | `connector_port.py` (`ConnectorPort`) | `mcp_port.py` (`McpToolPort`) | `plugin_port.py` (`PluginToolPort`) |
| Generic Source (`waltz/sources/`) | `generic_connector.py` (`GenericConnectorSource`) | `generic_mcp.py` (`GenericMcpSource`) | `generic_plugin.py` (`GenericPluginSource`) |
| `InboxItem.kind` | `"connector_item"` | `"mcp_item"` | `"plugin_item"` |
| Adapter (`waltz/hermes_adapter/`) | `connector_port.py` (`HermesConnectorAdapter`) | `mcp_port.py` (`HermesMcpToolAdapter`) | `plugin_port.py` (`HermesPluginToolAdapter`) |

Shared pure-Python helpers live in `waltz/sources/tool_policy.py` (tokenization, denylist constants, error extraction) and `waltz/sources/item_mapping.py` (item discovery, field extraction, untrusted caps, snapshot hashing).

### 1. Pure-Python Policy & Ports (`waltz/sources/tool_policy.py`, `mcp_port.py`, `plugin_port.py`)

Zero Hermes imports.

- `waltz/sources/tool_policy.py`: shared `tokenize_tool_name(name: str) -> frozenset[str]`, write/execution verb and high-risk core tool constants, and `extract_tool_error(response: Any) -> str | None`.
- `waltz/sources/mcp_port.py`:
  - `McpToolPort(Protocol)` with `call_readonly(self, server: str, tool: str, arguments: dict[str, Any], call_id: str) -> dict[str, Any]`
  - `validate_mcp_tool_policy(server: str, tool: str, *, builtin_allowlist: frozenset[str] = frozenset()) -> dict[str, Any] | None`
- `waltz/sources/plugin_port.py`:
  - `PluginToolPort(Protocol)` with `call_readonly(self, tool: str, arguments: dict[str, Any], call_id: str) -> dict[str, Any]`
  - `validate_plugin_tool_policy(tool: str, *, builtin_allowlist: frozenset[str] = frozenset()) -> dict[str, Any] | None`

### 2. Shared Mapping & Generic Sources (`item_mapping.py`, `generic_mcp.py`, `generic_plugin.py`)

Extract item discovery, dotted-path extraction, participant normalization, bounded untrusted-data caps, and `InboxItem` snapshot-hash construction from `waltz/sources/generic_connector.py` into `waltz/sources/item_mapping.py` (`FieldMapping`, `discover_items`, `normalize_mapped_items`).

- `GenericConnectorSource` (`waltz/sources/generic_connector.py`): delegates mapping to `item_mapping.py` with zero behavior change for `connectors__*`.
- `GenericMcpSource` (`waltz/sources/generic_mcp.py`): mirrors `GenericConnectorSource` with `(mcp_port: McpToolPort, server: str, tool: str, name: str, params=None, ...)` and emits `InboxItem` records with `kind="mcp_item"`.
- `GenericPluginSource` (`waltz/sources/generic_plugin.py`): mirrors `GenericConnectorSource` with `(plugin_port: PluginToolPort, tool: str, name: str, params=None, ...)` and emits `InboxItem` records with `kind="plugin_item"`.

All three automatically support silent baseline seeding, `snapshot_hash` change detection, historical absorption, and `light`/`full` triage.

### 3. Hermes Runtime Adapters (`waltz/hermes_adapter/mcp_port.py`, `waltz/hermes_adapter/plugin_port.py`)

- **`HermesMcpToolAdapter` (`waltz/hermes_adapter/mcp_port.py`)**:
  - Constructor accepts `ctx`, `owner_home`, optional `builtin_allowlist: frozenset[str] = frozenset()`, optional `timeout_sec: float = 30.0`, and optional `call_mcp_fn` test hook.
  - `call_readonly(server, tool, arguments, call_id)`:
    1. Run `validate_mcp_tool_policy(server, tool, builtin_allowlist=self._builtin_allowlist)`.
    2. Inside `bind_profile_scope(self._owner_home)`, call `ctx.call_mcp(server, tool, arguments=arguments, timeout=timeout)`.
    3. Catch `PermissionError` (Hermes `mcp_allowlist` denial or revocation) and return `{"ok": False, "error": {"code": "POLICY_DENIED", "message": ...}}`.
    4. Catch other exceptions and return a redacted `PROVIDER_ERROR`.
    5. Normalize Hermes's `_mcp_envelope`:
       - If `envelope.get("truncated") is True`: fail closed with `TRUNCATED_RESPONSE` so partial JSON or truncated lists never silently produce empty polls.
       - If `envelope.get("ok") is False`: return a redacted `PROVIDER_ERROR`.
       - Prefer `structuredContent` when present and structured (`dict` or `list`); otherwise use `result` (parsing JSON strings when valid, returning `INVALID_RESPONSE` on non-JSON or unsupported scalar results).
- **`HermesPluginToolAdapter` (`waltz/hermes_adapter/plugin_port.py`)**:
  - Constructor accepts `ctx`, `owner_home`, optional `builtin_allowlist: frozenset[str] = frozenset()`, and optional `dispatch_tool_fn` test hook.
  - `call_readonly(tool, arguments, call_id)`:
    1. Run `validate_plugin_tool_policy(tool, builtin_allowlist=self._builtin_allowlist)`.
    2. Inside `bind_profile_scope(self._owner_home)`, call `ctx.dispatch_tool(tool, arguments)`.
    3. Normalize string JSON or dict results into a dict payload and redact error details. Source-specific envelope semantics (such as mobile `pending`/`running`/`expired` statuses) stay inside the source adapter (`waltz/sources/phone.py`) rather than leaking into the generic plugin adapter.

### 4. Phone Sources Refactoring & Retiring `DevicePort` (`waltz/sources/phone.py`)

- Retire `waltz/sources/device_port.py` (`DevicePort`) and `waltz/hermes_adapter/device_port.py` (`HermesDeviceAdapter`), moving phone tool constants (`PHONE_REMINDERS_TOOL`, `PHONE_CALENDAR_TOOL`, `PHONE_LOOKAHEAD_HOURS_MAX`, `READONLY_PHONE_TOOLS`) into `waltz/sources/phone.py`.
- `PhoneRemindersSource` and `PhoneCalendarSource` accept `PluginToolPort` directly, validate with `validate_plugin_tool_policy(..., builtin_allowlist=READONLY_PHONE_TOOLS)`, call `call_readonly(...)`, and keep their existing `_extract_error` / `_extract_list` handling (`succeeded`, `pending`, `running`, `expired`, `result.data`) and route configuration keys (`phone_reminders`, `phone_calendar`, `include_undated`, `lookahead_hours`, `max_results`, `wait_seconds`, `status`) unchanged.
- `SourceRegistry` removes the dedicated `device` parameter and `_needs_device` branch, accepting `mcp_port: McpToolPort | None = None` and `plugin_port: PluginToolPort | None = None` alongside `connector: ConnectorPort | None = None`. `WaltzPluginRuntime` passes first-class adapters (`builtin_plugin_port = HermesPluginToolAdapter(builtin_allowlist=READONLY_PHONE_TOOLS)`) for built-in sources and strict adapters (`mcp_port = HermesMcpToolAdapter()`, `plugin_port = HermesPluginToolAdapter()`, both with empty `builtin_allowlist`) for dynamic `custom_sources`.

---

## Route Configuration Schema (`custom_sources`)

`custom_sources` entries gain an optional `kind` field defaulting to `"connector"` for 100% backward compatibility:

| `kind` | Required Fields | Optional Mapping Fields |
| --- | --- | --- |
| `"connector"` (default when omitted) | `name`, `tool` (`connectors__<app>__<ACTION>`) | `params`, `items_path`, `id_field`, `title_field`, `timestamp_field`, `snippet_field`, `thread_field`, `participants_field`, `due_field` |
| `"mcp"` | `name`, `kind: "mcp"`, `server`, `tool` | Same as above |
| `"plugin"` | `name`, `kind: "plugin"`, `tool` | Same as above |

### Registry & Validation Integration

- `SourceRegistry` registers `"mcp"` (`GenericMcpSource`, requiring `McpToolPort`) and `"plugin"` (`GenericPluginSource`, requiring `PluginToolPort`) factories alongside `"connector"` (`GenericConnectorSource`, requiring `ConnectorPort`).
- `validate_sources` and `validate_source_configs` exclude `{"connector", "mcp", "plugin"}` from built-in `sources` so custom-only types cannot be added to `route.sources`.
- `validate_custom_sources(raw_custom)` validates all three kinds through one shared function called by `apply_route_update`.
- `WaltzPluginRuntime._configure_route_sources` maps each `custom_sources` entry to `type = entry.get("kind") or "connector"` and passes `connector=self.connector`, `mcp_port=self.mcp_port`, and `plugin_port=self.plugin_port` to `SourceRegistry.build_many`.

### Example: Official GitHub MCP (`list_notifications`)

Operator `config.yaml` (Hermes MCP server and server-level `mcp_allowlist` under `$HERMES_HOME/config.yaml`):

```yaml
mcp_servers:
  github:
    command: "github-mcp-server"
    args: ["stdio"]
    # Authentication stays in Hermes MCP server config / secret scope.

plugins:
  entries:
    hermes-waltz:
      mcp_allowlist:
        - github
```

Route `custom_sources` entry (added dynamically via `waltz_configure` or Dashboard):

```json
{
  "name": "github_notifications",
  "kind": "mcp",
  "server": "github",
  "tool": "list_notifications",
  "params": {"perPage": 20},
  "id_field": "id",
  "title_field": "subject.title",
  "timestamp_field": "updated_at",
  "snippet_field": "repository.full_name"
}
```
