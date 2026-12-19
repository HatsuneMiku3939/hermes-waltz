# Upstream Issue Candidates for Hermes Agent

This document records candidate upstream improvements for `NousResearch/hermes-agent`, based on historical Waltz spikes and local Gateway usage during Waltz v0.1 through v0.5.

> [!NOTE]
> These entries are proposals derived from observed behavior in earlier development spikes, not claims about every current Hermes Agent release. Before filing any upstream issue, verify the current API and behavior and search for existing upstream issues.

## Summary

| # | Candidate | Priority / Impact | Group | Current Workaround |
| --- | --- | --- | --- | --- |
| 1 | Official background connector API (`ctx.call_connector`, `connectors.read`) | High (host isolation) | Background APIs | Private `tools.connectors.dispatch.dispatch_connector_call` in `waltz/hermes_adapter/connector_port.py` |
| 2 | Lease-free background `ctx.fork_session(session_key=...)` or `ctx.run_background_agent` | High (performance & session context) | Background APIs | Light mode manually passes `MEMORY.md`/`USER.md` to `ctx.llm`; full mode uses `hermes chat -q` |
| 3 | Public `ctx.session_key()` | Medium (host isolation) | Context & consent | In-process `gateway.session_context:get_session_env("HERMES_SESSION_KEY", "")` in `waltz/hermes_adapter/context_guard.py` |
| 4 | Standard capability/install consent for `allow_gateway_injection` | Medium (installation UX) | Context & consent | `hermes config set plugins.entries.<id>.allow_gateway_injection true` |
| 5 | Support `ctx.spawn_task` from synchronous `register(ctx)` or deferred scheduling | Medium | Loader / runtime DX | Fallback to a daemon `threading.Thread` |
| 6 | Improve standalone plugin loading and reload DX | Low to medium | Loader / runtime DX | Bootstrap `sys.path`, run `hermes gateway restart` on reload, call `ctx.register_skill(...)` explicitly |

---

## 1. Official Background Connector API (`ctx.call_connector` and `connectors.read`)

- **Priority / Impact:** High (host isolation)
- **Observed Behavior & Workaround:** Waltz polls Gmail and Google Calendar in read-only mode. Currently, `waltz/hermes_adapter/connector_port.py` calls the private `tools.connectors.dispatch.dispatch_connector_call` function. Plugin validation flags private core imports (catalog rule 9), and the default `plugins.isolation: host` process boundary complicates this workaround.
- **Proposed Improvement:** Introduce `connectors.read` and `connectors.invoke` capabilities alongside a public `ctx.call_connector(tool_name, arguments, *, readonly=True)` method exposed over host RPC.

## 2. Lease-Free Background `ctx.fork_session(session_key=...)` or `ctx.run_background_agent`

- **Priority / Impact:** High (performance and session context)
- **Observed Behavior & Workaround:** `ctx.llm.complete_structured` executes a raw turn without memory, `AGENTS.md`, skills, or tools. `ctx.fork_session` can preserve session context, warmth, and scoped tools without mutating the transcript, but the observed API requires a 60-second `side_question_token` after `post_llm_call`, which is incompatible with autonomous polling every 5–10 minutes. As a workaround, light mode manually supplies `MEMORY.md` and `USER.md` to `ctx.llm`, while full mode invokes `hermes chat -q`.
- **Proposed Improvement:** Add an `llm.session_fork` capability (or `ctx.run_background_agent`) for bounded background forks targeting a session with read-only tools and explicit limits (such as `session_key`, `prompt`, `tools`, and `max_iterations`).

## 3. Public `ctx.session_key()`

- **Priority / Impact:** Medium (host isolation)
- **Observed Behavior & Workaround:** `ctx.session_surface()` and `ctx.session_cwd()` do not expose the current tool invocation's session key. Waltz currently reads `gateway.session_context:get_session_env("HERMES_SESSION_KEY", "")`, which is public in-process but cannot read the gateway's `ContextVar` under `plugins.isolation: host`.
- **Proposed Improvement:** Provide a public `PluginContext.session_key() -> str` method backed by the gateway, including under host isolation.

## 4. Standard Capability / Install Consent for `allow_gateway_injection`

- **Priority / Impact:** Medium (installation UX)
- **Observed Behavior & Workaround:** Spike 002 found that `ctx.inject_message(...)` retained native channel UX and session continuity, whereas `ctx.post_message` refuses calls from background work and `ctx.post_card` refuses group channels and does not expose the full card to the next model turn. The current workaround requires manually running `hermes config set plugins.entries.<id>.allow_gateway_injection true`.
- **Proposed Improvement:** Surface a standard capability such as `gateway.inject_message` in the plugin manifest install-consent flow.

## 5. Support `ctx.spawn_task` from Synchronous `register(ctx)` or Deferred Scheduling

- **Priority / Impact:** Medium
- **Observed Behavior & Workaround:** During plugin loading and reloading, the observed thread had no running `asyncio` event loop (`RuntimeError: no running event loop`). Because `ctx.spawn_task` could not be called there, Waltz falls back to starting a daemon `threading.Thread`.
- **Proposed Improvement:** Provide a gateway-ready lifecycle hook or automatically drain deferred `ctx.spawn_task` requests once the event loop starts.

## 6. Improve Standalone Plugin Loading and Reload DX

- **Priority / Impact:** Low to medium
- **Observed Behavior & Workaround:** Several standalone plugin ergonomics issues were observed:
  - The standalone plugin root is absent from `sys.path`, so sibling imports require manual bootstrapping.
  - Unloading or reloading leaves `waltz.*` modules cached in `sys.modules`, requiring `hermes gateway restart`.
  - Standalone manifest `skills:` declarations alone did not register skills without explicit `ctx.register_skill(...)` calls.
- **Proposed Improvement:** Add package-root import support (or clearer validation guidance), optional unloading of plugin-owned submodules on reload, and validation of manifest `skills:` declarations against `ctx.register_skill`.

---

## Submission Checklist

Before filing any of these candidates upstream on `NousResearch/hermes-agent`:

- **Public reproduction readiness:** Historically, filing with public reproduction links was planned only after a public Waltz repository and 1–2 weeks of operational stabilization (not yet claimed as completed).
- **Verify current behavior & duplicates:** Check the target `NousResearch/hermes-agent` release's current APIs and search existing upstream issues and PRs for duplicates.
- **Consider historical grouping:**
  - Group 1 (Background APIs): Candidates 1–2
  - Group 2 (Context and consent): Candidates 3–4
  - Group 3 (Loader / runtime DX): Candidates 5–6
- **Sanitize public reports:** Omit local host paths, credentials, and any private tracker or internal document links.
