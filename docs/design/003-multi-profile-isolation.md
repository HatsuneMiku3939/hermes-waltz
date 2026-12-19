# 003 — Multi-Profile Isolation

## Purpose & Problem Statement

With `gateway.multiplex_profiles: true`, a single Hermes gateway launched under profile **A** can serve a request for profile **B**. Both profiles may have a route named `shared`. Pressing **Wake** in B's dashboard must set B's manual wake flag, poll B's accounts, evaluate B's memory and deliver to B's bound session. If B has no credential, the poll must fail rather than read A's Inbox.

`os.environ["HERMES_HOME"]` describes the launch environment, not the current request. Temporarily changing it during dispatch exposes B to concurrent readers in A. A lock on B's adapter cannot protect A's adapter or unrelated Hermes code. Restoring the value afterward does nothing for a read that already happened. Conversely, switching only the home path can pair B's database with A's credentials.

This design for [issue #100](https://github.com/HatsuneMiku3939/hermes-waltz/issues/100) requires **one trusted owner per operation**. Storage, credential lookup and execution must agree on that owner before work proceeds.

---

## Scope & Non-Goals

### In Scope

- Runtime registration, SQLite discovery and dashboard reads and writes.
- Connector and device calls, scheduled and manual wakes, both triage modes and ephemeral session deletion.
- Owner propagation across tasks, threads and subprocesses, including a gateway that begins multiplexing after registration.

### Out of Scope

- **OS-user sandboxing**: Profiles share an operating system user. These contracts prevent accidental cross-profile access by Waltz, not arbitrary file access by hostile code running as that user.
- **Kernel changes**: As in [001 — Kernel & Plugin Architecture](001-architecture.md), `waltz/kernel/` remains pure Python + SQLite with zero Hermes imports. Isolation belongs in `waltz/hermes_adapter/` and `dashboard/plugin_api.py`. No profile column, schema migration or source-specific profile logic is required.
- **New authority**: No changes to route authorization, connector permissions, plugin capabilities or Hermes approval policy. A profile is not a session identity.

---

## Trust & Isolation Model

`WaltzPluginRuntime` captures `owner_home` once from the trusted registration context and passes it to its adapters. A dashboard operation instead takes its owner from Hermes routing at request time. Neither a route ID nor a client-supplied profile name establishes ownership.

Hermes exposes two distinct pieces of task-local state: a `ContextVar` home override for path lookups and a `secret_scope` mapping stamped with the `profile_home` it represents. Compare canonical identities with `hermes_home_key` against the launch home from `get_routing_process_hermes_home()`. The effective home inside a nested call is not evidence of which profile launched the process.

| Requested owner | Credential contract inside the call |
| --- | --- |
| Same owner as the current stamp | Preserve the mapping, including an empty mapping. An absent key is not permission to search A. |
| B, selected explicitly or by the active override | Install a B-stamped mapping using `build_profile_secret_scope` when needed, even if process-wide multiplexing is off. Never inherit A's profile credentials. |
| A while B is bound | Install A's launch-policy mapping, including approved environment-only credentials. Never relabel B's mapping or reconstruct A solely from files. |

`launch_body()` registers a fallback for a transition into multiplexing. It does **not** replace a foreign mapping already in scope. Its standalone shortcut is safe only for an unconflicted launch context. In `B → A → B`, the inner call must actually read A's credential and the outer call must recover B's credential, including on exception.

`is_multiplex_active()` combines process-wide and task-local policy. A new thread may see neither the originating task's flag nor its override. Carry the owner's multiplexing requirement separately from the request, and combine it with the current Hermes policy at execution time. Never turn off an active process policy or retain the registering session's credentials for later ticks.

---

## Core Contracts & Interfaces

`waltz/hermes_adapter/profile_scope.py` defines the following internal interfaces. Hermes imports remain lazy so standalone callers can load Waltz without Hermes.

```text
resolve_hermes_home(owner_home: Path | str | None = None) -> Path
bind_profile_scope(owner_home: Path | str | None = None, *, multiplex: bool = False) -> ContextManager[None]
build_subprocess_env(owner_home: Path) -> dict[str, str]
```

### Home Resolution & Binding

1. `resolve_hermes_home` prefers a nonblank trusted explicit owner, then `hermes_constants.get_hermes_home()`. Only standalone use without Hermes may fall back to `HERMES_HOME`, then `~/.hermes`. An installed resolver raising an exception is not an absent installation.
2. `bind_profile_scope` sets the home override before profile-dependent lookups. Enable task-local multiplexing where required. Check both `current_secret_scope()` and `current_secret_scope_home()` before reusing any mapping. Apply the ownership rules above without mutating the caller's mapping.
3. Yield only after binding succeeds. Pair `set_hermes_home_override`, `set_multiplex_context` and `set_secret_scope` with their matching resets in reverse acquisition order, including partial setup failures. Missing binding APIs, ambiguous ownership or a failed scope builder must stop the operation **before** invoking the target.

### Child Environment Allowlist

`build_subprocess_env` starts with an empty dictionary, not `os.environ.copy()` minus known tokens. A plugin can use an arbitrary credential name.

- Supply a trusted executable search path, required platform and locale settings, explicit owner `HERMES_HOME` and owner-safe home and scratch directories. Apply `apply_subprocess_home_env` under the bound owner and verify the resulting paths. This helper adjusts paths; it does not sanitize credentials.
- Pin the CLI profile flag when the owner has a profile name: `hermes_cli/main.py::_apply_profile_override()` still consults `<root>/active_profile` (the sticky profile set by `hermes profile use`) whenever `HERMES_HOME` points at the root (`default`) home without an explicit `-p`/`--profile` flag. Pass `-p <name>` (from public `hermes_constants.profile_name_for_home(owner_home)`) to both `hermes chat --oneshot` and `hermes sessions delete --yes` whenever a profile name (`"default"` or a named `<name>`) is returned; omit `-p` and rely on `HERMES_HOME` alone when `profile_name_for_home` returns `None` (standalone custom or temporary homes outside any profile tree). Because `-p` does not scrub inherited process variables, the allowlisted child `env` remains mandatory in all cases.
- Let the child load the owner's configuration. Forward only individually required launch-only credentials from a verified matching scope, never the entire mapping.
- Omit ambient profile selectors, gateway and session identity, Python import overrides, plugin-host markers and all other unapproved variables. The configured workspace selects a working directory, not a credential source. Refuse execution if shell startup, workspace configuration or a default account could silently supply A's credential when B's is missing.

---

## Storage & Dashboard Ownership Boundary

### Runtime Storage & Migration

`WaltzPluginRuntime` validates `ctx.state.data_dir` and `owner_home` against the canonical `<owner_home>/plugin-data` root before creating or opening storage. Checking only that a path is below A's home would accept `A/profiles/B/plugin-data`. Reject conflicting configuration, symlink redirects and path escapes without touching either database.

When `ctx.state.data_dir` resides under `<owner_home>/plugin-data`, the runtime stores `waltz.db` in Hermes's public per-plugin storage directory (`plugins.plugin_storage.plugin_data_dir("hermes-waltz")`, resolving to `<owner_home>/plugin-data/hermes-waltz/waltz.db`). If that database does not yet exist and a legacy `ctx.state.data_dir/waltz.db` exists, the runtime runs a one-time SQLite online backup (`sqlite3.Connection.backup`) into a sibling temp file and atomically replaces the target path, preserving the legacy file on disk.

### Request-Time Discovery

`WaltzDashboardService._resolve_db_path` resolves the database lazily for every operation. The default service must not cache the first request's owner or database. `db_path.py` resolves `<owner_home>/plugin-data/hermes-waltz/waltz.db` via `plugins.plugin_storage.plugin_data_dir("hermes-waltz")` (falling back to `<owner_home>/plugin-data/hermes-waltz/waltz.db` in standalone environments without Hermes), rejecting symlinked `plugin-data` roots and symlink escapes at every step. Missing B storage never triggers a search in A.

An in-process router can supply the active home override. Hermes may instead forward a secondary user plugin to a separate dashboard plugin host, even when the launch router runs in process. Gateway `ContextVar` values do not cross that boundary. Resolve against the home established by Hermes in the receiving host, not a header, URL segment or request body interpreted by Waltz. If Hermes cannot establish the selected owner, the request must fail rather than reach the launch database.

---

## Adapter & Execution Boundaries

### Connector & Device Dispatch

Enter the owner scope **before** lazy imports, dispatcher resolution and invocation of `dispatch_connector_call` or `ctx.dispatch_tool`. Preserve the existing read-only connector allowlist, device restrictions and structured failures. Neither adapter may swap the process home, even temporarily. Delivery still uses the selected runtime's bound route and session.

### Scheduler Ticks & Route Workers

- Start background work in a clean context with the captured owner and multiplexing requirement. Both the daemon thread and the asynchronous `asyncio.to_thread` path enter `run_scheduler_tick_sync` under that owner before pruning or consuming pending work. A failed entry leaves pending work untouched.
- Bind again in `_execute_route_wake` before source synchronization, for serial execution and each `ThreadPoolExecutor` submission. Do not share an entered context across workers. Resolve credentials afresh on later ticks so rotation takes effect.
- Unwind on worker errors and cancellation. Reusing a thread must not reuse its last owner's scope. Unloading A must stop only A's scheduler; reloading must not duplicate it.

### Light & Full Triage

**Light triage** reads memory through `_load_hermes_memory_context` and calls `complete_structured` under the same owner scope. A B prompt must never include A's memory.

**Full triage** builds one safe environment snapshot before `hermes chat --oneshot` and resolves any CLI profile selector (`-p <name>` via `profile_name_for_home(owner_home)`, omitted when `None`) for the same owner. Pass independent copies of that environment snapshot and the same profile selector to chat and to `_cleanup_ephemeral_session` for `hermes sessions delete --yes`. On success, timeout, nonzero exit or parse failure, delete only a valid captured session ID under the original owner. Never recompute the home or profile flag from ambient state during cleanup: A and B can have identical session IDs, and a sticky `active_profile` file must never hijack a `default`-profile child.

---

## Hermes Public Plugin API & Compatibility Surface

Prefer the public entries `hermes_constants`, `agent.secret_scope`, and `gateway.session_context:get_session_env` in Hermes `hermes_cli/data/plugin_api.json`. Keep legacy `hermes_cli.profile_env.is_process_home` and `tui_gateway.launch_profile_policy` (`launch_body`, `owner_secret_scope`) behind the adapter's launch-policy boundary. Do not import a private child-environment builder or hide private imports dynamically.

Session lookup and connector dispatch boundaries:

- `gateway.session_context:get_session_env("HERMES_SESSION_KEY", "")` is the public API for reading the calling session key (matching `hermes_cli/plugin_session.py:session_key()`). Hermes gateway propagates `HERMES_SESSION_KEY` via task-local `ContextVar`s without writing it to `os.environ`, cleared gateway contexts mask `os.environ` with `""`, and Waltz's `build_subprocess_env()` strips `HERMES_SESSION_*` from spawned child processes. (Outside a bound or cleared gateway turn, `get_session_env` falls back to `os.environ`, which assumes the caller's process environment is not pre-populated with a foreign `HERMES_SESSION_KEY`.)
- `tools.connectors.dispatch.dispatch_connector_call` provides in-process connector dispatch. Connector-backed sources require `plugins.isolation: in_process` where `plugins.isolation: host` lacks an equivalent facility. Successful dashboard routing through a plugin host proves neither hosted connector access nor session propagation.

---

## Security Invariants & Verification Strategy

Use disposable A and B homes, identical route and session IDs, distinct synthetic credentials and memory markers, and a key present only in A. Assert behavior **inside** overlapping calls, not just after restoration.

| Boundary | Required evidence |
| --- | --- |
| Binding & dispatch | Nested calls in both directions, implicit B with process multiplexing off, empty scopes and setup failures preserve the correct stamp and credential. Barrier-synchronized calls observe unchanged process state and owner-specific authorization before the fake network boundary. |
| Storage & dashboard | Concurrent `GET /api/plugins/hermes-waltz/overview` calls return distinct labels. `POST /api/plugins/hermes-waltz/routes/shared/wake` for B changes only B's database. Foreign pointers, symlinks and mismatched roots never expose A. |
| Scheduler & lifecycle | Two registered runtimes overlap manual and scheduled wakes with task-only multiplexing, parallel workers, rotation, errors, cancellation and reload. Verify owner-specific delivery, thread restoration and denial of unbound payload access. |
| Triage | Check memory and model identity together. Run real child processes for chat and cleanup, including failure paths. Check synthetic sentinels without logging secrets; B cannot inherit A's keys or delete A's session, and a sticky `active_profile` naming B cannot redirect an A (`default`) child. |
| Hermes compatibility | Run the [vertical and Webapp suites](../runbooks/hermes-compatibility.md) against the target release. Exercise authenticated Hermes routing to the actual secondary host and denial for unknown or disabled profiles. Compare validator warnings by private symbol, not count. |

A validator pass, a simulated request override or a skipped host scenario is not evidence of end-to-end isolation.
