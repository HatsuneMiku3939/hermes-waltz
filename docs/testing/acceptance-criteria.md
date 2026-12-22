# Acceptance Criteria & Test Layer Map

> **Scope reminder:** Record only core behavioral invariants (data integrity, attention safety, security/isolation, and cross-boundary protocols). Omit minor UI copy, formatting permutations, and exhaustive boundary-value cases. Assign every AC to the cheapest test layer that can verify it. See [Design 010 — Test Strategy, Pyramid, and Lightweight AC Mapping](../design/010-test-strategy.md).

## Layer Legend

- **L1 (Unit & Kernel):** Offline Python + SQLite + `FakeClock` (`tests/waltz/`, `tests/dashboard/`)
- **L2 (Adapter & Host Contract):** Pinned Hermes isolated contract tests (`compat/test_01` to `test_06`)
- **L3 (E2E Fake LLM):** Multi-boundary Fake Connector + Real Waltz + Real Hermes Agent + Loopback Fake LLM + Recording Channel (`compat/` E2E suite)

---

## 1. Route Binding & Delivery Health (`BIND`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `BIND-AC-001` | `BIND-001` | `waltz_bind` binds a route to the calling session key and stores route configuration in SQLite `routes`. | L1 | `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/kernel/store/test_routes.py` |
| `BIND-AC-002` | `BIND-001` | `ctx.inject_message` accepts bound human-established sessions in FIFO order and rejects unestablished sessions. | L2 | `compat/test_03_gateway_injection.py` |
| `BIND-AC-003` | `BIND-002` | Three consecutive delivery failures or one expired outbox sets `delivery_health.warning = true`; lossless `waltz_bind(must_exist=true)` re-binds to a new session and clears the warning after the next successful delivery. | L1 | `tests/waltz/kernel/store/test_delivery_health.py`, `tests/waltz/hermes_adapter/test_rebind.py` |

## 2. Inbox Sources, Deduplication & Vanished Refetch (`SRC`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `SRC-AC-001` | `SRC-001` | Initial `waltz_bind(seed=True)` records existing items without waking, and unseen items older than `route.seeded_at` are absorbed silently (`historical_absorbed`). | L1 | `tests/waltz/kernel/test_ingestion.py`, `tests/waltz/kernel/test_engine.py` |
| `SRC-AC-002` | `SRC-002` | One failing source records a redacted entry in `source_errors` without blocking sibling sources in the same poll cycle. | L1 | `tests/waltz/kernel/test_ingestion.py`, `tests/waltz/hermes_adapter/test_redaction.py` |
| `SRC-AC-003` | `SRC-003` | When a poll is healthy and non-truncated, vanished items trigger bounded batch refetch (`max_refetch_per_poll`): `404`/`410` maps to `deleted`, cap overflow or `429`/`5xx` falls back once to `vanished` with `in_latest_poll = 0`, and truncated polls skip vanished detection. | L1 | `tests/waltz/kernel/test_ingestion.py`, `tests/waltz/sources/test_googlecalendar.py` |
| `SRC-AC-004` | `SRC-003` | Removing an item in the Fake Connector and returning `404` or `429` on refetch processes `deleted` or `vanished` once across real connector dispatch + kernel + triage, then returns to `SILENT` on the next poll without looping. | L3 | Planned (`compat/` Fake-LLM E2E) |
| `SRC-AC-005` | `SRC-004` | Built-in connectors (`googlecalendar`, `gmail`, `googletasks`, `linear`, `notion`) enforce `READONLY_CONNECTOR_ALLOWLIST`, bounded pagination with `last_poll_truncated`, stable-field `snapshot_hash`, and `200`-char snippet caps. | L1 | `tests/waltz/sources/test_connector_port.py`, `tests/waltz/sources/test_gmail.py`, `tests/waltz/sources/test_googlecalendar.py`, `tests/waltz/sources/test_googletasks.py`, `tests/waltz/sources/test_linear.py`, `tests/waltz/sources/test_notion.py` |
| `SRC-AC-006` | `SRC-004` | Real upstream Hermes `dispatch_connector_call` executes from background scheduler threads and `asyncio.to_thread` with correct wire serialization and error mapping. | L2 | `compat/test_02_connector_dispatch.py` |
| `SRC-AC-007` | `SRC-005` | Built-in and custom sources normalize timestamps (`timestamp`, timed `due_at`/`start` vs `all_day: true`) and canonical kernel `lifecycle` (`active`, `completed`, `cancelled`, `archived`, `deleted`) without corrupting display `status`. | L1 | `tests/waltz/sources/test_time_normalization.py`, `tests/waltz/sources/test_lifecycle_normalization.py`, `tests/waltz/kernel/test_lifecycle.py` |

## 3. Triage & Source-Scoped Rules (`TRG`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `TRG-AC-001` | `TRG-001` | Both `light` (`ctx.llm.complete_structured`) and `full` (`hermes chat --oneshot` + `waltz_record_triage` + best-effort session deletion) persist structured decisions into SQLite `triage_results` keyed by `triage_token`. | L2 | `compat/test_05_ollama_triage.py`, `tests/waltz/hermes_adapter/test_filter_port.py` |
| `TRG-AC-002` | `TRG-001` | An urgent event flows through Full Triage (`hermes chat --oneshot` calling `waltz_record_triage` with ephemeral session cleanup), persists to `triage_results`, injects a two-step wake pointer, and reaches the Recording Channel via the bound agent's `waltz_get_wake_payload` call. | L3 | Planned (`compat/` Fake-LLM E2E) |
| `TRG-AC-003` | `TRG-002` | When the Fake LLM returns HTTP 500, malformed JSON, or a timeout on the first attempt, Waltz records `TRIAGE_ERROR` and leaves changed items uncommitted; when the next poll gets a valid response, Waltz retries and delivers to the Recording Channel. | L3 | Planned (`compat/` Fake-LLM E2E) |
| `TRG-AC-004` | `TRG-003` | Only enabled `triage_rules` with empty `sources` or matching the wake's changed-item sources are injected into triage context; disabled rules and `daily_brief` wakes are excluded. | L1 | `tests/waltz/kernel/test_triage.py`, `tests/waltz/kernel/test_wake_stages.py` |

## 4. Two-Step Wake Delivery & Auto-Actions (`WAKE`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `WAKE-AC-001` | `WAKE-001` | After `waltz_bind(seed=True)`, a subsequent poll with no changes stays `SILENT` across the full stack with zero Fake LLM requests and zero Recording Channel messages. | L3 | Planned (`compat/` Fake-LLM E2E) |
| `WAKE-AC-002` | `WAKE-004` | An urgent event injected into the Fake Connector triggers Light Triage, persists a Durable Outbox entry, injects a compact two-line `outbox_id` pointer via `ctx.inject_message`, causes the real Hermes Agent to call `waltz_get_wake_payload(outbox_id=...)`, and delivers the final briefing to the Recording Channel. | L3 | Planned (`compat/` Fake-LLM E2E) |
| `WAKE-AC-003` | `WAKE-003` | `auto_actions` scope to `selected_item_ids` / changed-item sources (all-sources rules only on timer-only wakes), stay excluded on `daily_brief`, and are never mutated by Full Triage. | L1 | `tests/waltz/kernel/test_payload.py`, `tests/waltz/kernel/test_wake_stages.py` |
| `WAKE-AC-004` | `WAKE-005` | After an initial `ctx.inject_message` delivery failure leaves an outbox row in `retry_pending`, disabling an `auto_actions` rule and retrying excludes that revoked rule from the payload dynamically re-synthesized when the real Hermes Agent calls `waltz_get_wake_payload`. | L3 | Planned (`compat/` Fake-LLM E2E) |
| `WAKE-AC-005` | `WAKE-005` | `waltz_get_wake_payload` rejects missing session keys (`session_key_required`), mismatched sessions (`session_mismatch`), and expired or missing `outbox_id` values fail-closed. | L1 | `tests/waltz/hermes_adapter/test_tools.py`, `tests/waltz/kernel/test_payload.py` |
| `WAKE-AC-006` | `WAKE-002` | Waltz delegates execution approvals to the bound Hermes session's approval policy and does not re-notify or nag while an action awaits confirmation. | L1 | `tests/waltz/kernel/test_outbox_drain.py`, `tests/waltz/kernel/test_payload.py` |

## 5. Timers & Lead-Time Reminders (`TMR`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `TMR-AC-001` | `TMR-001` | `remind_before` offsets promote unchanged timed items when due, mark offsets consumed only after commit (preserving retry on `TRIAGE_ERROR` or delivery failure), and reset consumed offsets when `snapshot_hash` changes. | L1 | `tests/waltz/kernel/test_engine.py`, `tests/waltz/kernel/test_wake_stages.py`, `tests/waltz/kernel/test_schedule.py` |
| `TMR-AC-002` | `TMR-002` | One-shot `waltz_followup` timers persist in SQLite across runtime close/reopen and fire when due. | L2 | `compat/test_04_wake_silence_timers.py`, `tests/waltz/kernel/store/test_timers.py` |
| `TMR-AC-003` | `TMR-002` | Registering a follow-up via `waltz_followup` and triggering its due tick delivers a two-step wake pointer, invokes the real Hermes Agent's `waltz_get_wake_payload`, and lands the follow-up message in the Recording Channel. | L3 | Planned (`compat/` Fake-LLM E2E) |

## 6. Daily Brief & Quiet Hours (`BRIEF`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `BRIEF-AC-001` | `BRIEF-001` | Quiet Hours evaluated in the route's local IANA timezone (including overnight windows) suppress periodic `poll` wakes while allowing `daily_brief`, due `followup` timers, and `manual` wakes. | L1 | `tests/waltz/kernel/test_scheduler.py`, `tests/waltz/kernel/test_briefing.py` |
| `BRIEF-AC-002` | `BRIEF-002` | `daily_brief` fires once per local calendar day when `daily_brief_enabled` is `true`, injects `brief_instructions`, and never injects `triage_rules` or `auto_actions`. | L1 | `tests/waltz/kernel/test_briefing.py`, `tests/waltz/kernel/test_payload.py` |

## 7. Settings UI, Chat Parity & Observability (`UI`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `UI-AC-001` | `UI-001`, `UI-002` | Settings saved via `PUT /api/plugins/hermes-waltz/routes/{route_id}` or `waltz_configure` pass the same validation rules, reject invalid configs before mutating SQLite, and take effect on the next tick without restarting the gateway. | L1 | `tests/dashboard/test_plugin_api.py`, `tests/waltz/sources/validation/test_route_settings.py`, `tests/waltz/sources/validation/test_source_configs.py` |
| `UI-AC-002` | `UI-003` | Paginated run history (`GET /routes/{route_id}/runs`) and Run Trace Inspector (`GET /routes/{route_id}/runs/{run_id}`) return decision, triage details, fetched item statuses, timers, source errors, and delivery preview. | L1 | `tests/dashboard/test_plugin_api.py`, `tests/waltz/kernel/store/test_runs.py` |
| `UI-AC-003` | `UI-001` | Hermes Webapp discovers the `hermes-waltz` sidebar plugin (`desktop/plugin.js`) and serves `/api/plugins/hermes-waltz/*` cleanly under an isolated gateway. | L2 | `compat/test_06_webapp_gate.py` |

## 8. Security, Read-Only Enforcement & Isolation (`SEC`)

| AC ID | Req ID | Acceptance Criterion | Layer | Verification |
| --- | --- | --- | --- | --- |
| `SEC-AC-001` | `SEC-001` | External item content is always wrapped inside `<untrusted_external_excerpt>` (and cross-source context inside `<reference_context>`) with explicit prompt-injection boundary framing. | L1 | `tests/waltz/kernel/test_formatting.py`, `tests/waltz/kernel/test_payload.py` |
| `SEC-AC-002` | `SEC-002` | Write/mutation/delete verbs, reserved prefixes, high-risk core tools, and non-allowlisted MCP servers are rejected at config save time and blocked before every poll dispatch (ignoring `readOnlyHint`). | L1 | `tests/waltz/sources/test_tool_policy.py`, `tests/waltz/sources/test_generic_mcp.py`, `tests/waltz/sources/test_generic_plugin.py`, `tests/waltz/sources/validation/test_custom_sources.py` |
| `SEC-AC-003` | `SEC-003` | Tool dispatch runs inside `bind_profile_scope` without mutating `os.environ`, `waltz/kernel/` has zero `hermes_cli`/`gateway` imports, and plugin validation passes Hermes Rule 9 & Doctor checks. | L1, L2 | `tests/waltz/hermes_adapter/test_profile_scope.py`, `tests/waltz/kernel/test_import_graph.py`, `compat/test_01_plugin_lifecycle.py` |

---

## Derived L3 E2E Scenario Backlog

Only the seven ACs assigned to **L3** require the Fake-LLM E2E suite:

1. `WAKE-AC-001` — Baseline Seed -> Silent (zero Fake LLM calls, zero channel messages).
2. `WAKE-AC-002` — Urgent Event -> Light Triage -> Two-Step Wake -> Real Agent `waltz_get_wake_payload` -> Recording Channel.
3. `TRG-AC-002` — Urgent Event -> Full Triage (`hermes chat --oneshot` + `waltz_record_triage` + session cleanup) -> Two-Step Wake -> Recording Channel.
4. `TRG-AC-003` — Triage Fault Recovery (Fake LLM 500 / malformed JSON / timeout -> `TRIAGE_ERROR` uncommitted -> retry succeeds).
5. `SRC-AC-004` — Vanished / Deleted Refetch (`404` / `429` -> one-time `deleted`/`vanished` -> `SILENT` on next poll).
6. `WAKE-AC-004` — Outbox Retry with Revoked `auto_actions` (`ctx.inject_message` failure -> disable rule -> retry dynamic re-synthesis excludes rule).
7. `TMR-AC-003` — Durable Follow-Up Timer (`waltz_followup` -> due tick -> Two-Step Wake -> Real Agent -> Recording Channel).
