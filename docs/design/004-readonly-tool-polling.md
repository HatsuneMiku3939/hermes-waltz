# 004 — Read-Only Tool Polling (Plain MCP & Plugin Tools)

## Purpose & Problem Statement

Waltz currently polls external data through three paths: first-class adapters (`gmail`, `googlecalendar`, `weather`), hosted connector polling (`GenericConnectorSource` for `connectors__<app>__<ACTION>`), and dedicated device adapters (`phone_reminders`, `phone_calendar` via `DevicePort`).

Two common Hermes tool classes remain outside the generic polling layer:

- **Plain MCP servers**: Tools exposed by configured Hermes MCP servers, such as `github/list_notifications` from the official GitHub MCP server, cannot be configured as Waltz Inbox sources.
- **Other Hermes plugin tools**: External plugins such as `hermes-mobile-app-connector` register regular Hermes tools rather than `connectors__*` tools. Adding a dedicated port and adapter per external plugin does not scale.

This design for [issue #75](https://github.com/HatsuneMiku3939/hermes-waltz/issues/75) defines a shared read-only tool polling layer in `waltz/sources/` and `waltz/hermes_adapter/` that supports Hermes-configured plain MCP tools and plugin-registered tools, preserves existing hosted connector behavior, and refactors `phone_reminders` and `phone_calendar` onto the shared layer.

---

## Scope & Non-Goals

### In Scope

- Operator-managed per-profile allowlists in `config.yaml` (`allowed_readonly_mcp_tools`, `allowed_readonly_plugin_tools`) declared in `plugin.yaml` `config_schema`.
- Pure-Python `ReadOnlyToolPort` protocol and policy evaluator in `waltz/sources/tool_port.py`.
- Shared item mapping and snapshot-hash extraction reused by `GenericConnectorSource` and `GenericToolSource`.
- `HermesReadOnlyToolAdapter` in `waltz/hermes_adapter/tool_port.py` backed by `ctx.call_mcp` and `ctx.dispatch_tool` inside `bind_profile_scope(owner_home)`.
- Save-time validation in both `waltz_configure` and `dashboard/plugin_api.py`, plus pre-dispatch dynamic policy re-evaluation on every poll.
- Refactoring `PhoneRemindersSource`, `PhoneCalendarSource`, and `HermesDeviceAdapter` onto the shared read-only tool layer with backward-compatible configuration.
- Verification and documentation of one real read-only integration using the official `github/github-mcp-server` `list_notifications` tool.

### Out of Scope

- **Kernel changes**: `waltz/kernel/` remains pure Python + SQLite with zero Hermes imports. No SQLite schema migration is required.
- **Hosted connector changes**: `GenericConnectorSource` and `HermesConnectorAdapter` keep their existing `connectors__<app>__<ACTION>` contract unchanged.
- **Write actions or MCP auth management**: Waltz does not add GitHub-specific adapters, mark-as-read/done actions, or MCP server credential management. Authentication, server lifecycle, and `mcp_allowlist` remain in Hermes.
- **Vanished item refetch for generic tools**: `track_vanished` remains restricted to query-scoped first-class sources (`googlecalendar`, `gmail`).

---

## Trust & Policy Model

### Operator-Managed Trust Root (`config.yaml`)

`plugin.yaml` declares two per-profile `config_schema` keys under `plugins.entries.<plugin_id>.settings`, both defaulting to `[]` (default-deny):

- `allowed_readonly_mcp_tools`: `list` of exact `"<server>/<tool>"` strings (for example, `["github/list_notifications"]`).
- `allowed_readonly_plugin_tools`: `list` of exact `"<tool_name>"` strings (for example, `["my_plugin_list_items"]`).

Storing approval in `config.yaml` instead of `waltz.db` closes the self-approval path: `waltz_configure`, Dashboard route edits, or prompt injection in untrusted Inbox content can edit route records in SQLite, but they cannot add tools to `config.yaml`. Because `#100` binds each operation to a single profile `owner_home`, profile A's allowlist never leaks into profile B.

Built-in `phone_reminders` and `phone_calendar` sources retain their built-in device allowlist (`mobile_reminders_list`, `mobile_calendar_events`) so existing routes keep working without extra opt-in. General `custom_sources` entries with `kind: "plugin"` never inherit the built-in device allowlist and require explicit opt-in in `allowed_readonly_plugin_tools`.

### Three-Layer Defense & Dynamic Revocation

Every plain MCP or plugin tool call passes three checks:

1. **Layer 1: Explicit Exact Opt-In**
   - MCP tools must match an exact `"<server>/<tool>"` entry in `allowed_readonly_mcp_tools`.
   - Plugin tools must match an exact `"<tool_name>"` entry in `allowed_readonly_plugin_tools` (except built-in `phone_reminders`/`phone_calendar` via the dedicated device path).
   - Tool naming patterns or server-supplied `readOnlyHint` metadata never grant authorization on their own.
   - Plain MCP calls also pass Hermes's own server-level `plugins.entries.<plugin_id>.mcp_allowlist` gate inside `ctx.call_mcp` (default-deny).

2. **Layer 2: Safety Deny-List (Mistake Guardrail)**
   Even if an operator accidentally adds an unsafe tool to `config.yaml`, Waltz blocks it:
   - **Namespace blocks**:
     - `waltz_*`: prevents self-recursion into Waltz tools.
     - `connectors__*`: prevents bypassing the hosted connector path.
     - `mcp_*` (on `kind: "plugin"`): prevents invoking Hermes-registered MCP tools via `ctx.dispatch_tool` and bypassing `ctx.call_mcp` and `mcp_allowlist`.
   - **High-risk core tool denylist**: blocks core execution, mutation, and control tools (`terminal`, `write_file`, `patch`, `execute_code`, `delegate_task`, `memory`, `cronjob`, `cronjob_manage`, `manage_connections`, `browser_exec`, `computer_use`, `skill_manage`, `send_message`, `clarify`, `read_file`, `search_files`).
   - **Write/execution verb tokens**: tokenize the tool name across camelCase boundaries and delimiters (`_`, `-`, `.`, `/`, `:`). Reject if any token matches `WRITE_ACTION_VERBS` or additional execution/mutation verbs (`EXECUTE`, `EXEC`, `RUN`, `EVAL`, `SHELL`, `BASH`, `INSTALL`, `UNINSTALL`, `AUTHORIZE`, `CONNECT`, `DISCONNECT`, `BIND`, `UNBIND`, `CONFIGURE`, `MARK`, `MUTE`, `UNMUTE`, `SUBSCRIBE`, `UNSUBSCRIBE`, `TRIGGER`, `INVOKE`, `SPAWN`, `KILL`, `STOP`, `START`, `RESTART`, `ENABLE`, `DISABLE`, `REVOKE`, `GRANT`, `SUBMIT`, `ASSIGN`, `UNASSIGN`, `EDIT`, `RENAME`, `COPY`, `UPLOAD`, `IMPORT`, `MUTATE`, `PUSH`, `COMMIT`, `FORK`, `LOCK`, `UNLOCK`, `REOPEN`). Avoid ambiguous nouns (`comment`, `pull`, `issue`) so legitimate read tools like `list_comments` and `list_pull_requests` are not blocked.

3. **Layer 3: Save-Time + Pre-Dispatch Dynamic Re-Validation**
   - **Save-time (`waltz_configure` and `dashboard/plugin_api.py`)**: Load the current `ToolPolicy` for the owning profile's `config.yaml` and reject unapproved or unsafe `custom_sources` entries before writing to SQLite.
   - **Route restoration (`_init_configured_sources` / `_sync_route_sources_from_store`)**: Instantiating a previously saved `GenericToolSource` succeeds even if its allowlist entry was later revoked, so sibling sources (`gmail`, `googlecalendar`) continue restoring and polling normally.
   - **Pre-dispatch (before every poll)**: `HermesReadOnlyToolAdapter` reloads the latest policy from the owning profile's `config.yaml` before calling `ctx.call_mcp` or `ctx.dispatch_tool`. Removing a tool from `config.yaml` takes effect on the next poll as an isolated `POLICY_DENIED` source error without requiring a gateway restart.

### Profile Isolation, Redaction & Untrusted Data

- **Profile binding**: Every policy read and tool dispatch executes inside `bind_profile_scope(self._owner_home)` without mutating `os.environ`.
- **Dashboard policy lookup**: Because `dashboard/plugin_api.py` runs outside `PluginContext`, it resolves `owner_home` via `infer_plugin_data_owner_home(db_path)` (or explicit `owner_home` / `resolve_hermes_home`) and reads `<owner_home>/config.yaml` directly. If `config.yaml` is absent, unreadable, or lacks a matching Waltz entry, the loader fails closed to an empty `ToolPolicy` (existing `kind: "connector"` sources do not require `ToolPolicy` entries).
- **Error redaction**: All adapter errors, exceptions, and invalid-response diagnostics pass through a shared secret-redaction and single-line truncation helper before entering `source_errors`, logs, or briefings.
- **Untrusted output bounds**: Tool outputs are untrusted external data. Shared item normalization caps item count per poll (`MAX_ITEMS_PER_POLL = 200`), `item_id` length (`MAX_ID_LENGTH = 256`), `title` length (`MAX_TITLE_LENGTH = 300`), `snippet` length (`MAX_SNIPPET_LENGTH = 200`), and `participants` count (`MAX_PARTICIPANTS = 15`). Triage continues wrapping every `InboxItem` inside `<untrusted_external_excerpt>`.

---

## Architecture & Module Layout

### 1. Pure-Python Port & Policy (`waltz/sources/tool_port.py`)

Zero Hermes imports. Defines:

- `ToolPolicy`: immutable dataclass holding `allowed_mcp_tools: frozenset[str]` and `allowed_plugin_tools: frozenset[str]`, plus `EMPTY_TOOL_POLICY`.
- `ReadOnlyToolPort(Protocol)`:
  ```python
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
  ```
- Pure policy validators:
  - `validate_mcp_tool_policy(server: str, tool: str, policy: ToolPolicy) -> dict[str, Any] | None`
  - `validate_plugin_tool_policy(tool: str, policy: ToolPolicy, *, builtin_allowlist: frozenset[str] = frozenset()) -> dict[str, Any] | None`
- Shared error extraction helper `extract_tool_error(response: Any) -> str | None`.

### 2. Shared Mapping & Generic Tool Source (`waltz/sources/generic_tool.py`)

Extract the item discovery, dotted-path extraction, participant normalization, bounded field caps, and `InboxItem` snapshot-hash construction shared with `waltz/sources/generic_connector.py` into reusable helpers (`discover_items`, `normalize_mapped_items`, `FieldMapping`).

- `GenericConnectorSource` delegates mapping to these shared helpers with zero behavior change for `connectors__*`.
- `GenericToolSource` accepts `kind` (`"mcp"` or `"plugin"`), `tool_port: ReadOnlyToolPort`, `tool`, optional `server` (required when `kind == "mcp"`), `name`, `params`, and the same field-mapping options (`items_path`, `id_field`, `title_field`, `timestamp_field`, `snippet_field`, `thread_field`, `participants_field`, `due_field`).
- `GenericToolSource.poll()` emits `InboxItem` records with `kind="mcp_item"` or `kind="plugin_item"`, integrating automatically with silent baseline seeding, `snapshot_hash` change detection, historical absorption, and `light`/`full` triage.

### 3. Hermes Runtime Adapter (`waltz/hermes_adapter/tool_port.py`)

Implements `HermesReadOnlyToolAdapter`:

- Constructor accepts `ctx`, `owner_home`, optional `policy_loader: Callable[[], ToolPolicy]`, optional `timeout_sec: float = 30.0`, and optional test injection hooks (`call_mcp_fn`, `dispatch_tool_fn`).
- **Dynamic policy loader**:
  - `load_tool_policy_from_ctx(ctx, owner_home)` reads `allowed_readonly_mcp_tools` and `allowed_readonly_plugin_tools` inside `bind_profile_scope(owner_home)` via `ctx.get_config(...)` (which reads `config.yaml` fresh on every call in Hermes).
  - `load_tool_policy_for_home(owner_home, plugin_id=None)` reads `<owner_home>/config.yaml` directly for Dashboard save-time validation (matching `plugin_id` when given, otherwise `hermes-waltz` or a unique Waltz entry under `plugins.entries`, failing closed to `EMPTY_TOOL_POLICY`).
- **Plain MCP dispatch (`call_readonly_mcp`)**:
  1. Reload policy and run `validate_mcp_tool_policy(server, tool, policy)`.
  2. Inside `bind_profile_scope(self._owner_home)`, call `ctx.call_mcp(server, tool, arguments=arguments, timeout=timeout)`.
  3. Catch `PermissionError` (Hermes `mcp_allowlist` denial) and return `{"ok": False, "error": {"code": "POLICY_DENIED", "message": ...}}`.
  4. Catch other exceptions and return a redacted `PROVIDER_ERROR`.
  5. Normalize Hermes's `_mcp_envelope`:
     - If `envelope.get("truncated") is True`: fail closed with `TRUNCATED_RESPONSE` so partial JSON or truncated lists never silently produce empty polls.
     - If `envelope.get("ok") is False`: return a redacted `PROVIDER_ERROR`.
     - Prefer `structuredContent` when present and structured (`dict` or `list`); otherwise use `result` (parsing JSON strings when valid, returning `INVALID_RESPONSE` on non-JSON or unsupported scalar results).
- **Plugin tool dispatch (`call_readonly_plugin`)**:
  1. Reload policy and run `validate_plugin_tool_policy(tool, policy)` (using `builtin_allowlist` only on the dedicated device path).
  2. Inside `bind_profile_scope(self._owner_home)`, call `ctx.dispatch_tool(tool, arguments)`.
  3. Normalize string JSON or dict results, preserving device status semantics (`succeeded`, `pending`, `running`, `expired`, `failed`) and redacting error details.

### 4. Phone Sources Refactoring (`waltz/sources/phone.py`, `waltz/hermes_adapter/device_port.py`)

- `HermesDeviceAdapter` delegates execution, profile binding, JSON normalization, and error redaction to `HermesReadOnlyToolAdapter` configured with `builtin_plugin_allowlist=READONLY_DEVICE_ALLOWLIST`.
- `PhoneRemindersSource` and `PhoneCalendarSource` continue accepting `DevicePort` and keep identical route configuration keys (`phone_reminders`, `phone_calendar`, `include_undated`, `lookahead_hours`, `max_results`, `wait_seconds`, `status`).

---

## Route Configuration Schema (`custom_sources`)

`custom_sources` entries gain an optional `kind` field defaulting to `"connector"` for 100% backward compatibility:

| `kind` | Required Fields | Optional Mapping Fields |
| --- | --- | --- |
| `"connector"` (default when omitted) | `name`, `tool` (`connectors__<app>__<ACTION>`) | `params`, `items_path`, `id_field`, `title_field`, `timestamp_field`, `snippet_field`, `thread_field`, `participants_field`, `due_field` |
| `"mcp"` | `name`, `kind: "mcp"`, `server`, `tool` | Same as above |
| `"plugin"` | `name`, `kind: "plugin"`, `tool` | Same as above |

### Registry & Validation Integration

- `SourceRegistry` registers `"mcp"` and `"plugin"` factories (requiring a `ReadOnlyToolPort` instance) alongside `"connector"`.
- `validate_sources` and `validate_source_configs` exclude `{"connector", "mcp", "plugin"}` from built-in `sources` so custom-only types cannot be added to `route.sources`.
- `validate_custom_sources(raw_custom, *, tool_policy: ToolPolicy | None = None)` validates all three kinds through one shared function called by `apply_route_update`.
- `WaltzPluginRuntime._configure_route_sources` maps each `custom_sources` entry to `type = entry.get("kind") or "connector"` and passes `tool_port=self.tool_port` to `SourceRegistry.build_many`.

### Example: Official GitHub MCP (`list_notifications`)

Operator `config.yaml` (under the owning profile's `$HERMES_HOME/config.yaml`):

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
      settings:
        allowed_readonly_mcp_tools:
          - github/list_notifications
```

Route `custom_sources` entry (via `waltz_configure` or Dashboard):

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
