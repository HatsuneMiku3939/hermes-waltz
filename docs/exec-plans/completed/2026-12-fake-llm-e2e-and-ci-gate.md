# Implement Fake-LLM E2E Suite, Close L1/L2 Audit Gaps, and Add `compat-e2e` CI Gate

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds. This document must be maintained in accordance with `.agents/PLANS.md`.

## Purpose / Big Picture

After this work completes, any contributor or CI runner can run a single deterministic command (`compat/run.py --suite all`) with zero external credentials, zero live network calls, and no Ollama installation, and prove end-to-end that Hermes Waltz collects items through real upstream Hermes connector dispatch, updates SQLite state, runs `light` and `full` triage against a loopback Fake LLM server, injects compact two-step wake pointers through real `GatewayRunner` and `SessionAuthority`, triggers a real Hermes `AIAgent` to call `waltz_get_wake_payload(outbox_id=...)`, delivers the final briefing to a recording channel, and recovers cleanly from triage errors, vanished-item HTTP failures, and revoked `auto_actions` during outbox retries.

Along the way, this plan closes the three known L1/L2 audit gaps documented in `docs/testing/acceptance-criteria.md`, removes the obsolete `--ollama-backend real` code path per `docs/design/010-test-strategy.md`, and adds a cached `compat-e2e` job to `.github/workflows/ci.yml`.

## Progress

- [x] (2026-12-22 08:15Z) Defined test pyramid (`docs/design/010-test-strategy.md`), assigned 25 PRD requirement IDs across `docs/prd/001` to `004`, and derived 33 ACs including 7 L3 E2E scenarios in `docs/testing/acceptance-criteria.md`.
- [x] (2026-12-22 08:33Z) Incorporated Carbon ExecPlan review findings (Rule 9 scan boundary, single in-process gateway for `full` triage, `FakeOllamaServer` bridge/title-gen/multi-turn routing, `get_session_env` boundary, and CI `actions/cache` runtime+venv key fix).
- [x] (2026-12-22 08:45Z) Milestone 1: Close L1/L2 audit gaps (`TMR-AC-001`, `SEC-AC-005`, `WAKE-AC-005`) and remove `--ollama-backend real` and `LoopbackOllamaServer`.
- [x] (2026-12-22 08:48Z) Milestone 2: Extend `compat/harness/fake_ollama.py` with request-driven wake-turn matching (direct and `tool_call` bridge), human baseline turn handling, fault-injection queue, and optional minimal SSE streaming support.
- [x] (2026-12-22 09:01Z) Milestone 3: Implement `FakeConnectorTransport`, real-agent `GatewayRunner` harness, and all 7 L3 scenarios inside `compat/test_07_e2e_fake_llm.py`, register the suite in `compat/run.py`, and update `docs/testing/acceptance-criteria.md`.
- [x] (2026-12-22 09:17Z) Milestone 4: Add pinned-tag cached `compat-e2e` job to `.github/workflows/ci.yml`, archive this ExecPlan, and verify green CI execution.

## Surprises & Discoveries

- Observation: Existing `compat/test_03_gateway_injection.py` and `compat/test_04_wake_silence_timers.py` monkeypatch `GatewayRunner._handle_message_with_agent` with a `_scripted_turn` stub, so real `AIAgent` execution and `waltz_get_wake_payload` tool calling have not yet been exercised end-to-end inside `compat/`.
  Evidence: `compat/test_03_gateway_injection.py` lines 85 to 107 replace `runner._handle_message_with_agent`.
- Observation: `compat/harness/fake_ollama.py` currently rejects `stream=true` with HTTP 400. Whether upstream Hermes `GatewayRunner._handle_message_with_agent` sends `stream=true` must be verified during Milestone 2 before writing Milestone 3 scenarios.
  Evidence: `compat/harness/fake_ollama.py` line 424 checks `if payload.get("stream") is True:` and returns HTTP 400.
- Observation: `compat/test_01_plugin_lifecycle.py` checks only 6 tools in `EXPECTED_TOOLS` (omitting `waltz_get_wake_payload`) and records `has_private_import_warning` in evidence without asserting it is `False`.
  Evidence: `compat/test_01_plugin_lifecycle.py` lines 16 to 25 and line 77.
- Observation: Upstream `hermes plugins validate` scans `compat/harness/*.py` for Catalog Rule 9 (`private core imports` and `private core attribute access`), skipping only `tests/`, `test_*.py`, `*_test.py`, and `conftest.py`. Putting `GatewayRunner`/`SessionAuthority` test helpers in `compat/harness/e2e.py` would trigger Rule 9 warnings.
  Evidence: Upstream `hermes_cli/plugin_validate_private_imports.py` and `plugin_validate_core_override.py`.
- Observation: Running an in-process `GatewayRunner` alongside a child `IsolatedSessionsGateway` against the same `HERMES_HOME` causes `state.db` runtime epoch fencing (`AuthorityRefusal`), while using a separate profile is rejected by `_validate_storage_ownership`.
  Evidence: Upstream `gateway/session_authority.py` (`begin_epoch`) and `waltz/hermes_adapter/context_guard.py` (`_validate_storage_ownership`).
- Observation: Upstream `gateway.session_context.get_session_env("HERMES_SESSION_KEY", "")` ignores `os.environ` after `clear_session_vars()` masks the `ContextVar` to `""`, but falls back to `os.getenv("HERMES_SESSION_KEY", "")` when the `ContextVar` is `_UNSET` (for example right after `reset_session_vars()`).
  Evidence: Upstream `gateway/session_context.py` and `waltz/hermes_adapter/context_guard.py:23`.
- Observation: On Hermes `v1.0.8`, `hermes plugins validate` already reports three tracked upstream seam warnings under Catalog Rule 9 (`waltz/hermes_adapter/connector_port.py` and `waltz/hermes_adapter/profile_scope.py`). Asserting zero unexpected Rule 9 files outside `KNOWN_RULE_9_SEAM_FILES` prevents any new Rule 9 regression in `waltz/kernel/` or `compat/harness/` while staying accurate to the current upstream seam contract.
  Evidence: `hermes plugins validate` output against Hermes `v1.0.8` in `compat/test_01_plugin_lifecycle.py`.
- Observation: Upstream Hermes `tool_call` bridge wraps plugin tool invocations in `{"calls": [{"name": "...", "arguments": {...}}]}` rather than a flat single-call object, and existing `test_fake_ollama.py` unit tests explicitly assert that `stream=true` fails with HTTP 400 by default and unauthenticated non-triage turns fail with HTTP 400.
  Evidence: `compat/harness/fake_ollama.py` lines 604 to 613 and `tests/compat/harness/test_fake_ollama.py` lines 324 to 380. Resolved by gating SSE behind `allow_streaming: bool = False`, using `[e2e-human-baseline]` for human baseline turns, and emitting `{"calls": [...]}` for bridge wake turns.
- Observation: For `test_e2e_03` (`full` triage with single in-process `GatewayRunner`), `hermes chat --oneshot -Q` requires `SessionAuthorities` registered under `str(profile.hermes_home.resolve())`, matching `instance_id` between `SessionAuthority` and `TicketStore`, `start_gateway_runtime_api`, `publish_gateway_runtime_ready`, and pinning `gateway.run._hermes_home` to the isolated profile (because `gateway.run` caches `_hermes_home` at initial module import). With that wiring, `compat/run.py --suite all` passes all 25 tests in one process with zero epoch fencing or leaked child processes.
  Evidence: `compat/run.py --hermes-tag v1.0.8 --suite all` passed 25/25 in 112.61s on Hermes `v1.0.8`.

## Decision Log

- Decision: Standardize `compat/` on the deterministic loopback Fake LLM server (`compat/harness/fake_ollama.py`) and remove `--ollama-backend real` and `LoopbackOllamaServer`.
  Rationale: Evaluating real LLM prompt comprehension belongs to the model layer, not Waltz. Real Ollama inference adds gigabytes of model cache, minutes of latency, and model-driven flakiness without proving Waltz protocol correctness.
  Date/Author: 2026-12-22 / Operator & Agent
- Decision: Keep all three fault-recovery scenarios (`TRG-AC-003`, `SRC-AC-004`, `WAKE-AC-004`) at L3 alongside the four core journeys (`WAKE-AC-001`, `WAKE-AC-002`, `TRG-AC-002`, `TMR-AC-003`), for a total of 7 L3 E2E scenarios.
  Rationale: Fault recovery across real Hermes wiring is high-value and fast under the loopback Fake LLM server.
  Date/Author: 2026-12-22 / Operator & Agent
- Decision: Keep E2E `GatewayRunner` and `FakeConnectorTransport` helpers inside `compat/test_07_e2e_fake_llm.py` rather than creating `compat/harness/e2e.py`.
  Rationale: `hermes plugins validate` scans `compat/harness/*.py` under Catalog Rule 9 but skips `compat/test_*.py`.
  Date/Author: 2026-12-22 / Operator & Agent
- Decision: For `TRG-AC-002` (`full` triage E2E), expose the single in-process `GatewayRunner`'s local control socket and sessions listener so `hermes chat --oneshot -Q` attaches directly to it instead of launching a second `IsolatedSessionsGateway` subprocess.
  Rationale: Matches production `hermes-gateway.service` topology and avoids `state.db` epoch fencing (`AuthorityRefusal`) while preserving single-profile storage ownership.
  Date/Author: 2026-12-22 / Operator & Agent
- Decision: Roll out the new `compat-e2e` GitHub Actions job as non-blocking (not added to branch protection Required Checks; normal pass/fail status visibility without `continue-on-error: true`), then promote it to a Required Check after an observation window.
  Rationale: Upstream repo checkout and venv caching should prove stable across real PR traffic before blocking merges, while failures remain visible on PRs.
  Date/Author: 2026-12-22 / Operator & Agent

## Outcomes & Retrospective

All four milestones completed and verified:

- **PR #185:** Defined `docs/design/010-test-strategy.md`, assigned 25 PRD requirement IDs across `docs/prd/001` to `004`, and built the 33-AC `docs/testing/acceptance-criteria.md` map deriving 7 L3 E2E scenarios.
- **PR #186 (M1):** Closed all three L1/L2 audit gaps (`TMR-AC-001`, `SEC-AC-005`, `WAKE-AC-005`) and removed `--ollama-backend real` and `compat/harness/ollama.py`.
- **PR #187 (M2):** Extended `compat/harness/fake_ollama.py` with `reset()`, request-driven Two-Step Wake matching (direct & `tool_call` bridge), `[e2e-human-baseline]`, one-shot fault injection (`http_500`, `malformed_json`, `timeout`), and optional minimal SSE (`allow_streaming=True`).
- **PR #188 (M3):** Implemented all 7 L3 Fake-LLM E2E scenarios in `compat/test_07_e2e_fake_llm.py`, registered `--suite e2e`, and verified 25/25 passing against pinned Hermes `v1.0.8`.
- **M4:** Added the cached `compat-e2e` GitHub Actions job (plus `workflow_dispatch` `hermes_tag` input) in `.github/workflows/ci.yml` and archived this ExecPlan.

Key takeaway: Running real Hermes `GatewayRunner` + `AIAgent` against a loopback `FakeOllamaServer` caught real cross-boundary subtleties (such as `gateway.run._hermes_home` import-time caching and single-gateway `SessionAuthorities` wiring for `hermes chat --oneshot`) in under two minutes with zero flakiness and zero external credentials.

## Context and Orientation

Hermes Waltz is an out-of-tree plugin for `NousResearch/hermes-agent`. Its core state engine (`waltz/kernel/`) is pure Python plus SQLite WAL with zero imports from `hermes_cli` or `gateway`. All Hermes runtime coupling lives in `waltz/hermes_adapter/`, and read-only Inbox source adapters live in `waltz/sources/`.

Two test suites exist today. Offline unit and API tests live under `tests/` and run in milliseconds with `pytest -rs`. Upstream integration tests live under `compat/` and run against a clean, pinned checkout of `NousResearch/hermes-agent` via `compat/run.py`.

Inside `compat/harness/`:
`config.py` parses `WALTZ_COMPAT_*` environment variables into `CompatConfig`. `profile.py` builds isolated disposable `HOME`/`HERMES_HOME` directories with `config.yaml` pointing `model.base_url` to a loopback URL. `gateway.py` manages `IsolatedSessionsGateway` subprocesses for `hermes chat --oneshot` (`full` triage) and reaps stray child PIDs. `fake_ollama.py` implements `FakeOllamaServer`, an ephemeral loopback HTTP server on `127.0.0.1` serving `/api/tags`, `/api/show`, `/v1/models`, and `/v1/chat/completions` for Light and Full triage. `ollama.py` implements `LoopbackOllamaServer` for real local `ollama serve`, which this plan removes. `evidence.py` writes the sanitized JSON test report.

Inside `compat/`:
`test_01_plugin_lifecycle.py` checks plugin validation, registration, and multi-profile isolation. `test_02_connector_dispatch.py` replaces only the external HTTP transport on upstream `ConnectorClient` (`_RecordingExternalBoundaryTransport`) while running real `dispatch_connector_call`. `test_03_gateway_injection.py` boots a real in-process `GatewayRunner`, `SessionAuthority`, and recording `DiscordAdapter`, but stubs `_handle_message_with_agent`. `test_04_wake_silence_timers.py` exercises `WaltzPluginRuntime`, `WaltzKernel`, SQLite WAL, and durable timers across runtime reopen, also using `_scripted_turn`. `test_05_ollama_triage.py` exercises Light and Full triage against `FakeOllamaServer`. `test_06_webapp_gate.py` verifies Webapp API and sidebar bundle discovery.

Key terms used in this plan:
Catalog Rule 9 is the upstream `hermes plugins validate` check that emits `private core imports` or `private core attribute access` warnings when any non-test `.py` file (anything outside `tests/`, `test_*.py`, `*_test.py`, and `conftest.py`) imports or accesses private Hermes core internals.
`SessionAuthority` is Hermes's gateway session ownership layer backed by `<HERMES_HOME>/state.db`; it tracks runtime epochs (`begin_epoch`), admits `ctx.inject_message` only for sessions with a committed human turn, and serializes turns FIFO.
`light` vs `full` triage are Waltz's two background triage modes: `light` calls `ctx.llm.complete_structured` in-process with zero tools, while `full` runs `hermes chat --oneshot -Q --in <workspace_dir>` as a subprocess that calls `waltz_record_triage` to write its decision into SQLite `triage_results`.
`pm.build_env` is upstream Hermes's package-manager CLI (`source ./activate && python -m pm.build_env --source . --out <venv> --group dev --group test`) that installs a managed Python interpreter under `$HERMES_RUNTIME_DIR` and builds a virtualenv linked to that interpreter.
Two-Step Wake Delivery means Waltz persists full wake inputs in SQLite `outbox` and injects only a compact two-line pointer (`[hermes-waltz] route=<id> trigger=<trigger> outbox_id=<N> ...`) via `ctx.inject_message`; the bound Hermes Agent then calls `waltz_get_wake_payload(outbox_id=<N>)` to fetch the dynamically re-synthesized payload and posts a concise briefing to the channel.
`TRIAGE_ERROR` is the fail-closed decision recorded when triage raises an exception, times out, or returns invalid output, leaving changed items uncommitted in `inbox_events` for the next poll.
`outbox_retry` is the scheduler retry path for `outbox` rows that remain in `status = 'pending'` with `next_retry_at` set after a `ctx.inject_message` delivery failure.

## Plan of Work

Execute this plan in four independent, PR-sized milestones. Each milestone must leave `make check` (`ruff`, `mypy --strict`, `pytest -rs`) and `compat/run.py --suite all` green before merging.

### Milestone 1: Close L1/L2 Audit Gaps and Remove Real Ollama Backend

Goal: Close the three small gaps recorded in `docs/testing/acceptance-criteria.md` and simplify `compat/` to a single deterministic Fake LLM backend.

In `tests/waltz/kernel/test_ingestion.py`, add a unit test proving that when a `remind_before`-promoted item hits `TRIAGE_ERROR`, its `reminded_offsets_json` remains unconsumed and promotes again on the next poll (`TMR-AC-001`).

In `compat/test_01_plugin_lifecycle.py`, add `"waltz_get_wake_payload"` to `EXPECTED_TOOLS` (7 tools total) and assert that `hermes plugins validate` emits zero Catalog Rule 9 warnings (`"catalog rule 9" not in valid_proc.stdout.lower()` and `"private core imports" not in valid_proc.stdout.lower()`, `SEC-AC-005`).

In `compat/test_03_gateway_injection.py` (or `compat/test_01_plugin_lifecycle.py`), add an L2 test exercising `waltz_get_wake_payload` through real upstream `gateway.session_context` (`set_session_vars`, `clear_session_vars`, and `contextvars.copy_context()` child inheritance) proving: (a) an active matching session succeeds, (b) a `contextvars.copy_context()` child (`delegate_task` inheritance) succeeds, (c) a mismatched session fails closed with `session_mismatch`, and (d) after `clear_session_vars()` (post-turn cleared context) even with `HERMES_SESSION_KEY` set in `os.environ`, `waltz_get_wake_payload` fails closed with `session_key_required` (`WAKE-AC-005`).

Next, remove the real Ollama backend cleanly across every module that references it. Keep the lightweight `OllamaModelInfo` dataclass in `compat/harness/fake_ollama.py` (or `compat/harness/config.py`) so evidence serialization remains stable, then delete `compat/harness/ollama.py`. Remove `OLLAMA_BACKEND_*`, `VALID_OLLAMA_BACKENDS`, `ollama_backend`, `ollama_bin`, `ollama_models_dir`, `ollama_skip_pull`, `ollama_pull_timeout_sec`, `ollama_ready_timeout_sec`, `ollama_kv_cache_type`, and `resolve_ollama_bin` from `compat/harness/config.py`, `compat/harness/__init__.py`, `compat/conftest.py`, `compat/run.py`, `compat/harness/evidence.py`, and `compat/test_05_ollama_triage.py`. Simplify `compat/conftest.py` so the `ollama_server` fixture always starts `FakeOllamaServer`. Update `tests/compat/harness/test_cli_backend.py`, `tests/compat/harness/test_config.py`, `docs/runbooks/hermes-compatibility.md` (including updating `"Doctor to report six tools"` to seven tools), and `docs/testing/acceptance-criteria.md` (clearing the three gap notes).

Acceptance for Milestone 1: `make check` passes with zero skips; `compat/run.py --suite all` passes with no `--ollama-backend` flag; `rg "LoopbackOllamaServer|--ollama-backend|OLLAMA_BACKEND_REAL" compat/ tests/` returns zero matches.

### Milestone 2: Extend `FakeOllamaServer` for Wake Turns, Fault Injection, and Streaming

Goal: Prepare `compat/harness/fake_ollama.py` to drive Light Triage, Full Triage, human baseline turns, and real Hermes `AIAgent` wake turns deterministically without brittle positional turn scripts.

First, run a quick in-process probe against a pinned Hermes checkout to confirm whether `GatewayRunner._handle_message_with_agent` sends `stream=true` or `stream=false` to `/v1/chat/completions`, and whether it exposes `waltz_get_wake_payload` directly or through Hermes's `tool_call` bridge (`tool_search`, `tool_describe`, `tool_call`). Record the observations in `Surprises & Discoveries`.

In `compat/harness/fake_ollama.py`, add four capabilities while preserving fail-loud HTTP 400 behavior for unexpected requests:

1. **Per-test reset and counters:** Add `reset()` to clear request counters, turn counters, recorded errors, and any pending fault queue so one session-scoped server can be safely reused across tests.
2. **Tightened Light Triage matcher:** Require `response_format` with `json_schema` / `json_object` whose schema or prompt matches Waltz triage (for example `should_notify` in schema properties or Waltz triage system prompt) so any incidental auxiliary JSON call cannot masquerade as Light Triage or consume a queued triage fault.
3. **Wake-turn and human-baseline matcher (anchored on the latest user turn):** Inspect only the **last** `role == "user"` message and messages after it (so earlier turns in the same session never pollute later wakes).
   - If the last `role == "user"` message matches `\[hermes-waltz\] route=(\S+) trigger=(\S+) outbox_id=(\d+)` and no `role == "tool"` message appears after it:
     - When `"waltz_get_wake_payload"` is directly in `offered` tools, return a `tool_calls` entry invoking `waltz_get_wake_payload` with `{"outbox_id": <parsed_int>}`.
     - When Hermes wraps plugin tools behind `"tool_call"` in `offered` tools, return a `tool_calls` entry invoking `tool_call` with `{"name": "waltz_get_wake_payload", "arguments": {"outbox_id": <parsed_int>}}`.
   - If a `role == "tool"` message appears after that wake pointer user message, unwrap both direct JSON and bridge-wrapped JSON tool outputs, verify the fetched wake payload, and return a deterministic final assistant briefing summarizing `route_id`, `trigger`, `outbox_id`, item titles/statuses, and whether `Pre-authorized Auto-Actions` was present in the payload.
   - If the last `role == "user"` message is a non-wake human baseline message (for example `"human hello"` used to establish `SessionAuthority`), return a short deterministic text reply (`"ack:human-baseline"`) without incrementing triage or wake counters.
4. **Fault-injection queue and optional minimal SSE:** Add `queue_fault(kind: Literal["http_500", "malformed_json", "timeout"], *, delay_sec: float = 0.0, path_filter: str = "/v1/chat/completions")` to inject one-shot failures (HTTP 500 error body, HTTP 200 with invalid JSON `"{not-json"`, or sleeping `delay_sec` to trigger timeout). If the probe confirms `GatewayRunner._handle_message_with_agent` sends `stream=true`, implement minimal OpenAI `text/event-stream` (`data: {...}\n\ndata: [DONE]\n\n`) responses for tool calls and final text; otherwise keep rejecting `stream=true` with HTTP 400 and record the decision.

Add unit tests for all new behaviors (`reset()`, direct and bridge wake turns, multi-turn history isolation, human baseline turn, all three fault modes, and SSE if enabled) in `tests/compat/harness/test_fake_ollama.py`.

Acceptance for Milestone 2: `pytest -rs tests/compat/harness/test_fake_ollama.py` passes all new unit tests, and `compat/run.py --suite all` remains green.

### Milestone 3: Implement `e2e_harness` and All 7 L3 E2E Scenarios in `compat/test_07_e2e_fake_llm.py`

Goal: Wire Fake Connector -> Real Waltz -> Real Hermes Agent (`FakeOllamaServer`) -> Recording Channel inside `compat/test_07_e2e_fake_llm.py` (keeping all `GatewayRunner`/`SessionAuthority` helpers out of `compat/harness/` so Catalog Rule 9 stays clean) and verify all 7 L3 ACs from `docs/testing/acceptance-criteria.md`.

Build two helpers inside `compat/test_07_e2e_fake_llm.py`:

1. **Mutable `FakeConnectorTransport`:** Extend `_RecordingExternalBoundaryTransport` from `compat/test_02_connector_dispatch.py` with `set_items(source, items)`, `add_item(source, item)`, `remove_item(source, item_id, refetch_status=404)`, and `set_refetch_status(source, item_id, status)`. Serve `/v1/connectors/schemas` and `/v1/connectors/execute` for vendor-prefixed slugs (`GMAIL_FETCH_EMAILS`, `GMAIL_FETCH_MESSAGE_BY_MESSAGE_ID`, `GOOGLECALENDAR_EVENTS_LIST`, `GOOGLECALENDAR_EVENTS_GET`), returning upstream `ConnectorClient`'s structured error JSON (`{"code": ..., "family": "product"|"backend", "message": ...}`) on `404`/`429` without `Retry-After` headers so tests do not sleep unnecessarily.
2. **Real-Agent `GatewayRunner` + `FakeClock` `WaltzPluginRuntime` fixture:**
   - Provision an isolated profile with `model.base_url = fake_ollama.openai_base_url`, synthetic non-secret API key, `auxiliary: {title_generation: {enabled: false}}` (preventing background title-generation race calls), and `platform_toolsets: {cli: [waltz], discord: [waltz]}`.
   - Load `hermes-waltz` through `PluginManager`, stop/unload the auto-started background scheduler runtime so tests have deterministic control, then instantiate `WaltzPluginRuntime(ctx, clock=fake_clock)` and call `runtime.register_tools()` without `start_scheduler()` so `tools.registry` (`waltz_get_wake_payload`, `waltz_followup`, `waltz_bind`, etc.) and manual `run_scheduler_tick()` share the exact same `FakeClock` runtime.
   - Start a real in-process `GatewayRunner` + `SessionAuthority` + recording `DiscordAdapter` **without** monkeypatching `runner._handle_message_with_agent`. Send one human baseline message (`"human hello"`) to establish `SessionAuthority`, wait for its ack, then call `fake_ollama.reset()` and clear `RecordingChannel` before running each scenario's assertions.
   - For `test_e2e_03` (`full` triage), expose the same in-process `GatewayRunner`'s local control socket / sessions listener so `hermes chat --oneshot -Q` attaches directly to it while `run_scheduler_tick()` executes on a worker thread (`asyncio.to_thread`), avoiding dual-gateway `state.db` epoch fencing (`AuthorityRefusal`) and preserving single-profile storage ownership.

Implement all 7 L3 test functions in `compat/test_07_e2e_fake_llm.py`, each tagged in its docstring with its AC ID:

1. `test_e2e_01_baseline_seed_stays_silent` (`[WAKE-AC-001]`): After human baseline setup and `fake_ollama.reset()` / channel clear, bind route with `seed=True` against populated `FakeConnectorTransport`, run a follow-up poll through real `dispatch_connector_call` with no changes and no due timer, and assert `SILENT`, zero `/v1/chat/completions` calls on `FakeOllamaServer`, and zero messages in `RecordingChannel`.
2. `test_e2e_02_urgent_event_light_triage_two_step_wake` (`[WAKE-AC-002]`): Inject an urgent event into `FakeConnectorTransport`, run a poll tick in `light` triage mode, and assert: `FakeOllamaServer` serves Light Triage JSON; SQLite `triage_results` and `outbox` persist the decision; `ctx.inject_message` injects a compact two-line `outbox_id` pointer containing no raw excerpts, `triage_instructions`, `brief_instructions`, or `auto_actions` text; real Hermes `AIAgent` calls `waltz_get_wake_payload(outbox_id=...)`; and the final briefing arrives in `RecordingChannel`.
3. `test_e2e_03_urgent_event_full_triage_two_step_wake` (`[TRG-AC-002]`): Run the urgent event flow in `full` triage mode (`hermes chat --oneshot -Q` calling `waltz_record_triage` with stdout fallback forbidden), verify the shared SQLite `triage_results` row, two-step wake pointer injection, real Hermes `AIAgent` calling `waltz_get_wake_payload`, final message in `RecordingChannel`, and zero leaked child processes (`assert_no_profile_gateway_running` after teardown).
4. `test_e2e_04_triage_fault_recovery` (`[TRG-AC-003]`): Queue HTTP 500, malformed JSON, and a timeout fault (`delay_sec` exceeding the configured triage timeout; use a short test filter timeout or `triage_timeout_sec=10` with `delay_sec=10.5` so `MIN_TRIAGE_TIMEOUT_SEC = 10` is respected) on `FakeOllamaServer`, run poll #1, and assert `TRIAGE_ERROR` with sanitized diagnostics, zero messages in `RecordingChannel`, and the item left uncommitted in `inbox_events`. Run poll #2 with normal `FakeOllamaServer` response and assert retry delivery to `RecordingChannel`.
5. `test_e2e_05_vanished_deleted_refetch_no_loop` (`[SRC-AC-004]`): Seed two calendar events with `track_vanished=True`, remove one with refetch `404` and one with refetch `429`, run poll #1 and assert one-time `deleted`/`vanished` wake delivery to `RecordingChannel`. Run poll #2 with no further changes and assert `SILENT` with zero extra Fake LLM calls and zero channel messages.
6. `test_e2e_06_outbox_retry_revoked_auto_actions` (`[WAKE-AC-004]`): Configure an enabled `auto_actions` rule on the route, make the first `ctx.inject_message` call return `False` so the outbox row remains `status = 'pending'` with `next_retry_at` scheduled, disable the `auto_actions` rule via `waltz_configure`, restore `ctx.inject_message` to succeed, advance `fake_clock` past `next_retry_at`, trigger `outbox_retry`, and assert the real Hermes `AIAgent` fetches the re-synthesized payload via `waltz_get_wake_payload` without the revoked rule and delivers the final briefing to `RecordingChannel`.
7. `test_e2e_07_durable_followup_timer_e2e` (`[TMR-AC-003]`): Register a follow-up via `waltz_followup`, advance `fake_clock` past `due_at`, run a scheduler tick, and assert a `trigger=followup` two-step wake pointer is injected, the real Hermes `AIAgent` calls `waltz_get_wake_payload`, and the follow-up briefing arrives in `RecordingChannel` with zero triage LLM calls.

Register `compat/test_07_e2e_fake_llm.py` in `compat/run.py` under `all`, `core`, and `e2e`. Update `docs/runbooks/hermes-compatibility.md` (`--suite` table) and `docs/testing/acceptance-criteria.md` (point all 7 L3 rows to `compat/test_07_e2e_fake_llm.py`).

Acceptance for Milestone 3: `compat/run.py --suite e2e` passes all 7 tests deterministically in under 60 seconds with zero skipped tests, and `compat/run.py --suite all` passes end-to-end.

### Milestone 4: Add `compat-e2e` CI Gate in `.github/workflows/ci.yml`

Goal: Run the full L2 + L3 `compat/run.py --suite all` suite automatically in GitHub Actions with cached upstream Hermes tooling.

In `.github/workflows/ci.yml`:

1. Add `workflow_dispatch` to `on:` with an optional `hermes_tag` input (defaulting to `"v1.0.8"`).
2. Add a `compat-e2e` job on `ubuntu-latest` using `HERMES_COMPAT_TAG: ${{ inputs.hermes_tag || 'v1.0.8' }}`.
3. Shallow-clone `https://github.com/NousResearch/hermes-agent.git` at `HERMES_COMPAT_TAG` into `$RUNNER_TEMP/waltz-compat/hermes`, then compute a lockfile hash in a shell step via `sha256sum` over the cloned `uv.lock` / `pm/lock.json` (do not use `${{ hashFiles(...) }}` on `$RUNNER_TEMP` paths because `hashFiles` only scans `$GITHUB_WORKSPACE`) and emit it to `$GITHUB_OUTPUT`.
4. Cache both `$RUNNER_TEMP/waltz-compat/runtime` and `$RUNNER_TEMP/waltz-compat/test-venv` together using `actions/cache@v4` keyed by `hermes-compat-venv-${{ runner.os }}-${{ env.HERMES_COMPAT_TAG }}-${{ steps.hermes_lock.outputs.hash }}` (caching `test-venv` without `runtime` breaks `test-venv/bin/python` symlinks). On cache miss, clear any partial `$RUNNER_TEMP/waltz-compat/test-venv` with `rm -rf` before running `source ./activate && python -m pm.build_env --source . --out "$RUNNER_TEMP/waltz-compat/test-venv" --group dev --group test`.
5. Run `compat/run.py --hermes-src "$RUNNER_TEMP/waltz-compat/hermes" --hermes-python "$RUNNER_TEMP/waltz-compat/test-venv/bin/python" --hermes-tag "$HERMES_COMPAT_TAG" --json-out "$RUNNER_TEMP/waltz-compat/compat-report.json" --suite all` and upload `$RUNNER_TEMP/waltz-compat/compat-report.json` with `actions/upload-artifact@v4` on `if: failure()`.
6. Keep the job non-blocking in branch protection during an initial observation window (without `continue-on-error: true`, so failures stay visible on PRs), then promote to a Required Check once stability is confirmed.

Acceptance for Milestone 4: Pushing the Milestone 4 PR triggers `compat-e2e` on GitHub Actions, passes all `test_01` through `test_07` checks cleanly, and achieves a cache hit on a subsequent rerun.

## Concrete Steps

All commands run from the repository root of the active task worktree.

Bootstrap the worktree virtualenv if `.venv/` is missing:

    uv venv --python 3.12 .venv
    uv pip install --python .venv/bin/python --group dev

Run offline lint, typecheck, and unit tests (L1):

    PATH="$PWD/.venv/bin:$PATH" make check PYTHON="$PWD/.venv/bin/python" RUFF="$PWD/.venv/bin/ruff" MYPY="$PWD/.venv/bin/mypy"
    .venv/bin/python -m pytest -rs

Prepare a clean, disposable pinned Hermes checkout and venv for L2 + L3 runs:

    umask 077
    lab=$(mktemp -d "${TMPDIR:-/tmp}/waltz-compat.XXXXXXXX")
    tag=v1.0.8
    mkdir -p "$lab/home" "$lab/hermes-home" "$lab/runtime" "$lab/tmp"
    git clone --depth 1 --branch "$tag" https://github.com/NousResearch/hermes-agent.git "$lab/hermes"
    (
      cd "$lab/hermes"
      env -i HOME="$lab/home" HERMES_HOME="$lab/hermes-home" HERMES_RUNTIME_DIR="$lab/runtime" TMPDIR="$lab/tmp" PATH=/usr/local/bin:/usr/bin:/bin \
        bash -c 'source ./activate && python -m pm.build_env --source . --out "$1" --group dev --group test' _ "$lab/test-venv"
    )
    export HERMES_SRC="$lab/hermes"
    export HERMES_PYTHON="$lab/test-venv/bin/python"

Run the L3 E2E slice and full L2 + L3 compatibility suite:

    "$HERMES_PYTHON" compat/run.py \
      --hermes-src "$HERMES_SRC" \
      --hermes-python "$HERMES_PYTHON" \
      --hermes-tag "$tag" \
      --suite e2e

    "$HERMES_PYTHON" compat/run.py \
      --hermes-src "$HERMES_SRC" \
      --hermes-python "$HERMES_PYTHON" \
      --hermes-tag "$tag" \
      --suite all

Expected output for `--suite e2e`:

    7 passed in <60s

Expected output for `--suite all`:

    all test_01 through test_07 tests pass with 0 failures and 0 leaked gateway processes.

## Validation and Acceptance

Before closing the ExecPlan and moving it to `docs/exec-plans/completed/YYYY-MM-fake-llm-e2e-and-ci-gate.md`, verify all of the following:

1. `make check` passes with zero ruff, mypy, or pytest failures.
2. `waltz/kernel/` remains pure Python + SQLite with zero `hermes_cli` or `gateway` imports.
3. No references to `--ollama-backend real`, `OLLAMA_BACKEND_REAL`, or `LoopbackOllamaServer` remain in `compat/` or `tests/`.
4. All 33 ACs in `docs/testing/acceptance-criteria.md` have concrete verification references (no `Planned` entries and no unaddressed gap notes left open).
5. `compat/run.py --suite all` passes locally and in the GitHub Actions `compat-e2e` job with zero secrets and zero external API calls.

## Idempotence and Recovery

Every test in `compat/` creates a fresh temporary `HOME`/`HERMES_HOME` directory under `tmp_path` and runs with sanitized environment variables. `FakeOllamaServer` binds an ephemeral loopback port (`127.0.0.1:0`) and asserts port closure on teardown. `IsolatedSessionsGateway` strictly verifies PID, UID, `HERMES_HOME`, and start time before reaping child processes, so repeated or interrupted runs never touch any live Hermes installation. If a Milestone 4 CI cache becomes stale after an upstream tag bump, changing `HERMES_COMPAT_TAG` automatically rotates the cache key and rebuilds cleanly after `rm -rf` on the stale venv directory.

## Artifacts and Notes

Reference documents checked into the repository:

- `docs/design/010-test-strategy.md` — Test pyramid, layer rules, Fake LLM single-backend decision, and CI rollout policy.
- `docs/testing/acceptance-criteria.md` — 33 ACs and the 7 derived L3 E2E scenarios.
- `docs/runbooks/hermes-compatibility.md` — Clean upstream checkout and venv preparation steps.

## Interfaces and Dependencies

In `compat/harness/fake_ollama.py`, `FakeOllamaServer` must expose:

    class FakeOllamaServer:
        def reset(self) -> None: ...
        def queue_fault(
            self,
            kind: Literal["http_500", "malformed_json", "timeout"],
            *,
            delay_sec: float = 0.0,
            path_filter: str = "/v1/chat/completions",
        ) -> None: ...

In `compat/test_07_e2e_fake_llm.py`, the mutable connector boundary transport must expose:

    class FakeConnectorTransport:
        def set_items(self, source: str, items: list[dict[str, Any]]) -> None: ...
        def add_item(self, source: str, item: dict[str, Any]) -> None: ...
        def remove_item(
            self,
            source: str,
            item_id: str,
            *,
            refetch_status: int = 404,
        ) -> None: ...
        def set_refetch_status(
            self,
            source: str,
            item_id: str,
            status: int,
        ) -> None: ...

In `compat/run.py`, `SUITE_FILES` must include:

    "e2e": ["compat/test_07_e2e_fake_llm.py"]

and include `"compat/test_07_e2e_fake_llm.py"` in both `"all"` and `"core"`.
