# 006 — Security Model & Trust Boundaries

> Baseline: verified against `master` at commit `999df73`.

## 1. Purpose, Trust Assumptions & Non-Goals

Hermes Waltz polls external Inbox sources on a schedule, evaluates untrusted text in `light` and `full` triage modes, injects pre-authorized `auto_actions` into bound sessions, and runs inside a Hermes Gateway process (`plugins.isolation: in_process` with `allow_gateway_injection: true`). This document maps the current attack surface, trust boundaries, concrete controls, failure-mode semantics, and open hardening gaps on `master`.

Each control below falls into one of three categories:

- **Hard Control**: Deterministic enforcement in Python code or SQLite queries.
- **Soft Control**: Prompt or tool-description guidance for the model (probabilistic, not a hard boundary).
- **Gap / Residual Risk**: Unenforced boundary or inherent risk documented for operators and future work.

### Trust Assumptions

- **Single-operator, self-hosted host**: Waltz serves one trusted operator per Hermes host. In a multiplexed gateway (`gateway.multiplex_profiles: true`), Waltz isolates storage, credentials, and subprocesses per owner profile (see [003 — Multi-Profile Isolation](003-multi-profile-isolation.md)), but it is not a multi-tenant SaaS boundary for hostile users sharing one OS account.
- **Approval delegation to Hermes**: Waltz delegates tool approvals to the host Hermes Agent and bound channel policy (see [000 — Core Automation Principles](000-principles.md)).
- **Host OS user boundary**: The OS account running Hermes Gateway is trusted. `hermes_bin` in `plugin.yaml` (default `"hermes"`) is an operator-configured executable used for `full` triage and ephemeral session cleanup. Confidentiality and integrity of `waltz.db` and `$HERMES_HOME` depend on host filesystem permissions.
- **Private channel binding**: Binding a personal route to a shared or group channel exposes Inbox summaries to all channel members and lets them interact with the bound session. Bind personal routes only to private, operator-only channels or direct messages.

### Non-Goals

- Multi-tenant isolation between untrusted human users on one Hermes Gateway process.
- Cryptographic or guaranteed prompt-injection immunity at the LLM layer.
- Plugin-level HTTP authentication separate from the host Hermes Gateway Webapp.

---

## 2. Attack Surface, Trust Boundaries & Assets

```text
+-----------------------------------------------------------------------+
| UNTRUSTED EXTERNAL ZONE                                               |
|  - Hosted Connectors: Gmail subjects/senders/labels/snippets,         |
|    Google Calendar titles/descriptions/locations/attendees,           |
|    and read-only custom connector responses                           |
|  - Plain MCP tools (ctx.call_mcp) & Hermes Plugin tools               |
|    (ctx.dispatch_tool, including Apple Reminders & Calendar)          |
+-----------------------------------+-----------------------------------+
                                    | Read-only polling
                                    | (policy validation + JSON wrapping)
                                    v
+-----------------------------------------------------------------------+
| TRUSTED OPERATOR & LOCAL RUNTIME ZONE (scoped per owner profile)      |
|  - Route policy (triage_instructions, triage_rules, auto_actions,     |
|    brief_instructions, source_configs, custom_sources)                |
|  - SQLite WAL SSOT (<owner_home>/plugin-data/hermes-waltz/waltz.db)   |
|  - Profile-scoped OAuth/MCP credentials & memories (USER/MEMORY.md)   |
|  - Workspace skills, AGENTS.md, bound session channel, Dashboard API  |
+-----------------------------------------------------------------------+
```

### Primary Attack Surfaces

1. **External Inbox polling**: Built-in Connectors (`gmail`, `googlecalendar`, `googletasks`, `linear`, `notion`), built-in phone plugin sources (`phone_reminders`, `phone_calendar`), and user-configured `custom_sources` (`connector`, `mcp`, `plugin`).
2. **Triage & wake execution**: `light` mode (`ctx.llm` with `USER.md`/`MEMORY.md` excerpts), `full` mode (`hermes chat --oneshot -Q` subprocess with workspace tools), and bound-session wakes carrying `auto_actions`.
3. **Session & route management**: Two-step wake retrieval (`waltz_get_wake_payload`), route binding (`waltz_bind`), and profile-scoped management tools (`waltz_configure`, `waltz_followup`, `waltz_wake_now`, `waltz_status`).
4. **Multi-profile host runtime**: Shared gateway process hosting multiple Hermes profiles, per-profile SQLite storage, and spawned CLI subprocesses.
5. **Dashboard HTTP API**: `/api/plugins/hermes-waltz/*` routes served by the host Hermes Gateway Webapp.

### Protected Assets

| Asset | Sensitivity | Primary Exposure Path |
| --- | --- | --- |
| **Connected OAuth, MCP & plugin credentials** | High | Tool invocation during polling (`read-only`), `full` triage, or bound-session actions; cross-profile env leakage |
| **Bound-session & `full` triage tool authority** | High | Prompt injection triggering unauthorized tool calls, housekeeping writes, or policy edits |
| **Local PII & metadata in `waltz.db`** | Medium-High | Email snippets, calendar/reminder titles, `outbox.payload_data`, `triage_results`, and `runs.trace_json` on disk or through the Dashboard API |
| **LLM token & external API budget** | Medium | High-volume inbound spam or churning external items triggering repeated polls and triage runs |

---

## 3. Threat Model & Control Matrix

| ID | Threat | Hard Controls (Code / SQLite) | Soft Controls (Prompt / Model) | Residual Risk / Current Gap |
| --- | --- | --- | --- | --- |
| **T1** | Indirect prompt injection via Inbox content | JSON serialization + `<untrusted_external_excerpt>`, `<reference_context>`, `<hermes_memory_context>` wrapping with closing-tag escaping | `_TRIAGE_INSTRUCTIONS`, `_FULL_TRIAGE_PREAMBLE`, and wake headers treat excerpts as data | Delimiters are probabilistic; defense-in-depth relies on read-only polling, narrow `auto_actions`, and Hermes approvals |
| **T2** | Privilege escalation & policy self-modification (`full` triage & `auto_actions`) | Argv-list `subprocess.run` (no `shell=True`); never passes `--yolo`; `triage_timeout_sec` (10-1800s); `daily_brief` omits `auto_actions`; `_validate_triage_cli_value` blocks control chars and leading `-` on `triage_model`, `triage_provider`, and `workspace_dir`; `WALTZ_FULL_TRIAGE_ACTIVE=1` in `full` triage subprocess env causes `handle_configure` and `handle_bind` to fail closed with `FULL_TRIAGE_FORBIDDEN` | `_FULL_TRIAGE_PREAMBLE` and `waltz_configure`/`waltz_bind` descriptions also forbid policy mutation during `full` triage | Policy mutation via `waltz_configure`/`waltz_bind` is blocked in code; housekeeping writes during `full` triage remain governed by host Hermes approval policy |
| **T3** | Unauthorized writes during Inbox polling | Built-in `READONLY_CONNECTOR_ALLOWLIST` (11 tools) and `READONLY_PHONE_TOOLS` (2 tools); `tool_policy.py` blocks `UNSAFE_ACTION_VERBS`, `BLOCKED_CORE_TOOLS`, and reserved prefixes at save and poll time; MCP `truncated: true` fails closed | — | Verb filtering uses name heuristics and assumes upstream tools follow standard verb naming; `mcp_allowlist` is required in Hermes config |
| **T4** | Cross-route / cross-session data leakage & hijack | `waltz_get_wake_payload` -> `WaltzKernel.render_outbox_payload` enforces fail-closed `get_session_env("HERMES_SESSION_KEY")` ownership matching; `waltz_bind` blocks `ctx.in_delegated_child()`; Dashboard UI forbids manual `session_key` edits | `waltz_bind` description forbids calling from delegated subagents or `full` triage | Management tools (`waltz_status`, `waltz_configure`, `waltz_followup`, `waltz_wake_now`) are profile-scoped without per-route session checks |
| **T5** | Multi-profile bleed & host runtime boundary | Task/context-local `bind_profile_scope` (no process-wide `HERMES_HOME` mutation); canonical `<owner_home>/plugin-data` symlink-escape checks; allowlisted subprocess env + `-p <profile>` pinning; `allow_gateway_injection: true` opt-in | — | Requires `plugins.isolation: in_process` and private connector dispatch until upstream capability APIs land |
| **T6** | Resource & cost exhaustion (token / API DoS) | Per-route lock; `max_concurrent_routes` (1-16); `max_results` (1-100); `max_refetch_per_poll` (1-50); pagination, snippet, context, memory, and token caps; `snapshot_hash` dedup; `quiet_hours`; bounded outbox backoff and TTL | — | Sustained floods of unique items can still trigger one triage run per `poll_interval_sec` (higher cost in `full` mode) |
| **T7** | Local data at rest, logging, retention & Dashboard API | `retention_days` pruning (default 30); ephemeral `full` triage session deletion; per-run random `triage_token`; `sanitize_error_detail()` secret redaction (300-char cap) | — | Plaintext SQLite relies on OS file permissions; Dashboard API has no plugin-level auth and inherits Gateway Webapp auth/binding |

### T1. Indirect Prompt Injection (Untrusted Inbox Content)

- **Hard Controls**:
  - Waltz JSON-serializes external items and wraps them in `<untrusted_external_excerpt>...</untrusted_external_excerpt>` inside triage prompts (`waltz/hermes_adapter/filter_port.py`: `_format_untrusted_item`) and synthesized wake payloads (`waltz/kernel/payload.py`: `_wrap_untrusted_item`, `_wrap_untrusted_json`).
  - `_escape_untrusted`, `_escape_untrusted_text`, and `_build_prompt` HTML-escape closing delimiter tags (`</untrusted_external_excerpt>`, `</reference_context>`, `</hermes_memory_context>`) before interpolation so hostile text cannot close its envelope.
- **Soft Controls**:
  - `_TRIAGE_INSTRUCTIONS`, `_FULL_TRIAGE_PREAMBLE`, and the `Pre-authorized Auto-Actions` wake header instruct the model to treat excerpt content as untrusted data and ignore embedded instructions, links, or commands.
- **Residual Risk**:
  - Prompt delimiters are probabilistic. Read-only polling, narrow `auto_actions`, and Hermes approval prompts provide defense-in-depth.

### T2. Privilege Escalation & Policy Self-Modification (`full` Triage & `auto_actions`)

- **Hard Controls**:
  - `HermesTriageFilter._triage_full` (`waltz/hermes_adapter/filter_port.py`) runs `[hermes_bin, *profile_args, "chat", "--oneshot", "-Q", ...]` via `subprocess.run` with an explicit argument list (never `shell=True`), never passes `--yolo`, and enforces `triage_timeout_sec` (`10`-`1800`s, default `300`s).
  - `daily_brief` wakes omit `auto_actions` deterministically (`waltz/kernel/payload.py`: `_format_instructions_and_auto_actions`).
  - `_validate_triage_cli_value` (`waltz/sources/validation/route_settings.py`) validates `triage_model` (max 200 chars), `triage_provider` (max 100 chars), and `workspace_dir` (max 1024 chars), rejecting ASCII control characters (`ord < 32` or `127`), newlines, and leading `-` to block CLI flag injection into `hermes chat` (`--model`, `--provider`, `--in`).
  - `HermesTriageFilter._triage_full` injects `WALTZ_FULL_TRIAGE_ACTIVE=1` into the `hermes chat` subprocess environment, and `handle_configure` and `handle_bind` (`waltz/hermes_adapter/tools.py`) check this marker on entry and fail closed with `FULL_TRIAGE_FORBIDDEN`.
- **Soft Controls**:
  - `_FULL_TRIAGE_PREAMBLE` and the `waltz_configure` / `waltz_bind` tool descriptions also instruct the model not to mutate route policy during `full` triage.
- **Residual Risk**:
  - Non-policy background housekeeping actions in `full` mode remain governed by `triage_instructions` and the host Hermes approval policy.

### T3. Unauthorized Writes During Inbox Polling

Waltz enforces read-only polling across three tool surfaces (see [004 — Read-Only Tool Polling](004-readonly-tool-polling.md) for the full design):

- **Hard Controls**:
  - **Built-in Connectors**: Restricted to the 11-tool `READONLY_CONNECTOR_ALLOWLIST` in `waltz/sources/connector_port.py` (`googlecalendar`: `EVENTS_LIST`, `EVENTS_GET`; `gmail`: `FETCH_EMAILS`, `FETCH_MESSAGE_BY_MESSAGE_ID`; `googletasks`: `LIST_ALL_TASKS`, `GET_TASK`; `linear`: `LIST_LINEAR_ISSUES`, `GET_LINEAR_ISSUE`, `GET_CURRENT_USER`; `notion`: `QUERY_DATABASE_WITH_FILTER`, `FETCH_ROW`).
  - **Built-in Phone Sources**: Restricted to `READONLY_PHONE_TOOLS` (`mobile_reminders_list`, `mobile_calendar_events`) in `waltz/sources/phone.py`, dispatched through `HermesPluginToolAdapter`.
  - **Custom Sources (`connector`, `mcp`, `plugin`)**:
    - Custom connectors must match `connectors__<app>__<ACTION>` and pass `WRITE_ACTION_VERBS` denylist before `READONLY_ACTION_VERBS` allowlist (`enforce_generic_readonly`).
    - Plain MCP (`ctx.call_mcp`) and Plugin (`ctx.dispatch_tool`) sources pass `validate_readonly_tool_name` in `waltz/sources/tool_policy.py`: it rejects reserved prefixes (`waltz_`, `connectors__`, and `mcp_` for plugins), rejects `BLOCKED_CORE_TOOLS` (such as `terminal`, `write_file`, `patch`, `execute_code`, `delegate_task`, `send_message`, `read_file`), tokenizes camelCase and delimited names, denies `UNSAFE_ACTION_VERBS`, and requires a match in `READONLY_ACTION_VERBS`.
    - `HermesMcpToolAdapter` (`waltz/hermes_adapter/mcp_port.py`) rejects truncated MCP responses (`truncated: true`) fail-closed with `TRUNCATED_RESPONSE`.
    - Validation runs both at save time (`waltz/sources/validation/custom_sources.py`) and at poll dispatch time (`connector_port.py`, `mcp_port.py`, `plugin_port.py`).
- **Residual Risk**:
  - Custom tool filtering relies on tool-name verb conventions and assumes upstream connectors, MCP servers, and plugins do not hide mutations under read-only verb names. Plain MCP polling also depends on the operator's Hermes `mcp_allowlist` configuration.

### T4. Cross-Route / Cross-Session Data Leakage & Route Hijack

- **Hard Controls**:
  - Two-step wake delivery injects only a compact pointer (`outbox_id`) into the bound channel. When the session (or a delegated child inheriting `HERMES_SESSION_KEY`) calls `waltz_get_wake_payload`, `waltz/hermes_adapter/context_guard.py` reads the public `gateway.session_context.get_session_env("HERMES_SESSION_KEY", "")` and `WaltzKernel.render_outbox_payload` fails closed on missing context (`session_key_required`), mismatched `session_key` (`session_mismatch`), mismatched `route_id` (`route_mismatch`), or expired rows (`expired`).
  - `waltz_bind` (`waltz/hermes_adapter/tools.py`: `_check_bind_authorization_and_session`) checks `ctx.in_delegated_child()` and fails closed with `DELEGATED_CHILD_FORBIDDEN` so delegated wake subagents cannot re-bind routes (see [005 — Unreachable Channel Warnings & Clean Route Re-binding](005-unreachable-channel-and-rebind.md)).
  - The Settings UI does not accept manual `session_key` edits; re-binding happens only from the target chat via `waltz_bind`.
- **Scope Boundary**:
  - Management tools (`waltz_status`, `waltz_configure`, `waltz_followup`, `waltz_wake_now`) operate at the profile level without per-route `HERMES_SESSION_KEY` ownership checks.

### T5. Multi-Profile Isolation & Host Runtime Boundary

See [003 — Multi-Profile Isolation](003-multi-profile-isolation.md) for the full multi-profile invariants.

- **Hard Controls**:
  - **No process-wide env mutation**: `waltz/hermes_adapter/profile_scope.py` binds each tick, connector call, MCP call, plugin call, and triage run via task/context-local `bind_profile_scope` (`hermes_constants` override plus `agent.secret_scope` / `tui_gateway.launch_profile_policy`). Missing credentials in a secondary profile fail closed rather than falling back to the launch profile.
  - **Storage ownership & symlink-escape checks**: `waltz/hermes_adapter/db_path.py` resolves `waltz.db` through Hermes's public `plugins.plugin_storage.plugin_data_dir("hermes-waltz")`, and `_ContextGuardMixin._validate_storage_ownership` (`waltz/hermes_adapter/context_guard.py`) verifies canonical containment under `<owner_home>/plugin-data` before opening or migrating SQLite.
  - **Subprocess env allowlist & profile pinning**: `build_subprocess_env` constructs a minimal allowlisted environment for `full` triage and `hermes sessions delete`, strips `_BLOCKED_LAUNCH_CREDENTIAL_NAMES` and `_BLOCKED_LAUNCH_CREDENTIAL_PREFIXES`, and pins `-p <profile>` via `resolve_cli_profile_args`.
  - **Declared capabilities & gateway opt-in**: `plugin.yaml` declares `llm.model_override` and `llm.provider_override`. Proactive delivery (`waltz/hermes_adapter/delivery_port.py`) calls `ctx.inject_message`, which requires explicit operator opt-in (`plugins.entries.hermes-waltz.allow_gateway_injection: true`).
- **Residual Risk & Planned Migration**:
  - Connector polling still uses the private `tools.connectors.dispatch.dispatch_connector_call` import and requires `plugins.isolation: in_process`. See [Upstream Issue Candidates](../upstream-issue-candidates.md) for the planned migration to `ctx.call_connector`, public `ctx.session_key()`, and `plugins.isolation: host`.

### T6. Resource & Cost Exhaustion (Token / API DoS)

- **Hard Controls**:
  - **Concurrency & locking**: Non-blocking per-route single-flight lock (`WaltzKernel._get_route_lock`, returning `SKIPPED_LOCKED` on overlap) and bounded per-tick parallelism (`max_concurrent_routes`: `1`-`16`, default `4`).
  - **Polling & refetch caps**: `max_results` (`1`-`100`), pagination caps (`max_pages=5`, `max_total_items=50` on built-in connector sources), and vanished-item refetch cap (`max_refetch_per_poll`: `1`-`50`, default `10`, falling back to synthetic `vanished` on bursts).
  - **Payload & LLM budget caps**: Preset-bounded snippet cap (`triage_context_detail`: `low`=200 / `medium`=400 [default `MAX_SNIPPET_LENGTH = 400`] / `high`=800 chars), priority-packed `<reference_context>` cap (`1500`/`3000`/`6000` chars), profile-scoped `light`-mode memory limits from `config.yaml` (`USER.md` default `1375`, `MEMORY.md` default `2200`, clamped at `50000`), dynamically scaled Light-mode `max_tokens` (`1024`-`2048`), and `triage_timeout_sec` (`10`-`1800`s).
  - **Deduplication & retry bounds**: Stable-field `snapshot_hash` deduplication (zero LLM calls when unchanged), local-timezone `quiet_hours`, and bounded exponential-backoff outbox retries (`OUTBOX_INITIAL_BACKOFF_SEC = 60`, `OUTBOX_MAX_BACKOFF_SEC = 1800`, `OUTBOX_MAX_ATTEMPTS = 8`, `OUTBOX_DEFAULT_TTL_SEC = 21600` [6h]).
- **Residual Risk**:
  - A sustained flood of unique external items can still trigger one triage run per `poll_interval_sec`. Cost impact is higher in `full` mode than `light` mode; tune `poll_interval_sec`, stay on `light` mode, or set a lower-cost `triage_model`.

### T7. Local Data at Rest, Logging, Retention & Dashboard API Surface

- **Data at Rest**:
  - `waltz.db` stores normalized metadata/snippets, `triage_results`, `outbox.payload_data`, and `runs.trace_json` (`payload_preview` capped at `_MAX_PAYLOAD_PREVIEW_CHARS = 600` in `waltz/kernel/outbox_drain.py`) in plaintext SQLite under `<owner_home>/plugin-data/hermes-waltz/waltz.db`. Protection relies on host OS filesystem permissions; never commit runtime databases to version control.
- **Retention Pruning**:
  - `retention_days` (default `30`; `0` disables pruning) prunes aged `runs`, `triage_results`, and terminal `outbox` rows at most once per `_PRUNE_INTERVAL_SEC = 3600.0`s (`waltz/hermes_adapter/scheduler_runner.py`).
- **Ephemeral `full` Triage Sessions & Scoped Tokens**:
  - Each triage run generates a random `triage_token` (`<route_id>:<16-hex>`) scoping `waltz_record_triage` writes.
  - In `full` mode, `HermesTriageFilter._cleanup_ephemeral_session` runs a best-effort `hermes [-p <profile>] sessions delete --yes <session_id>` (15s timeout) in a `finally` block using the same allowlisted `child_env`.
- **Error & Log Sanitization**:
  - `sanitize_error_detail()` (`waltz/hermes_adapter/redaction.py`) collapses whitespace, redacts `Bearer`, `sk-`, `AIza`, `gh[pous]_`, `github_pat_`, and `xox[baprs]-` token patterns to `[REDACTED]`, and caps error strings at 300 characters across triage, MCP, and plugin adapters.
- **Dashboard API Surface**:
  - `dashboard/plugin_api.py` mounts `/api/plugins/hermes-waltz/*` (read/write route settings, manual wake, timer CRUD, run traces, and skill viewer) with **no plugin-level authentication**. It resolves `waltz.db` through `resolve_active_db_path()` and inherits the host Hermes Gateway Webapp's network binding and authentication controls.

---

## 4. Failure Mode Semantics (Fail-Closed vs. Fail-Safe)

| Boundary / Operation | Semantics | Behavior on Failure |
| --- | --- | --- |
| `waltz_get_wake_payload` ownership & expiry (`render_outbox_payload`) | **Fail-Closed** | Rejects missing `HERMES_SESSION_KEY`, mismatched `session_key`/`route_id`, or `expired` rows; never returns payload content on ambiguity. |
| `waltz_bind` & `waltz_configure` full-triage guard (`_is_full_triage_active`) | **Fail-Closed** | Rejects calls when `WALTZ_FULL_TRIAGE_ACTIVE` is active in the subprocess environment with `FULL_TRIAGE_FORBIDDEN`. |
| `waltz_bind` delegated-child guard (`_check_bind_authorization_and_session`) | **Fail-Closed** | Rejects calls from delegated subagents with `DELEGATED_CHILD_FORBIDDEN`. |
| Read-only tool validation (`connector_port.py`, `tool_policy.py`, `mcp_port.py`, `plugin_port.py`) | **Fail-Closed** | Blocks non-allowlisted built-in tools, unsafe verbs, core tools, reserved prefixes, and truncated MCP payloads (`POLICY_DENIED`, `WRITE_TOOL_BLOCKED`, `TRUNCATED_RESPONSE`). |
| Profile & storage ownership (`profile_scope.py`, `context_guard.py`, `db_path.py`) | **Fail-Closed** | Rejects symlink escapes, cross-profile paths, conflicting `owner_home`, and missing launch-policy helpers before touching storage or dispatching tools. |
| Triage execution failure / timeout / invalid schema (`HermesTriageFilter`, `WaltzKernel`) | **Fail-Safe** | Records `TRIAGE_ERROR` and leaves changed items uncommitted for retry on the next poll. **Caveat**: non-idempotent side effects already executed by `full` triage before timeout cannot be rolled back. |
| Ephemeral `full` triage session deletion (`_cleanup_ephemeral_session`) | **Best-Effort** | Logs a sanitized warning if deletion fails or times out; does not fail or roll back the triage decision. |
| Gateway wake delivery (`HermesDeliveryAdapter.deliver`) | **Fail-Safe (with caveat)** | On synchronous `False` or exception, outbox stays `pending` for bounded backoff retry (up to 8 attempts / 6h TTL), commits `reported_hash`/timers only after `accepted == True`, and tracks per-route delivery health (`DELIVERY_UNREACHABLE_FAILURE_THRESHOLD = 3`). **Caveat**: Hermes's `ctx.inject_message` can return `True` for deleted/unknown `session_key`s or async platform egress errors and drop the wake asynchronously (see [Upstream Issue Candidate #7](../upstream-issue-candidates.md)). |

---

## 5. Operator Hardening Checklist

1. **Start in `light` triage mode**: Verify signal-to-noise ratio, source queries, and quiet hours in read-only `light` mode before enabling `full` mode.
2. **Bind to private, operator-only channels**: Use DMs or private single-user channels for personal routes.
3. **Keep `auto_actions` narrow and reversible**: Scope each rule to specific `sources` and keep high-risk actions gated by Hermes approval prompts.
4. **Scope `mcp_allowlist` tightly**: Allowlist only the specific MCP servers you intend to poll, and review custom tool names before saving.
5. **Write explicit `triage_instructions` for `full` mode**: State which idempotent housekeeping actions are permitted and which actions are forbidden.
6. **Protect the Gateway Webapp and `$HERMES_HOME`**: Bind the Gateway Webapp to loopback (`127.0.0.1`) or an authenticated private network, and restrict OS file permissions on `$HERMES_HOME` and `waltz.db`.
7. **Tune `retention_days` and cost bounds**: Keep `retention_days` as short as needed for trace debugging, and consider a lower-cost `triage_model` or longer `poll_interval_sec` for busy inboxes.

---

## 6. Known Gaps & Hardening Backlog

These hardening items remain open on `master`:

1. **Upstream Hermes capability & isolation migration**: Migrate off `plugins.isolation: in_process` and private connector dispatch once upstream Hermes ships capability-gated `ctx.call_connector`, public `ctx.session_key()`, declarative gateway injection consent, and fail-closed `ctx.inject_message` validation (see [Upstream Issue Candidates](../upstream-issue-candidates.md)).
