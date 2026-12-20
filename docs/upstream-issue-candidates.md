# Upstream Issue Candidates for Hermes Agent

This document records candidate upstream improvements for `NousResearch/hermes-agent`, verified against `NousResearch/hermes-agent` (`main` @ `364f658`) and `hermes-waltz` v0.15.0.

> [!NOTE]
> Before filing any upstream issue, re-verify against the latest `NousResearch/hermes-agent` `main` and search existing upstream issues and PRs for duplicates.

## Summary

| # | Candidate | Priority / Impact | Group | Tracking | Current Workaround |
| --- | --- | --- | --- | --- | --- |
| 1 | Official background connector API (`ctx.call_connector`, `connectors.read`) | High (host isolation) | Background APIs | #93 | Private `tools.connectors.dispatch.dispatch_connector_call` in `waltz/hermes_adapter/connector_port.py` |
| 2 | Lease-free background session fork or `ctx.run_background_agent` | High (performance & session context) | Background APIs | #95 | Light mode passes `MEMORY.md`/`USER.md` to `ctx.llm`; full mode runs `hermes chat --oneshot -Q` |
| 3 | Public `ctx.session_key()` with host-isolation RPC | Medium (host isolation) | Context & consent | #93 | In-process `gateway.session_context:get_session_env("HERMES_SESSION_KEY", "")` in `waltz/hermes_adapter/context_guard.py` |
| 4 | Standard capability and install consent for `allow_gateway_injection` | Medium (installation UX) | Context & consent | #96 | `hermes config set plugins.entries.<id>.allow_gateway_injection true` |
| 5 | Support `ctx.spawn_task` from synchronous `register(ctx)` or deferred scheduling | Medium | Loader / runtime DX | — | Daemon `threading.Thread` fallback in `waltz/hermes_adapter/scheduler_runner.py` |
| 6 | Standalone plugin validation and relative-import docs | Low | Loader / runtime DX | — | `sys.path` bootstrap in `__init__.py`, `hermes gateway restart` on reload, explicit `ctx.register_skill(...)` |
| 7 | Fail-closed `ctx.inject_message` validation for unknown/deleted `session_key`s and delivery feedback | Medium (reliability) | Context & consent | #99 | Chat-initiated `waltz_bind` only (no manual UI `session_key` input); per-route health tracks sync `False`/errors |

---

## 1. Official Background Connector API (`ctx.call_connector` and `connectors.read`)

- **Priority / Impact:** High (host isolation)
- **Tracking:** #93
- **Observed Behavior & Workaround:** Waltz polls Gmail and Google Calendar in read-only mode. Currently, `waltz/hermes_adapter/connector_port.py` calls the private `tools.connectors.dispatch.dispatch_connector_call` function (`tools.connectors` is not listed in `hermes_cli/data/plugin_api.json`). Plugin validation flags this under catalog rule 9 (private core imports), and it breaks under `plugins.isolation: host` (the opt-in subprocess isolation mode; default is `in_process`).
- **Proposed Improvement:** Introduce `connectors.read` and `connectors.invoke` capabilities alongside a public `ctx.call_connector(tool_name, arguments, *, readonly=True)` method exposed over host RPC.

## 2. Lease-Free Background Session Fork or `ctx.run_background_agent`

- **Priority / Impact:** High (performance and session context)
- **Tracking:** #95
- **Observed Behavior & Workaround:** Hermes already provides the `llm.session_fork` capability and experimental `ctx.fork_session(...)` (as well as session-less `ctx.register_idle_task(...)`), but three constraints keep `ctx.fork_session` from replacing Waltz's autonomous background polling:
  - It requires a 60-second `side_question_token` lease issued only from `post_llm_call` or a slash command, which does not work for autonomous periodic polling every 5 to 10 minutes.
  - Its tool allowlist excludes `connectors__*` and MCP tools.
  - Under `plugins.isolation: host`, `ctx.fork_session` raises `PluginHostUnsupported`.
  As a workaround, light mode manually supplies `MEMORY.md` and `USER.md` to `ctx.llm`, while full mode invokes `hermes chat --oneshot -Q`, parses `session_id:` from stderr, and cleans up via `hermes sessions delete --yes` (`waltz/hermes_adapter/filter_port.py`).
- **Proposed Improvement:** Extend `llm.session_fork` with a lease-free background fork (or add `ctx.run_background_agent`) targeting a session with explicit bounds (`session_key`, `prompt`, `tools`, `max_iterations`, `timeout`) and host-isolation support.

## 3. Public `ctx.session_key()` with Host-Isolation RPC

- **Priority / Impact:** Medium (host isolation)
- **Tracking:** #93
- **Observed Behavior & Workaround:** `hermes_cli/plugin_session.py` already defines an internal `session_key()` helper, and sibling session-context helpers (`turn_client`, `turn_origin`, `session_viewers`, `active_clients`, `webhook_delivery_platforms`, `session_source`, `in_delegated_child`, `fork_origin`) are exposed on `PluginContext` with gateway RPC support under `plugins.isolation: host`. However, `session_key()` is neither listed in `hermes_cli/data/plugin_api.json` nor exposed on `PluginContext`. Waltz currently reads `gateway.session_context:get_session_env("HERMES_SESSION_KEY", "")` in `waltz/hermes_adapter/context_guard.py`, which is public in-process but cannot read the gateway's `ContextVar` under `plugins.isolation: host`.
- **Proposed Improvement:** Expose `PluginContext.session_key() -> str` backed by the gateway, including over RPC under `plugins.isolation: host`.

## 4. Standard Capability / Install Consent for `allow_gateway_injection`

- **Priority / Impact:** Medium (installation UX)
- **Tracking:** #96
- **Observed Behavior & Workaround:** `ctx.inject_message(...)` preserves native channel UX and session continuity, whereas `ctx.post_message` refuses calls from background work and `ctx.post_card` does not expose card text to the next model turn (and both are unsupported under `plugins.isolation: host`). In `hermes_cli/plugin_capabilities.py`, `gateway.platform_actions` has already been migrated from its legacy `allow_platform_actions` config key to a standard capability, while `allow_gateway_injection` remains a legacy config key checked directly in `hermes_cli/plugins_context.py`, requiring users to run `hermes config set plugins.entries.<id>.allow_gateway_injection true`.
- **Proposed Improvement:** Migrate `allow_gateway_injection` to a standard capability (such as `gateway.inject_message`) in `CAPABILITY_REGISTRY` with backward-compatible `legacy_path` mapping in the install-consent flow.

## 5. Support `ctx.spawn_task` from Synchronous `register(ctx)` or Deferred Scheduling

- **Priority / Impact:** Medium
- **Observed Behavior & Workaround:** `PluginContext.spawn_task` in `hermes_cli/plugins_context.py` calls `asyncio.get_running_loop()` directly. When `register(ctx)` runs on a synchronous thread without a running event loop, `ctx.spawn_task` raises `RuntimeError: no running event loop`. Waltz falls back to a daemon `threading.Thread` in `waltz/hermes_adapter/scheduler_runner.py`.
- **Proposed Improvement:** Provide a gateway-ready lifecycle hook or queue deferred `ctx.spawn_task` coroutines until the event loop starts.

## 6. Standalone Plugin Validation and Relative-Import Docs

- **Priority / Impact:** Low
- **Observed Behavior & Workaround:**
  - `hermes_cli/plugins_loader.py` loads directory plugins under `hermes_plugins.<slug>` (`submodule_search_locations=[str(plugin_dir)]`) and evicts `hermes_plugins.<slug>.*` submodules on reload via `_evict_modules`. Plugins that use top-level absolute imports (like Waltz's `waltz.*`) must bootstrap `sys.path` in `__init__.py`, and their top-level modules remain outside `hermes_plugins.<slug>.*`, so hot-reload does not evict them and `hermes gateway restart` is required.
  - Manifest `skills:` auto-registration only runs for portable Agent Plugins (`_load_portable_plugin`); standalone Python plugins must call `ctx.register_skill(...)` explicitly, while a `skills:` entry in a standalone `plugin.yaml` is silently ignored.
- **Proposed Improvement:** Warn in `hermes plugins validate` when a standalone `plugin.yaml` declares `skills:` without registering them, and document relative imports under `hermes_plugins.<slug>` as the recommended pattern for hot-reloadable directory plugins.

## 7. Fail-Closed `ctx.inject_message` Validation for Unknown or Deleted `session_key`s

- **Priority / Impact:** Medium (reliability)
- **Tracking:** #99
- **Observed Behavior & Workaround:** In `gateway/run_plugin_injection.py`, `_plugin_session_key_admissible` checks `self.session_store.lookup_by_session_key(session_key)` and returns `True` when `entry is None or entry.origin is None`. `_schedule_plugin_message_injection` then schedules `_dispatch_plugin_message_injection` asynchronously and returns `True` synchronously to the plugin, even though the async dispatcher later drops the message with `"Plugin message injection was not routed"`. Hard-deleting a session via `DELETE /api/sessions/{session_id}` (`gateway/platforms/api_server.py`) removes the entry from `session_store`, so subsequent `ctx.inject_message` calls return `True` while silently dropping wakes. Asynchronous platform egress failures (such as a deleted Discord thread or archived Slack channel after turn admission) also occur after `ctx.inject_message` has returned `True`. As a workaround, Waltz restricts re-binding to chat-initiated `waltz_bind` (preventing manual `session_key` typos in the Settings UI) and tracks synchronous `ctx.inject_message` refusals and exceptions per route.
- **Proposed Improvement:** Return `False` synchronously (or a structured delivery error) from `ctx.inject_message` when `session_key` has no active `SessionStore` entry or no deliverable origin, and optionally expose an async delivery-failure callback or status hook for platform egress errors.

---

## Submission Checklist

Before filing any of these candidates upstream on `NousResearch/hermes-agent`:

- **Verify current behavior & duplicates:** Check the latest `NousResearch/hermes-agent` `main` APIs and search existing upstream issues and PRs for duplicates.
- **Suggested grouping:**
  - Group 1 (Background APIs): Candidates 1 and 2
  - Group 2 (Context and consent): Candidates 3, 4, and 7
  - Group 3 (Loader / runtime DX): Candidates 5 and 6
- **Sanitize public reports:** Omit local host paths, credentials, and any private tracker or internal document links.
