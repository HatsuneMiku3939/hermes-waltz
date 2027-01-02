# Acceptance Criteria & Test Layer Map

> **Scope reminder:** Record only core behavioral invariants (data integrity, attention safety, security/isolation, and cross-boundary protocols). Omit minor UI copy, formatting permutations, and exhaustive boundary-value cases. Assign every AC to one cheapest test layer (`L1`, `L2`, or `L3`). See [Design 010 — Test Strategy, Pyramid, and Lightweight AC Mapping](../design/010-test-strategy.md) and [Product Requirements](../prd/README.md).

## Layer Legend

- **L1 (Unit & Kernel):** Offline Python + SQLite + `FakeClock` (`tests/waltz/`, `tests/dashboard/`, static CI checks)
- **L2 (Adapter & Host Contract):** Pinned Hermes isolated contract tests (`compat/test_01` to `test_06`)
- **L3 (E2E Fake LLM):** Multi-boundary Fake Connector + Real Waltz + Real Hermes Agent + Loopback Fake LLM + Recording Channel (`compat/` E2E suite)

---

## 1. Route Binding & Delivery Health (`BIND`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `BIND-AC-001` | `BIND-001` | `waltz_bind` binds a route to the calling session key, stores route configuration in SQLite `routes`, and isolates state and sessions across routes. | L1 | `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/kernel/store/test_routes.py`, `tests/waltz/kernel/test_engine.py` |
| `BIND-AC-002` | `BIND-001` | `ctx.inject_message` accepts bound human-established sessions in FIFO order and drops/rejects unestablished sessions or disabled injection. | L2 | `compat/test_03_gateway_injection.py`, `compat/test_01_plugin_lifecycle.py` |
| `BIND-AC-003` | `BIND-002` | Three consecutive delivery failures or one expired outbox sets `delivery_health.warning = true`; `waltz_bind(must_exist=true)` fails closed on unknown routes, preserves existing settings/`seeded_at`/events/timers on lossless re-bind (keeping `session_key` read-only in Webapp/API), sets `awaiting_verification = true`, and clears the warning after the next successful delivery. | L1 | `tests/waltz/kernel/store/test_delivery_health.py`, `tests/waltz/hermes_adapter/test_rebind.py` |

## 2. Inbox Sources, Deduplication & Vanished Refetch (`SRC`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `SRC-AC-001` | `SRC-001` | Initial `waltz_bind(seed=True)` persists visible items in `inbox_events` without waking, and unseen items with `timestamp < route.seeded_at` are absorbed silently (`historical_absorbed`) without falsely absorbing date-only all-day items. | L1 | `tests/waltz/kernel/test_ingestion.py`, `tests/waltz/kernel/test_engine.py`, `tests/waltz/kernel/test_schedule.py` |
| `SRC-AC-002` | `SRC-002` | One failing source records a redacted entry in `source_errors` without blocking sibling sources in the same poll cycle. | L1 | `tests/waltz/kernel/test_ingestion.py`, `tests/waltz/hermes_adapter/test_redaction.py` |
| `SRC-AC-003` | `SRC-003` | On healthy, non-truncated polls with `track_vanished` enabled (unsupported on custom sources), items with `in_latest_poll = 1` that disappear trigger bounded batch refetch (`max_refetch_per_poll`): `404`/`410` maps to `deleted`, cap overflow or `429`/`5xx` falls back once to `vanished` (`in_latest_poll = 0`), non-404 refetch updates apply cleanly, and unhealthy or truncated polls skip vanished detection. | L1 | `tests/waltz/kernel/test_ingestion.py`, `tests/waltz/sources/test_googlecalendar.py`, `tests/waltz/sources/validation/test_source_configs.py` |
| `SRC-AC-004` | `SRC-003` | Removing an item in the Fake Connector and returning `404` or `429` on refetch processes `deleted` or `vanished` once across real connector dispatch, kernel, triage, and real Hermes Agent delivery, then returns to `SILENT` on the next poll without looping. | L3 | `compat/test_07_e2e_fake_llm.py` |
| `SRC-AC-005` | `SRC-004` | Built-in connectors (`googlecalendar`, `gmail`, `googletasks`, `linear`, `notion`) pass `enforce_readonly_allowlist()` before every `call_readonly` dispatch, enforce bounded pagination with `last_poll_truncated` on cap/duplicate-cursor/later-page error, hash only stable fields in `snapshot_hash`, and cap free-text snippets to the route's `triage_context_detail` preset (`200`/`400`/`800` chars, default `400`). | L1 | `tests/waltz/sources/test_connector_port.py`, `tests/waltz/sources/test_gmail.py`, `tests/waltz/sources/test_googlecalendar.py`, `tests/waltz/sources/test_googletasks.py`, `tests/waltz/sources/test_linear.py`, `tests/waltz/sources/test_notion.py` |
| `SRC-AC-006` | `SRC-004` | Real upstream Hermes `dispatch_connector_call` executes from background scheduler threads and `asyncio.to_thread` with correct wire serialization and error mapping. | L2 | `compat/test_02_connector_dispatch.py` |
| `SRC-AC-007` | `SRC-005` | Built-in and custom sources normalize ISO-8601 UTC `timestamp`, timed `due_at`/`start` vs `YYYY-MM-DD` `all_day: true` (excluded from `remind_before`), and canonical kernel `lifecycle` (`active`, `completed`, `cancelled`, `archived`, `deleted`, including `lifecycle_map`) while preserving raw display `status`. | L1 | `tests/waltz/sources/test_time_normalization.py`, `tests/waltz/sources/test_lifecycle_normalization.py`, `tests/waltz/kernel/test_lifecycle.py`, `tests/waltz/kernel/test_schedule.py` |

## 3. Triage & Source-Scoped Rules (`TRG`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `TRG-AC-001` | `TRG-001` | Both `light` (`ctx.llm.complete_structured`) and `full` (`hermes chat --oneshot -Q`, no `--yolo`, `waltz_record_triage` tool call, best-effort `hermes sessions delete --yes` cleanup) persist structured decisions (`notify`, `urgency`, `reason`, `selected_item_ids`, `remind_before`) into SQLite `triage_results` keyed by `triage_token`. | L2 | `compat/test_05_ollama_triage.py`, `tests/waltz/hermes_adapter/test_filter_port.py` |
| `TRG-AC-002` | `TRG-001` | An urgent event flows through Full Triage (`hermes chat --oneshot` calling `waltz_record_triage`), persists to `triage_results`, injects a two-step wake pointer, and reaches the Recording Channel via the bound Hermes Agent's `waltz_get_wake_payload` call. | L3 | `compat/test_07_e2e_fake_llm.py` |
| `TRG-AC-003` | `TRG-002` | When the Fake LLM returns HTTP 500, malformed JSON, or a timeout on the first attempt, Waltz records `TRIAGE_ERROR` with sanitized diagnostics and leaves changed items uncommitted; when the next poll receives a valid response, Waltz retries and delivers to the Recording Channel. | L3 | `compat/test_07_e2e_fake_llm.py` (lower-layer checks in `tests/waltz/kernel/test_triage.py`, `compat/test_05_ollama_triage.py`) |
| `TRG-AC-004` | `TRG-003` | Common `triage_instructions` plus only enabled `triage_rules` with empty `sources` or matching the wake's changed-item sources are injected into triage context; disabled rules and `daily_brief` wakes are excluded. | L1 | `tests/waltz/kernel/test_triage.py`, `tests/waltz/kernel/test_payload.py`, `tests/waltz/kernel/test_briefing.py` |
| `TRG-AC-005` | `TRG-004` | `waltz_list_inbox` (with Unicode-safe `query` search and `[SEC-001]` untrusted wrapping) and `waltz_preview_triage` validate `draft_settings` (`triage_instructions`, `triage_rules`, `auto_actions`) with `waltz_configure` parity, compose per-item `triage_context` (with `<reference_context>`), matched rules, `wake_payload_preview`, and compact `diff` over synthetic items, stored `inbox_events`, or `run_id` replays (<= 10 items), with zero LLM/subprocess calls and zero mutations to SQLite or `DeliveryPort`. | L1 | `tests/waltz/kernel/test_sandbox.py`, `tests/waltz/hermes_adapter/test_sandbox_tools.py`, `tests/waltz/hermes_adapter/test_tool_schemas.py` |
| `TRG-AC-006` | `TRG-004` | `waltz_explain_item` and `GET /routes/{route_id}/items/explain?source=...&item_id=...` assemble a chronological item timeline from `inbox_events`, `runs`, `outbox` (`outbox_id` + legacy `digest_hash` + `outbox_retry`), and `timers`—respecting `selected_item_ids`, legacy traces without `matched_triage_rules`, `<untrusted_external_excerpt>` wrapping, and zero DB mutations. | L1 | `tests/waltz/kernel/test_explain.py`, `tests/waltz/hermes_adapter/test_sandbox_tools.py`, `tests/dashboard/test_plugin_api.py`, `desktop/tests/itemExplainDrawer.test.mjs` |

## 4. Two-Step Wake Delivery, Quiet Hours & Auto-Actions (`WAKE`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `WAKE-AC-001` | `WAKE-001` | After `waltz_bind(seed=True)`, a subsequent poll through the Fake Connector and real `dispatch_connector_call` with no changes and no due timer stays `SILENT` with zero Fake LLM requests and zero Recording Channel messages. | L3 | `compat/test_07_e2e_fake_llm.py` |
| `WAKE-AC-002` | `WAKE-004` | An urgent event injected into the Fake Connector triggers Light Triage, persists a Durable Outbox entry, injects a compact two-line `outbox_id` pointer (containing no raw excerpts, `triage_instructions`, `brief_instructions`, or `auto_actions` text) via `ctx.inject_message`, causes the real Hermes Agent to call `waltz_get_wake_payload(outbox_id=...)`, and delivers the final briefing to the Recording Channel. | L3 | `compat/test_07_e2e_fake_llm.py` |
| `WAKE-AC-003` | `WAKE-003` | Enabled `auto_actions` scope to `selected_item_ids` / changed-item sources (falling back to all changed items when empty/unmatched; all-sources rules only on timer-only wakes), stay excluded when disabled or on `daily_brief`, and enforce operator-only policy immutability. | L1 | `tests/waltz/kernel/test_payload.py`, `tests/waltz/kernel/test_triage.py`, `tests/waltz/kernel/test_engine.py`, `tests/waltz/kernel/test_briefing.py`, `tests/waltz/hermes_adapter/test_filter_port.py` |
| `WAKE-AC-004` | `WAKE-005` | After an initial `ctx.inject_message` delivery failure leaves an outbox row in `status = 'pending'` with `next_retry_at` scheduled for `outbox_retry`, disabling an `auto_actions` rule and retrying excludes that revoked rule from the payload dynamically re-synthesized when the real Hermes Agent calls `waltz_get_wake_payload`. | L3 | `compat/test_07_e2e_fake_llm.py` |
| `WAKE-AC-005` | `WAKE-005` | `waltz_get_wake_payload` resolves the caller strictly from `get_session_env("HERMES_SESSION_KEY", "")` (supporting `delegate_task` child inheritance), rejects missing keys (`session_key_required`), mismatched sessions (`session_mismatch`), and expired/missing `outbox_id` values fail-closed, and performs read-only idempotent reads. | L2 | `compat/test_03_gateway_injection.py`, `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/kernel/test_payload.py` |
| `WAKE-AC-006` | `WAKE-002` | Waltz maintains no duplicate approval state machine and delegates execution approvals in tool schemas and triage/wake prompts to the bound Hermes session's approval policy (quiet waiting itself belongs to the Hermes host). | L1 | `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/hermes_adapter/test_filter_port.py` |
| `WAKE-AC-007` | `WAKE-006` | Quiet Hours evaluated in the route's local IANA timezone (including overnight windows) suppress periodic `poll` wakes while allowing `daily_brief`, due `followup` timers, and `manual` wakes. | L1 | `tests/waltz/kernel/test_scheduler.py`, `tests/waltz/kernel/test_briefing.py` |

## 5. Timers & Lead-Time Reminders (`TMR`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `TMR-AC-001` | `TMR-001` | `remind_before` offsets persist even when initial `notify` is `false`, exclude `all_day` and inactive-lifecycle items, promote unchanged timed items with `remind_before_triggered`/`minutes_until_start` when due, mark offsets consumed only after commit (preserving retry on delivery failure or `TRIAGE_ERROR`), and reset consumed offsets when `snapshot_hash` changes. | L1 | `tests/waltz/kernel/test_ingestion.py`, `tests/waltz/kernel/store/test_inbox.py`, `tests/waltz/kernel/test_schedule.py`, `tests/waltz/kernel/test_lifecycle.py` |
| `TMR-AC-002` | `TMR-002` | One-shot `waltz_followup` timers persist in SQLite across runtime close/reopen and fire once when due. | L2 | `compat/test_04_wake_silence_timers.py`, `tests/waltz/kernel/store/test_timers.py` |
| `TMR-AC-003` | `TMR-002` | Registering a follow-up via `waltz_followup` and triggering its due tick delivers a two-step `trigger=followup` wake pointer, invokes the real Hermes Agent's `waltz_get_wake_payload`, and lands the follow-up message in the Recording Channel. | L3 | `compat/test_07_e2e_fake_llm.py` |

## 6. Daily Brief (`BRIEF`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `BRIEF-AC-001` | `BRIEF-001` | `daily_brief` fires once per local calendar day when `daily_brief_enabled` is `true` (and stays suppressed when `false`), injects `brief_instructions`, and never injects `triage_rules` or `auto_actions`. | L1 | `tests/waltz/kernel/test_scheduler.py`, `tests/waltz/kernel/test_briefing.py`, `tests/waltz/kernel/test_payload.py`, `tests/waltz/kernel/test_triage.py` |

## 7. Settings UI, Chat Parity & Observability (`UI`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `UI-AC-001` | `UI-001`, `UI-002` | Every per-route setting editable in the Webapp (`PUT /api/plugins/hermes-waltz/routes/{route_id}`) is also editable via `waltz_configure` using the same validation rules, rejects invalid configs before mutating SQLite, and takes effect on the next scheduler tick without restarting the gateway. | L1 | `tests/dashboard/test_plugin_api.py`, `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/hermes_adapter/test_plugin.py`, `tests/waltz/sources/validation/test_route_settings.py`, `tests/waltz/sources/validation/test_source_configs.py` |
| `UI-AC-002` | `UI-003` | Paginated run history (`GET /routes/{route_id}/runs`) and Run Trace Inspector (`GET /routes/{route_id}/runs/{run_id}`) return decision, triage details, fetched item statuses, timers, source errors, and delivery preview. | L1 | `tests/dashboard/test_plugin_api.py`, `tests/waltz/kernel/store/test_runs.py`, `tests/waltz/kernel/test_engine.py` |
| `UI-AC-003` | `UI-001` | Hermes Webapp discovers the `hermes-waltz` sidebar plugin (`desktop/plugin.js`) and serves `/api/plugins/hermes-waltz/*` cleanly under an isolated gateway (API/bundle contract, excluding browser DOM rendering). | L2 | `compat/test_06_webapp_gate.py` |
| `UI-AC-004` | `UI-003` | Zero-LLM deterministic health check (`waltz_health`, `waltz_status` embedded summary, `GET /overview` & `GET /routes/{route_id}/health`, Desktop UI health pill) evaluates all 6 concrete failure checks with paused/`quiet_hours`/unseeded suppressions and delivers pointer-only one-shot transition alerts (`last_health_alert_fingerprint`) with bounded direct delivery failure escalation. | L1 | `tests/waltz/kernel/test_health.py`, `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/hermes_adapter/test_scheduler_runner.py`, `tests/dashboard/test_plugin_api.py`, `desktop/tests/routeHealthDrawer.test.mjs` |
| `UI-AC-005` | `UI-001` | UI-only route config export/import (`GET /routes/{route_id}/export`, `POST /routes/{route_id}/import/preview`, `POST /routes/{route_id}/import`; zero chat tools) enforces `schema_version == 1`, `512 KiB` body cap, strict 15-key allowlist, `apply_route_update` + read-only `tool_policy` parity, and `workspace_dir`/pinned `connector_alias` preservation while leaving `session_key` and all runtime tables intact. | L1 | `tests/waltz/sources/validation/test_backup.py`, `tests/dashboard/test_plugin_api.py`, `desktop/tests/routeBackupModal.test.mjs` |

## 8. Security, Read-Only Enforcement & Isolation (`SEC`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `SEC-AC-001` | `SEC-001` | External item content is always wrapped inside `<untrusted_external_excerpt>` (and cross-source context inside `<reference_context>`) with closing-tag breakout neutralization and prompt-injection framing. | L1 | `tests/waltz/kernel/test_payload.py`, `tests/waltz/kernel/test_triage.py`, `tests/waltz/kernel/test_briefing.py`, `tests/waltz/hermes_adapter/test_filter_port.py` |
| `SEC-AC-002` | `SEC-002` | Hosted connectors, plain MCP tools, and plugin tools enforce positive read-only verb tokens and reject write/mutation/delete verbs, high-risk core tools, and reserved prefixes (`waltz_*`, `connectors__*`, `mcp_*` on plugin sources) at config save time and before every dispatch without trusting server `readOnlyHint`. | L1 | `tests/waltz/sources/test_tool_policy.py`, `tests/waltz/sources/test_generic_mcp.py`, `tests/waltz/sources/test_generic_plugin.py`, `tests/waltz/sources/validation/test_custom_sources.py` |
| `SEC-AC-003` | `SEC-002` | Plain MCP polling enforces Hermes's per-profile `plugins.entries.<plugin_id>.mcp_allowlist` default-deny at dispatch time and revokes polling on the next tick without gateway restart when removed. | L2 | `compat/test_02_connector_dispatch.py`, `tests/waltz/hermes_adapter/test_mcp_port.py`, `tests/waltz/hermes_adapter/test_plugin.py` |
| `SEC-AC-004` | `SEC-003` | Tool dispatch and storage run inside `bind_profile_scope` without mutating `os.environ`, errors are redacted before entering `source_errors` or briefings, and `waltz/kernel/` has zero `hermes_cli`/`gateway` imports. | L1 | `tests/waltz/hermes_adapter/test_profile_scope.py`, `tests/waltz/hermes_adapter/test_redaction.py`, `.github/workflows/ci.yml` |
| `SEC-AC-005` | `SEC-003` | Plugin registration (all 11 tools), manifest validation (`hermes plugins validate` with no unexpected Catalog Rule 9 warnings outside tracked adapter seams), and multi-profile isolation pass under an isolated Hermes runtime. | L2 | `compat/test_01_plugin_lifecycle.py` |

---

## Derived L3 E2E Scenario Backlog

The seven ACs assigned to **L3** define the Fake-LLM E2E suite:

1. `WAKE-AC-001` — Baseline Seed -> Silent through Fake Connector + real `dispatch_connector_call` (zero Fake LLM calls, zero channel messages).
2. `WAKE-AC-002` — Urgent Event -> Light Triage -> Two-Step Wake -> Real Agent `waltz_get_wake_payload` -> Recording Channel.
3. `TRG-AC-002` — Urgent Event -> Full Triage (`hermes chat --oneshot` + `waltz_record_triage`) -> Two-Step Wake -> Real Agent -> Recording Channel.
4. `TRG-AC-003` — Triage Fault Recovery (Fake LLM 500 / malformed JSON / timeout -> `TRIAGE_ERROR` uncommitted -> retry delivers to Recording Channel).
5. `SRC-AC-004` — Vanished / Deleted Refetch (`404` / `429` -> one-time `deleted`/`vanished` -> `SILENT` on next poll).
6. `WAKE-AC-004` — Outbox Retry with Revoked `auto_actions` (`ctx.inject_message` failure -> `status = 'pending'` -> disable rule -> retry dynamic re-synthesis excludes rule).
7. `TMR-AC-003` — Durable Follow-Up Timer (`waltz_followup` -> due tick -> Two-Step Wake -> Real Agent -> Recording Channel).
