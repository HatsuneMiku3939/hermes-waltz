# Hermes Waltz Compatibility Suite Against Upstream Hermes Releases

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This repository checks in `.agents/PLANS.md`, and this document must be maintained in accordance with `.agents/PLANS.md`. All repository documentation, code comments, and commit messages in `hermes-waltz` must remain in English, and `waltz/kernel/` must remain pure Python stdlib plus SQLite with zero imports from `hermes_cli` or `gateway`. No production kernel or adapter changes are authorized by this plan; any product defect observed against upstream Hermes must be reported as a test failure rather than hidden by weakened assertions or blanket skips.

## Purpose / Big Picture

After completing this plan, an operator or contributor can run a single opt-in compatibility entry point against any explicitly provisioned upstream Hermes checkout and matching PM-built Python test environment, without touching a live `~/.hermes` installation, production credentials, or external services (other than pulling the local Ollama model when absent from the scratch model cache). The suite converts the original ad-hoc connector, gateway injection, wake/silence durability, local Ollama Light/Full triage, and Webapp API/sidebar verification spikes into repeatable acceptance tests under `compat/` (outside the default offline `pytest` `testpaths = ["tests"]`). Running the suite against official Hermes `v1.0.4` (`3158e0779add50282a6fa69e16e4eb2a26a9a623`) produces per-test pass/fail evidence, selected Ollama model identity and digest, actual timings, explicit preflight versus compatibility failure classification, and a precise accounting of server-side versus browser Webapp coverage.

## Progress

- [x] (2026-12-16 16:36Z) Traced upstream Hermes `v1.0.4` boundaries (`hermes_cli/plugins*.py`, `gateway/session_context.py`, `tools/connectors/dispatch.py` and `tools/connectors/gateway/*`, `tests/gateway/test_plugin_origin_injection_authority.py` and `test_plugin_injected_turn.py`, `agent/plugin_llm.py`, `plugins/model-providers/custom/__init__.py`, `hermes_cli/web_server_dashboard.py`, and `hermes_cli/web_routers/desktop_plugins.py`).
- [x] (2026-12-16 16:38Z) Pulled local candidate Ollama model `qwen3:4b-instruct` (`0edcdef34593`, 2.5 GB) into a scratch cache using a loopback-only `ollama serve` child with `OLLAMA_NO_CLOUD=1`.
- [x] (2026-12-16 16:40Z) Authored this living ExecPlan and linked it from `docs/exec-plans/active/README.md`.
- [x] (2026-12-16 17:02Z) Implemented and verified Milestone 1 vertical slice (`compat/harness.py`, `compat/conftest.py`, `compat/run.py`, `compat/test_01_plugin_lifecycle.py`, `compat/test_05_ollama_triage.py`) against official Hermes `v1.0.4` (`3158e0779add50282a6fa69e16e4eb2a26a9a623`) with real loopback Ollama (`qwen3:4b-instruct`, digest `0edcdef34593...`, `OLLAMA_CONTEXT_LENGTH=65536`, `q8_0` KV cache): CLI validate, lifecycle + session bind, Light triage (22.89s), Full triage via `waltz_record_triage` with stdout fallback forbidden (149.60s), and bounded failure paths (14.55s after matching `MIN_TRIAGE_TIMEOUT_SEC=10`).
- [x] Implemented connector dispatch, real gateway FIFO admission, synthetic inbox wake/silence and timer persistence, and Webapp API/sidebar discovery.
- [x] Ran the full suite against official Hermes `v1.0.4`: 12 passed in 199.29 seconds. The default offline suite passed 173 tests. Ruff lint, format check, and `git diff --check` passed.
- [x] Added `docs/runbooks/hermes-compatibility.md` and linked it from the README and documentation index.

## Surprises & Discoveries

- Observation: Running `hermes plugins validate` on a fresh `HERMES_HOME` in Hermes `v1.0.4` triggers `hermes_cli.default_plugins.step_install_default_plugins()`, which spawns a detached `hermes_cli.default_plugins` child process that attempts to stage `uv` and Python runtimes inside `HERMES_HOME/tools/`.
  Evidence: Observed PID `393478` (`runpy.run_module('hermes_cli.default_plugins')`) during initial `plugins validate` probe; tracing `hermes_cli/default_plugins.py` lines 294-309 and 827-829 confirmed that setting `HERMES_DISABLE_LAZY_INSTALLS=1` in the environment and `security.allow_lazy_installs: false` in `config.yaml` cleanly returns `{"ok": True, "skipped": "lazy-installs-disabled"}` with zero detached child processes or network fetches.

- Observation: `hermes plugins validate` on Hermes `v1.0.4` passes with exit code `0` for `hermes-waltz` and explicitly reports both known private-core imports (`tools.connectors.dispatch.dispatch_connector_call` and `gateway.session_context.bound_session_key`) as warnings while confirming manifest validity, capability probe, 6 declared tools, desktop SDK surface check, and zero built-in tool collisions.
  Evidence: Direct invocation of `test-venv104/bin/python -m hermes_cli.main plugins validate .` exited `0` with `Validation passed.`.

- Observation: In Hermes `v1.0.4`, the `custom` / `ollama` model provider (`plugins/model-providers/custom/__init__.py`) defaults `agent.reasoning_effort` to `medium` unless explicitly disabled; setting `agent.reasoning_effort: none` sends top-level `reasoning_effort: "none"` on OpenAI-compatible `/v1` calls, keeping local CPU inference fast and deterministic.
  Evidence: `plugins/model-providers/custom/__init__.py` lines 51-89.

- Observation: Upstream `tools/connectors/dispatch.py` delegates through `partition_calls` -> `tools/connectors/gateway/bridge.py:run_remote` -> `vendor_slug_candidates` -> `_default_client_factory` -> `ConnectorClient.execute` -> `ConnectorClient._execute_one` -> `self._transport.request(...)` -> `splice_remote_results` -> `render_remote_entry`. The cleanest external-response seam that exercises the entire upstream dispatch, name normalization, wire serialization, schema validation, and structured error mapping without production network access is substituting `ConnectorClient`'s transport, endpoint resolver, and auth header provider (plus `connectors_available`) at the HTTP transport boundary.
  Evidence: Traced `tools/connectors/dispatch.py`, `tools/connectors/gateway/bridge.py`, `tools/connectors/gateway/merge.py`, `tools/connectors/gateway/names.py`, and `tools/connectors/gateway/client.py`.

- Observation: Hermes `v1.0.4` rejects tool-calling Ollama sessions whose `model.ollama_num_ctx` is below `MINIMUM_CONTEXT_LENGTH` (64,000) before making any model call, even if `ollama serve` itself runs with `OLLAMA_CONTEXT_LENGTH=65536`. Setting `model.ollama_num_ctx` and `model.context_length` in the test profile to `config.ollama_context_length` (65536) allowed real Full-mode triage via `hermes chat --oneshot -Q` to invoke `waltz_record_triage` directly into the shared isolated SQLite ledger in 149.42s with stdout fallback strictly disabled.
  Evidence: `agent/conversation_loop.py:422-449`; vertical run `continuation-verification/run-1797440303/compat-report.json` (`test_05_full_ollama`: `should_notify=true`, `urgency="high"`, `selected_item_ids=["evt-full-gate-01"]`, `stdout_fallback_disabled_in_test=true`).

- Observation: Official Hermes `v1.0.4` commit `3158e0779add50282a6fa69e16e4eb2a26a9a623` carries multiple git tags (`canary.20261214T150348Z-v1.0.4`, `rc.5-v1.0.4`, `v1.0.4`), causing `git describe --tags --exact-match` to return the canary alias. Inspecting `git tag --points-at HEAD` and preferring semver release tags (plus optional `--hermes-tag` with peeled SHA verification) cleanly resolves and verifies `v1.0.4`.
  Evidence: `git -C .../hermes104 tag --points-at HEAD`; preflight output in `continuation-verification/run-1797440303`.

- Observation: `RouteConfig` clamps `triage_timeout_sec` to `MIN_TRIAGE_TIMEOUT_SEC = 10`, so the Full-mode CLI timeout test against a 30-second sleeping child times out at ~10.01s rather than 1.5s, and `inbox_events` tracks close-out via `revision`, `processed_revision`, `notified_revision`, `reported_hash`, and `triaged_silent_hash` (not a `last_notified_at` column).
  Evidence: `waltz/kernel/store.py:42-59` and `continuation-verification/run-1797440556/compat-report.json` (`test_05_bounded_failure_paths_do_not_close_out_items` passed in 14.55s).

- Observation: A keyed call to `ctx.inject_message` may report that scheduling succeeded before the gateway rejects an unknown or unestablished session. The negative controls therefore verify the outcome after dispatch, without treating the scheduling receipt as a delivery receipt.
  Evidence: `compat/test_03_gateway_injection.py` and upstream `gateway/run_plugin_injection.py`.

## Decision Log

- Decision: Place all compatibility suite code under `compat/` (outside `pyproject.toml` `testpaths = ["tests"]`) with a single CLI entry point at `compat/run.py` and an operator runbook at `docs/runbooks/hermes-compatibility.md`.
  Rationale: Keeps `pytest` (default offline suite) fast and hermetically independent of upstream Hermes checkouts and Ollama while giving operators and CI reviewers one explicit command to execute the full compatibility matrix or individual gates.
  Date/Author: 2026-12-16 / Antigravity

- Decision: Require explicit pinned paths (`--hermes-src` and `--hermes-python`, or environment variables `WALTZ_COMPAT_HERMES_SRC` and `WALTZ_COMPAT_HERMES_PYTHON`) with zero fallback to PATH-selected `hermes` or live `~/.hermes`.
  Rationale: Prevents accidental contamination from a developer's live Hermes installation or mismatched release version and makes every compatibility run reproducible and auditable.
  Date/Author: 2026-12-16 / Antigravity

- Decision: Run the compatibility suite via a minimal test-only Hermes launcher script (`<workdir>/bin/hermes`) and strict `env -i`-style sanitized environment (`HERMES_DISABLE_LAZY_INSTALLS=1`, `OLLAMA_NO_CLOUD=1`, fresh `HOME`/`HERMES_HOME`/`XDG_*`, and zero ambient API keys or `.env` loading).
  Rationale: Guarantees no live credentials, no cloud inference fallback, no detached default-plugin installers, and deterministic cleanup of child processes owned by the test harness.
  Date/Author: 2026-12-16 / Antigravity

- Decision: Prove that Full-mode triage passes via the real `waltz_record_triage` tool call rather than stdout JSON fallback by monkeypatching `waltz.hermes_adapter.filter_port._extract_final_json_object` in the test only to fail if invoked, and verifying the SQLite `triage_results` row exists directly from the child process write.
  Rationale: Preserves the zero-production-change rule while giving an airtight proof that the passing Full-mode decision came from the child `hermes chat --oneshot` tool execution into the shared isolated SQLite database.
  Date/Author: 2026-12-16 / Antigravity

- Decision: Treat Webapp coverage (Acceptance Test 6) as an explicitly bounded server-side gate against real upstream `hermes_cli.web_server.app` (both `/api/plugins/hermes-waltz/*` mounting/CRUD/run-detail and `/api/desktop-plugins/*` reconciliation/listing/serving plus Node ESM syntax verification), and explicitly document headless browser DOM rendering as not covered unless a dedicated browser harness is added.
  Rationale: Honest, verifiable evidence of real upstream FastAPI mounting and desktop-plugin discovery without overclaiming live browser rendering coverage.
  Date/Author: 2026-12-16 / Antigravity

- Decision: Fail preflight immediately in `compat/run.py` if any file declared in the selected `--suite` is missing on disk, and verify `--hermes-tag` peeled commit SHA against `HEAD` when specified while preferring official release tags otherwise.
  Rationale: Prevents `--suite all` from silently omitting unimplemented test modules and prevents canary tag aliases from obscuring the official release under test.
  Date/Author: 2026-12-16 / Antigravity

## Outcomes & Retrospective

On official Hermes `v1.0.4` (`3158e0779add50282a6fa69e16e4eb2a26a9a623`), all six modules passed: lifecycle/binding (2), connector dispatch (2), gateway injection (2), wake/silence/timer (1), Ollama triage and failures (3), and Webapp (2). Pytest reported 12 passed in 199.29 seconds. The run used Ollama 0.30.7, `qwen3:4b-instruct` digest `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0`, 65,536-token context, and `q8_0` KV cache. Full Triage passed without stdout fallback. The gate does not test actual Google accounts, Discord network traffic, or rendering the Webapp sidebar in a browser. No production code or service was changed. Git publication and merge are outside this execution.

## Context and Orientation

Hermes Waltz is a standalone plugin for Hermes Agent whose core state engine lives in `waltz/kernel/` (pure Python stdlib + SQLite WAL, zero Hermes imports), Inbox source adapters live in `waltz/sources/`, Hermes runtime integration lives in `waltz/hermes_adapter/` (`plugin.py`, `connector_port.py`, `delivery_port.py`, `filter_port.py`, `db_path.py`), the FastAPI backend lives in `dashboard/plugin_api.py`, and the zero-build Webapp sidebar ESM module lives in `desktop/plugin.js`.

The default offline unit test suite lives under `tests/` (`pyproject.toml` sets `testpaths = ["tests"]`) and stubs Hermes primitives. This plan adds an opt-in compatibility suite under `compat/` that exercises the real upstream Hermes `v1.0.4` release checkout and PM-built test virtual environment directly against those six integration boundaries.

Key upstream Hermes `v1.0.4` seams exercised by the suite:

    hermes_cli.main / hermes_cli.plugin_validate      - CLI validation (`plugins validate`)
    hermes_cli.plugins / tools.registry               - Plugin discovery, 6 tools + operator skill registration, dispatch, unload
    gateway.session_context / hermes_cli.plugin_session - Implicit session_key and session_cwd binding
    tools.connectors.dispatch.dispatch_connector_call - Background-thread and asyncio.to_thread connector dispatch
    gateway.run / gateway.session_authority / plugins_injection - Real ctx.inject_message + FIFO admission authority
    agent.plugin_llm.PluginLlm.complete_structured    - Real Light-mode structured inference against loopback Ollama
    cli.py (`hermes chat --oneshot -Q --in ... -q`)   - Real Full-mode agent turn invoking waltz_record_triage
    hermes_cli.web_server / web_server_dashboard / web_routers.desktop_plugins - Real FastAPI plugin API + sidebar discovery

## Plan of Work

Work proceeds vertically across four milestones.

In Milestone 1, create `compat/__init__.py`, `compat/harness.py`, `compat/conftest.py`, `compat/run.py`, `compat/test_01_plugin_lifecycle.py`, and `compat/test_05_ollama_triage.py`. Verify preflight checks, isolated `HOME`/`HERMES_HOME`, loopback-only `ollama serve` management with deterministic child-only teardown, plugin validation/registration/unload/session-bind (with negative controls), and real Ollama Light and Full triage (with anti-fallback proof and bounded failure-path assertions).

In Milestone 2, add `compat/test_02_connector_dispatch.py` (background thread and `asyncio.to_thread` calls through `dispatch_connector_call` with HTTP transport substitution only), `compat/test_03_gateway_injection.py` (real `GatewayRunner`, `DiscordAdapter` with synthetic token and recording `send`, `SessionAuthority`, permission-off and no-human-turn negative controls, and human-session accepted injection/egress check), `compat/test_04_wake_silence_timers.py` (initial seed, synthetic change wake, unchanged `SILENT` with zero extra model calls, and durable timer across runtime reopen), and `compat/test_06_webapp_gate.py` (separate Webapp gate mounting real upstream `web_server.app` for `/api/plugins/hermes-waltz/*` CRUD/run-detail and `/api/desktop-plugins/*` discovery/read plus negative controls).

In Milestone 3, run the full compatibility suite against the provisioned Hermes `v1.0.4` checkout (`3158e0779add50282a6fa69e16e4eb2a26a9a623`) and `test-venv104/bin/python`, record all timings, model identity/digest, and per-test outcomes, and verify standard repository checks (`pytest`, `ruff check .`, `ruff format --check .`, `git diff --check`).

In Milestone 4, write `docs/runbooks/hermes-compatibility.md` with reproducible upstream tag clone and PM build instructions (`source ./activate` followed by `python -m pm.build_env --source . --out <absolute-out> --group dev --group test`), link it from `docs/README.md` and `README.md`, and finalize this ExecPlan with observed evidence.

## Concrete Steps

From the Waltz checkout root, provision the official `v1.0.4` clone and PM test environment as in the [runbook](../../runbooks/hermes-compatibility.md), using the same `$lab` directory, then run:

    "$lab/test-venv/bin/python" compat/run.py \
      --hermes-src "$lab/hermes" --hermes-python "$lab/test-venv/bin/python" \
      --hermes-tag v1.0.4 --suite all --ollama-model qwen3:4b-instruct \
      --ollama-models "$lab/models" --ollama-kv-cache-type q8_0 --workdir "$lab/results"

Run the standard offline test suite and linters:

    "$lab/test-venv/bin/python" -m pytest
    "$lab/test-venv/bin/ruff" check .
    "$lab/test-venv/bin/ruff" format --check .
    git diff --check

## Validation and Acceptance

Acceptance requires all six compatibility test modules (`test_01` through `test_06`) plus preflight to execute cleanly against Hermes `v1.0.4` (`3158e0779add50282a6fa69e16e4eb2a26a9a623`) with real local Ollama inference for Light and Full triage, zero production code changes under `waltz/`, `dashboard/`, `desktop/`, or `plugin.yaml`, zero leftover child processes, clean default `pytest` (unchanged offline testpaths), clean Ruff check/format, and clean `git diff --check`. Any baseline incompatibility discovered in Hermes Waltz or Hermes `v1.0.4` is kept as an explicit failure and documented in `Surprises & Discoveries` and `Outcomes & Retrospective`.

## Idempotence and Recovery

Every compatibility run creates a fresh isolated subdirectory under `--workdir` (or a private `TemporaryDirectory`), binds a free loopback port for its owned `ollama serve` child process, and registers `try`/`finally` plus signal cleanup to terminate only child processes it spawned. Re-running the entry point reuses cached Ollama blobs in `--ollama-models` without mutating any live `~/.hermes` state or repository files.

## Artifacts and Notes

Structured compatibility evidence (per-test outcomes, timings, Hermes commit/version, Ollama model name and digest, preflight vs compatibility error classification, and Webapp server-side vs browser coverage notes) is written to `<workdir>/run-*/compat-report.json` by `compat/run.py`.

## Interfaces and Dependencies

New files added strictly inside `hermes-waltz`:

    compat/__init__.py
    compat/harness.py
    compat/conftest.py
    compat/run.py
    compat/test_01_plugin_lifecycle.py
    compat/test_02_connector_dispatch.py
    compat/test_03_gateway_injection.py
    compat/test_04_wake_silence_timers.py
    compat/test_05_ollama_triage.py
    compat/test_06_webapp_gate.py
    docs/exec-plans/active/hermes-compatibility-suite.md
    docs/runbooks/hermes-compatibility.md

Updated documentation indexes:

    docs/exec-plans/active/README.md
    docs/README.md
    README.md

Revision note: Recorded the completed v1.0.4 baseline, clarified scheduled versus delivered gateway events, and replaced host-specific examples with portable runbook commands.
