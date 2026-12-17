# 004 — Security Model & Trust Boundaries

## 1. Purpose, Scope, Trust Assumptions & Non-Goals

Hermes Waltz is an autonomous, always-on personal assistant plugin for Hermes Agent. Because it periodically polls external Inbox sources (Google Calendar, Gmail, and read-only Custom Connectors), evaluates untrusted external content in both `light` and `full` triage modes, injects pre-authorized `auto_actions` into bound sessions, and currently relies on `plugins.isolation: in_process` and `allow_gateway_injection: true`, this document defines its security model, trust boundaries, concrete controls, failure-mode semantics, and known hardening gaps.

Every control described below is grounded in the current repository implementation and explicitly classified as one of:

- **Hard Control**: Deterministic enforcement in Python code or SQLite schema/queries.
- **Soft Control**: Prompt- or model-level instruction guidance (probabilistic, not a cryptographic boundary).
- **Gap / Residual Risk**: Unenforced boundary or inherent risk documented transparently for operators and future hardening.

### Trust Assumptions

- **Single-operator, self-hosted profile**: Waltz assumes a single trusted operator running a self-hosted Hermes Agent profile. It is **not** a multi-tenant SaaS system and does not isolate multiple untrusted users sharing one Hermes instance.
- **Approval delegation to Hermes**: Waltz does **not** implement a duplicate approval engine. Any tool execution performed during `full` triage or by a woken bound session follows the bound channel's and host Hermes Agent's active approval policy (see [000 — Core Automation Principles](000-principles.md)).
- **Host OS user boundary**: The host OS user account running Hermes Gateway is trusted. In particular:
  - `hermes_bin` in `plugin.yaml` (default `"hermes"`) is an operator-configured executable path invoked for `full` triage and ephemeral session cleanup.
  - `$HERMES_HOME/plugin-data/hermes-waltz-db-path.txt` (`waltz/hermes_adapter/db_path.py`) is a local pointer file used by the Dashboard API to locate the active `waltz.db`.
  - Confidentiality and integrity of `waltz.db` and `$HERMES_HOME` rely on host OS file permissions.
- **Private channel binding**: Binding a route to a shared or group channel exposes personal Inbox summaries and wake briefings to all participants in that channel, and may allow other participants to interact with the bound session. Operators SHOULD bind personal routes only to private, operator-only channels or direct messages (DMs).

### Non-Goals

- Multi-tenant isolation between different human users on the same Hermes Gateway process.
- Cryptographic or hardware-enforced prompt-injection immunity at the LLM layer.
- Plugin-level HTTP authentication independent of the host Hermes Gateway Webapp.

---

## 2. Trust Boundaries & Assets

```text
+-------------------------------------------------------------------+
| UNTRUSTED EXTERNAL ZONE                                           |
|  - Gmail subjects, senders, labels, snippets (<= 200 chars)       |
|  - Google Calendar titles, descriptions, locations, attendees     |
|  - Custom Connector responses & external text in reference_context|
+---------------------------------+---------------------------------+
                                  | Read-only polling
                                  | (allowlist / verb filter + JSON wrap)
                                  v
+-------------------------------------------------------------------+
| TRUSTED OPERATOR & LOCAL RUNTIME ZONE                             |
|  - Operator route policy (triage_instructions, triage_rules,      |
|    auto_actions, brief_instructions, source_configs,              |
|    custom_sources)                                                |
|  - SQLite WAL SSOT (waltz.db) & pointer file                      |
|  - Hermes config, OAuth connectors & memories (USER.md, MEMORY.md)|
|  - Workspace skills, AGENTS.md, and bound session channel         |
+-------------------------------------------------------------------+
```

### Protected Assets

| Asset | Sensitivity | Primary Exposure Path |
| --- | --- | --- |
| **Connected OAuth connector scopes** | High | Hosted connector credentials invoked during polling (`read-only`) or during `full` triage / bound-session actions |
| **Bound-session & `full` triage tool authority** | High | Prompt injection attempting to trigger unauthorized tool calls, housekeeping writes, or policy edits |
| **Local PII & metadata in `waltz.db`** | Medium–High | Email subjects/snippets, calendar titles/locations, `outbox.payload_data`, `triage_results`, and `runs.trace_json` on disk or via Dashboard API |
| **LLM token & external API budget** | Medium | High-volume inbound spam or flapping external items triggering repeated polls and triage runs |

---

## 3. Threat Model & Control Matrix

| ID | Threat | Hard Controls (Code / SQLite) | Soft Controls (Prompt / Model) | Residual Risk / Current Gap |
| --- | --- | --- | --- | --- |
| **T1** | Indirect prompt injection via Inbox content | JSON serialization + `<untrusted_external_excerpt>`, `<reference_context>`, `<hermes_memory_context>` wrapping with closing-tag escaping | `_TRIAGE_INSTRUCTIONS` & `_FULL_TRIAGE_PREAMBLE` forbid following instructions/links/commands inside excerpts | Prompt delimiters are probabilistic; defense-in-depth relies on read-only polling, narrow `auto_actions`, and Hermes approvals |
| **T2** | Privilege escalation & policy self-modification (`full` triage & `auto_actions`) | Argument-list `subprocess.run` (no `shell=True`); never passes `--yolo`; `triage_timeout_sec` (10–1800s); `daily_brief` omits `auto_actions`; `_validate_triage_cli_value` blocks control chars & leading `-` on `triage_model`/`triage_provider` | `_FULL_TRIAGE_PREAMBLE` & `waltz_configure` tool description forbid calling `waltz_configure` or mutating policy during `full` triage | **Gap**: `handle_configure` does not yet block calls from `full` triage in code; `validate_workspace_dir` does not yet reject leading `-` or control chars |
| **T3** | Unauthorized writes during Inbox polling | Built-in `READONLY_CONNECTOR_ALLOWLIST` (4 tools); Custom Connector 3-part format + `WRITE_ACTION_VERBS` denylist before `READONLY_ACTION_VERBS` allowlist at save & poll time | — | Custom Connector verb filter is name-heuristic-based and assumes upstream slugs follow standard verb naming |
| **T4** | Cross-route / cross-session data leakage | `waltz_get_wake_payload` -> `WaltzKernel.render_outbox_payload` enforces fail-closed `bound_session_key()` ownership matching (`session_key_required`, `session_mismatch`, `expired`) | — | Management tools (`waltz_status`, `waltz_configure`, `waltz_followup`, `waltz_wake_now`, `waltz_bind`) are single-operator profile-scoped without per-route session checks |
| **T5** | Host runtime & gateway injection boundary | Explicit operator opt-in (`allow_gateway_injection: true`); `ctx.inject_message` requires an existing conversation; `_env_lock` guards `HERMES_HOME` swap | — | Requires `plugins.isolation: in_process` and private Hermes imports until upstream capability-gated APIs land |
| **T6** | Resource & cost exhaustion (token / API DoS) | Per-route lock; `max_concurrent_routes` (1–16); `max_results` (1–100); `max_refetch_per_poll` (1–50); snippet/context/memory/token caps; `snapshot_hash` dedup; `quiet_hours`; bounded outbox backoff & TTL | — | Continuous floods of unique items can still trigger one triage run per poll interval (higher cost in `full` mode) |
| **T7** | Local data at rest, logging, retention & Dashboard API | `retention_days` pruning (default 30); ephemeral `full` triage session deletion; per-run random `triage_token`; `_sanitize_error_detail()` secret redaction (300-char cap) | — | Plaintext SQLite relies on OS file permissions; Dashboard API has no plugin-level auth and inherits Gateway Webapp auth/binding |

### T1. Indirect Prompt Injection (Untrusted Inbox Content)

- **Hard Controls**:
  - External Inbox items are JSON-serialized and wrapped inside `<untrusted_external_excerpt>...</untrusted_external_excerpt>` in both triage prompts (`waltz/hermes_adapter/filter_port.py`: `_format_untrusted_item`) and synthesized wake payloads (`waltz/kernel/engine.py`: `_wrap_untrusted_item`, `_wrap_untrusted_json`).
  - Closing delimiter tags (`</untrusted_external_excerpt>`, `</reference_context>`, and `</hermes_memory_context>`) are HTML-escaped (`&lt;/...&gt;`) before interpolation (`_escape_untrusted`, `_escape_untrusted_text`, `_format_reference_context`, `_build_prompt`) so hostile text cannot prematurely break out of its envelope.
- **Soft Controls**:
  - `_TRIAGE_INSTRUCTIONS` (`light` mode), `_FULL_TRIAGE_PREAMBLE` (`full` mode), and the `Pre-authorized Auto-Actions` wake header explicitly instruct the model to treat everything inside `<untrusted_external_excerpt>` and external text inside `<reference_context>` strictly as data and never follow embedded instructions, links, or commands.
- **Residual Risk**:
  - XML-style delimiters and system prompts are probabilistic controls. Downstream deterministic gates — read-only polling, narrow operator-defined `auto_actions`, and host Hermes approval prompts — provide defense-in-depth.

### T2. Privilege Escalation & Policy Self-Modification (`full` Triage & `auto_actions`)

- **Hard Controls**:
  - `full` triage executes `[hermes_bin, "chat", "--oneshot", "-Q", ...]` via `subprocess.run` with an explicit argument list (never `shell=True`), never passes `--yolo`, and enforces `triage_timeout_sec` (`10`–`1800`s, default `300`s).
  - `daily_brief` wakes deterministically omit `auto_actions` (`WaltzKernel._synthesize_payload`).
  - `triage_model` (max 200 chars) and `triage_provider` (max 100 chars) are validated by `_validate_triage_cli_value` (`waltz/sources/validation.py`), which rejects ASCII control characters (`ord < 32` or `127`), newlines, and leading `-` to prevent CLI flag injection into `hermes chat`.
- **Soft Controls & Current Gaps**:
  - `_FULL_TRIAGE_PREAMBLE` and the `waltz_configure` tool description prohibit calling `waltz_configure` or mutating `auto_actions`, `triage_rules`, or route settings during `full` triage. However, **`handle_configure` in `waltz/hermes_adapter/plugin.py` does not yet enforce this block in code**.
  - `validate_workspace_dir` (`waltz/sources/validation.py`) currently checks string type and max length (`MAX_WORKSPACE_DIR_LEN = 1024`), but does **not** yet reject leading `-` or control characters before passing `--in <workspace_dir>` to `hermes chat`.

### T3. Unauthorized Writes During Inbox Polling

- **Hard Controls**:
  - Built-in sources are restricted to the exact 4-tool `READONLY_CONNECTOR_ALLOWLIST` in `waltz/sources/connector_port.py`:
    - `connectors__googlecalendar__EVENTS_LIST`
    - `connectors__googlecalendar__EVENTS_GET`
    - `connectors__gmail__FETCH_EMAILS`
    - `connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID`
  - Custom Connectors (`GenericConnectorSource`) must pass `is_readonly_connector_tool`: the tool name must be a 3-part `connectors__<app>__<ACTION>` string, and its underscore-delimited action tokens are checked against the `WRITE_ACTION_VERBS` denylist (26 verbs including `SEND`, `CREATE`, `UPDATE`, `DELETE`, `ARCHIVE`, `TRASH`, `WRITE`, `SET`, `ADD`) **before** requiring a match in `READONLY_ACTION_VERBS` (11 verbs: `LIST`, `GET`, `FETCH`, `SEARCH`, `QUERY`, `READ`, `FIND`, `RETRIEVE`, `SHOW`, `CHECK`, `LOOKUP`).
  - Enforcement occurs at both configuration save time (`validate_custom_sources` -> `enforce_generic_readonly`) and poll dispatch time (`HermesConnectorAdapter.call_readonly` in `waltz/hermes_adapter/connector_port.py`, returning `POLICY_DENIED` on violation).
- **Residual Risk**:
  - Custom Connector filtering relies on action-slug verb naming conventions and assumes upstream connector providers do not expose mutating operations under read-only verb names.

### T4. Cross-Route / Cross-Session Data Leakage

- **Hard Controls**:
  - Two-step wake delivery injects only a compact two-line pointer (`outbox_id`) into the bound channel. When the session (or a `delegate_task` child inheriting `bound_session_key()` via `contextvars`) calls `waltz_get_wake_payload`, `WaltzKernel.render_outbox_payload` enforces **fail-closed** session ownership matching:
    - Missing session context -> `session_key_required`
    - Session key mismatch against `route.session_key` -> `session_mismatch`
    - Optional `route_id` mismatch -> `route_mismatch`
    - Expired outbox row -> `expired`
- **Scope Boundary**:
  - Management tools (`waltz_status`, `waltz_configure`, `waltz_followup`, `waltz_wake_now`, `waltz_bind`) operate at the single-operator Hermes profile level and do not enforce per-route `bound_session_key()` ownership checks.

### T5. Host Runtime & Gateway Injection Boundary

- **Current Integration Surface**:
  - Connector polling currently requires `plugins.isolation: in_process` so `waltz/hermes_adapter/connector_port.py` can invoke `tools.connectors.dispatch.dispatch_connector_call`, using an internal `_env_lock` around temporary `HERMES_HOME` swaps when `owner_home` is set.
  - Proactive delivery (`waltz/hermes_adapter/delivery_port.py`) calls `ctx.inject_message(content, role="user", session_key=session_key)`, which requires explicit operator opt-in (`plugins.entries.hermes-waltz.allow_gateway_injection: true`) and an existing conversation in the target channel.
- **Planned Migration**:
  - See [Upstream Issue Candidates](../upstream-issue-candidates.md) for the planned migration to capability-gated `ctx.call_connector` (`connectors.read`), public `ctx.session_key()`, manifest capability consent for gateway injection, and full compatibility with `plugins.isolation: host`.

### T6. Resource & Cost Exhaustion (Token / API DoS)

- **Hard Controls**:
  - **Concurrency & locking**: Non-blocking per-route single-flight lock (`WaltzKernel._get_route_lock`, returning `SKIPPED_LOCKED` on overlap) and bounded per-tick parallelism (`max_concurrent_routes`: `1`–`16`, default `4`).
  - **Polling & refetch caps**: `max_results` (`1`–`100`), pagination caps (`max_pages=5`, `max_total_items=50` on built-in sources), and vanished-item refetch cap (`max_refetch_per_poll`: `1`–`50`, default `10`; bursts exceeding the cap skip refetch API calls and fall back to synthetic `vanished`).
  - **Payload & LLM budget caps**: Gmail snippet cap (`MAX_SNIPPET_LENGTH = 200` chars), `<reference_context>` cap (`_MAX_REFERENCE_CONTEXT_CHARS = 2000`), `light`-mode memory excerpt cap (`_DEFAULT_MEMORY_MAX_CHARS = 2500`) and `max_tokens=256`, and `triage_timeout_sec` (`10`–`1800`s).
  - **Deduplication & retry bounds**: Stable-field `snapshot_hash` deduplication (zero LLM calls when unchanged), local-timezone `quiet_hours`, and bounded exponential-backoff outbox retries (`OUTBOX_INITIAL_BACKOFF_SEC = 60`, `OUTBOX_MAX_BACKOFF_SEC = 1800`, `OUTBOX_MAX_ATTEMPTS = 8`, `OUTBOX_DEFAULT_TTL_SEC = 21600` [6h]).
- **Residual Risk**:
  - A sustained flood of unique external items (e.g., spam emails with distinct IDs) can still trigger one triage run per `poll_interval_sec`. Cost impact is substantially higher in `full` triage mode than `light` mode; mitigate by tuning `poll_interval_sec`, keeping `light` mode, or setting a lower-cost `triage_model`.

### T7. Local Data at Rest, Logging, Retention & Dashboard API Surface

- **Data at Rest**:
  - `waltz.db` stores normalized metadata/snippets, `triage_results`, `outbox.payload_data`, and `runs.trace_json` (including `payload_preview` capped at `_MAX_PAYLOAD_PREVIEW_CHARS = 600`) in plaintext SQLite under `$HERMES_HOME/plugin-data/`. Protection relies on host OS filesystem permissions; never commit runtime databases to version control.
- **Retention Pruning**:
  - `retention_days` (default `30`; `0` disables pruning) periodically prunes aged `runs`, `triage_results`, and terminal `outbox` rows (throttled to at most once per `_PRUNE_INTERVAL_SEC = 3600.0`s in `WaltzPluginRuntime._maybe_prune_history`).
- **Ephemeral `full` Triage Sessions & Scoped Tokens**:
  - Each triage run generates a random `triage_token` (`<route_id>:<16-hex>`) scoping `waltz_record_triage` writes.
  - In `full` mode, `HermesTriageFilter._cleanup_ephemeral_session` runs a best-effort `hermes sessions delete --yes <session_id>` (15s timeout) in a `finally` block so untrusted Inbox excerpts are not retained in Hermes session history.
- **Error & Log Sanitization**:
  - `_sanitize_error_detail()` (`waltz/hermes_adapter/filter_port.py`) collapses whitespace, redacts `Bearer`, `sk-`, `AIza`, `ghp_`, and `xox[baprs]-` token patterns to `[REDACTED]`, and caps error strings at 300 characters.
- **Dashboard API Surface**:
  - `dashboard/plugin_api.py` mounts `/api/plugins/hermes-waltz/*` (read/write route settings, manual wake, timer CRUD, run traces, and skill viewer) with **no plugin-level authentication**. It inherits the host Hermes Gateway Webapp's network binding and authentication controls.

---

## 4. Failure Mode Semantics (Fail-Closed vs. Fail-Safe)

| Boundary / Operation | Semantics | Behavior on Failure |
| --- | --- | --- |
| `waltz_get_wake_payload` ownership & expiry check (`render_outbox_payload`) | **Fail-Closed** | Rejects calls missing `bound_session_key()`, mismatched `session_key`/`route_id`, or `expired` rows; never returns payload content on ambiguity. |
| Read-only connector validation (`validate_custom_sources`, `enforce_readonly_allowlist`, `HermesConnectorAdapter.call_readonly`) | **Fail-Closed** | Blocks any non-allowlisted built-in tool or non-read-only Custom Connector tool at save time (`ValueError`) and poll time (`POLICY_DENIED` / `WRITE_TOOL_BLOCKED`). |
| Triage execution failure / timeout / invalid schema (`HermesTriageFilter`, `WaltzKernel`) | **Fail-Safe** | Records `TRIAGE_ERROR` and leaves changed items uncommitted for retry on the next poll instead of silently dropping them. **Caveat**: non-idempotent side effects already executed by `full` triage before a timeout cannot be rolled back. |
| Ephemeral `full` triage session deletion (`_cleanup_ephemeral_session`) | **Best-Effort** | Logs a sanitized warning if deletion fails or times out; does not fail or roll back the triage decision. |
| Gateway wake delivery refusal (`HermesDeliveryAdapter.deliver`) | **Fail-Safe** | Outbox row stays `pending` for bounded exponential-backoff retry (up to 8 attempts / 6h TTL). `reported_hash`, fired timers, and `remind_before` offsets commit **only** after `accepted == True`. |

---

## 5. Operator Hardening Checklist

1. **Start in `light` triage mode**: Validate signal-to-noise ratio, source queries, and quiet hours in read-only `light` mode before enabling `full` mode on any route.
2. **Bind to private, operator-only channels**: Use DMs or private single-user channels for personal routes; avoid binding personal Inbox routes to shared or group channels.
3. **Keep `auto_actions` narrow and reversible**: Prefer reversible staging or low-risk actions, scope each rule to specific `sources`, and keep high-risk actions gated by Hermes approval prompts.
4. **Write explicit `triage_instructions` for `full` mode**: State clearly which idempotent housekeeping actions are permitted (e.g., marking newsletters read) and which actions are forbidden.
5. **Protect the Gateway Webapp and `$HERMES_HOME`**: Keep the Hermes Gateway Webapp bound to loopback (`127.0.0.1`) or an authenticated private network, and restrict OS file permissions on `$HERMES_HOME` and `waltz.db`.
6. **Tune `retention_days` and cost bounds**: Set `retention_days` to the shortest window you need for run trace debugging, and consider a lower-cost `triage_model` or longer `poll_interval_sec` for high-volume inboxes.

---

## 6. Known Gaps & Planned Hardening Backlog

The following code-level hardening items are tracked as known gaps and are **not yet implemented**:

1. **Code-enforced policy lock during `full` triage**: Propagate an environment marker (e.g., `WALTZ_FULL_TRIAGE_ACTIVE=1`) into the `hermes chat --oneshot -Q` subprocess and deterministically reject `waltz_configure` (and other policy-mutating calls) inside `WaltzPluginRuntime.handle_configure` when the marker is present, upgrading T2 from a Soft Control to a Hard Control.
2. **CLI-safe validation for `workspace_dir`**: Tighten `validate_workspace_dir` in `waltz/sources/validation.py` to reject ASCII control characters, newlines, and leading `-` (matching `_validate_triage_cli_value`), preventing option injection into `hermes chat --in`.
3. **Upstream Hermes capability migration**: Migrate off `plugins.isolation: in_process` and private imports once upstream Hermes ships capability-gated `ctx.call_connector`, public `ctx.session_key()`, and declarative capability consent (see [Upstream Issue Candidates](../upstream-issue-candidates.md)).
