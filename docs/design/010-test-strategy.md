# 010 — Test Strategy, Pyramid, and Lightweight AC Mapping

## Purpose

This document defines the test pyramid for Hermes Waltz, the layer-assignment rules for requirements and acceptance criteria (AC), and the boundary for deterministic Fake-LLM End-to-End (E2E) testing and CI gating.

Related documents:
- [Design 001 — Kernel & Plugin Architecture](001-architecture.md)
- [Design 002 — Vanished Item Detection & Bounded Refetch](002-vanished-item-refetch.md)
- [Design 003 — Multi-Profile Isolation](003-multi-profile-isolation.md)
- [Design 005 — Unreachable Channel Warnings & Clean Route Re-binding](005-unreachable-channel-and-rebind.md)
- [Design 006 — Security Model & Trust Boundaries](006-security-model.md)
- [Hermes Compatibility Runbook](../runbooks/hermes-compatibility.md)

---

## 1. Test Pyramid

Waltz separates pure-Python kernel logic from Hermes runtime adapters. Tests mirror that split across three layers, ordered from cheapest to most expensive.

| Layer | Suite Location | Execution Environment | Target Runtime | Primary Responsibility |
| --- | --- | --- | --- | --- |
| **L1. Unit & Kernel** | `tests/waltz/`, `tests/dashboard/` | Pure Python, temporary SQLite, `FakeClock`, in-memory port stubs | Milliseconds per test | Deterministic state transitions, ingestion/lifecycle rules, TTL and backoff math, Quiet Hours, time/all-day contracts, formatting, Dashboard API validation |
| **L2. Adapter & Host Contract** | `compat/` contract tests (`test_01` to `test_06`) | Real pinned Hermes checkout in an isolated profile, simulated external I/O | Seconds per test | Plugin discovery/lifecycle, Rule 9 & Doctor checks, connector HTTP wire contract, `SessionAuthority` FIFO admission, profile/socket isolation, Webapp gate |
| **L3. E2E (Fake LLM)** | `compat/` E2E suite | Fake Connector + Real Waltz (`Scheduler`, `Kernel`, SQLite WAL) + Real Hermes Agent + Loopback Fake LLM + Recording Channel | Few seconds per scenario | Multi-boundary user journeys and cross-boundary failure recovery that L1 and L2 cannot verify in isolation |

### Layer Boundary Rule

Default every new acceptance criterion to **L1**. Promote an AC to **L2** or **L3** only when lower layers cannot observe the failure mode:

- **Promote to L2** when correctness depends on real upstream Hermes code: plugin registration, `dispatch_connector_call` serialization, `ctx.inject_message` admission, `IsolatedSessionsGateway` ownership, or Webapp sidebar discovery.
- **Promote to L3 (E2E)** when correctness depends on multiple real boundaries working together in one flow: connector polling -> kernel state transition -> triage orchestration -> two-step wake pointer injection -> real Hermes `AIAgent` calling `waltz_get_wake_payload` -> final message delivery to the bound channel, or recovery across those boundaries after an error.

Do not place long-horizon time progression (6-hour outbox TTL, 24h/7d stats windows, exponential backoff curves, minute-level Quiet Hours edges) or formatting permutations in L3. Keep those in L1 with `FakeClock`.

---

## 2. Scope Discipline: Lightweight AC Mapping, Not Exhaustive RTM

Full Requirements Traceability Matrices (RTMs) that assign IDs to every paragraph and UI label create maintenance drag in a small, fast-moving repository. Waltz uses a **lightweight AC mapping** focused on core behavioral invariants.

### What Belongs in the AC Map

Keep the map concise without enforcing an arbitrary numeric cap. Add an AC whenever a regression would violate a core invariant, and leave out everything else:

1. **Data integrity:** item loss, duplicate notifications, uncommitted triage state, or broken vanished/deleted handling.
2. **Attention safety:** silent-by-default baseline violations, infinite retry/notification loops, or missed urgent wakes.
3. **Security and isolation:** read-only polling enforcement, multi-profile boundary leaks, or unauthorized channel injection.
4. **Cross-boundary protocols:** two-step wake pointer -> `waltz_get_wake_payload` consumption, `waltz_record_triage` SQLite ledger handoff, or unreachable-channel rebind.

### What Stays Out of the AC Map

- Minor UI copy, layout tweaks, or CSS details.
- Exhaustive boundary-value permutations (covered directly in L1 unit tests).
- Internal refactoring details that do not change external behavior.

### ID Scheme and Document Layout

- **PRD Requirements (`docs/prd/001` to `004`):** Use stable domain prefixes instead of document numbers so IDs survive document reorganization.
  - Format: `<DOMAIN>-NNN` (examples: `BIND-001`, `SRC-001`, `TRG-001`, `WAKE-001`, `TMR-001`, `BRIEF-001`, `UI-001`, `SEC-001`).
- **Acceptance Criteria (`docs/testing/acceptance-criteria.md`):** Keep one concise table mapping each AC to its lowest-cost test layer.
  - Format: `<DOMAIN>-AC-NNN` (examples: `WAKE-AC-001`, `TRG-AC-002`).
  - Columns: `AC ID | Req ID | Acceptance Criterion | Layer (L1/L2/L3) | Verification`.
- **Anti-rot rule:** Point `Verification` to test file paths (or grep-friendly `[<DOMAIN>-AC-NNN]` tags in test docstrings), not brittle function names. Update the AC table only when a core behavioral contract changes.

L3 E2E scenarios derive directly from the subset of rows assigned to `L3` in `docs/testing/acceptance-criteria.md`.

---

## 3. Fake LLM Boundary and Removal of Real Ollama Backend

Evaluating how well a real LLM interprets prompts or tool schemas belongs to the model layer, not Waltz. Running real local Ollama inference (`--ollama-backend real`, `LoopbackOllamaServer`, model pulls, and `num_ctx`/`kv_cache` tuning) adds gigabytes of setup, minutes of latency, and model-induced flakiness without proving Waltz protocol correctness.

### Decisions

1. **Single deterministic inference backend:** Standardize `compat/` on the loopback Fake LLM HTTP server (extending `compat/harness/fake_ollama.py`) and remove `--ollama-backend real`, `LoopbackOllamaServer`, and real-Ollama CLI flags.
2. **Request-driven matching over brittle turn indexes:** Route `/v1/chat/completions` responses by request shape and content (offered `tools`, `response_format`, wake pointer regex parsing `outbox_id=(\d+)`, and `role == "tool"` results) rather than fragile positional turn lists.
3. **Explicit fault injection:** Provide a small fault-injection hook on the Fake LLM server (HTTP 500, malformed JSON, timeout delay) to test `TRIAGE_ERROR` uncommitted-state and retry recovery deterministically.
4. **Fail loud on unexpected traffic:** Reject malformed or unmatched requests with HTTP 400 and record diagnostic errors instead of returning silent fallbacks.
5. **Streaming support as needed:** Verify whether real `GatewayRunner._handle_message_with_agent` sends `stream=true`; if it does, support minimal SSE responses on the loopback server rather than bypassing the real agent path.

### E2E Execution Cost Control

- Reuse one session-scoped Fake LLM server per pytest run with per-test counter/fault reset.
- Run most L3 scenarios in `light` triage mode (in-process) so each scenario completes in a few seconds.
- Keep `full` triage mode (`hermes chat --oneshot` subprocess + `IsolatedSessionsGateway`) to the minimal L3 scenarios that specifically verify subprocess tool-call ledger handoff and ephemeral session cleanup.

---

## 4. CI Gate Policy

Because L2 and L3 run with zero secrets, zero live external APIs, and deterministic loopback fixtures, `compat/` runs as part of the required GitHub Actions gate in this public repository.

Jobs run in fail-fast cost order so cheap static checks block heavier suites early, and a final static aggregator job (`ci-gate`, check name `CI Required Checks`) feeds `master` branch protection so future Python or Hermes matrix version bumps do not break required-check matching.

| Stage | Gate | Trigger | Scope | Status |
| --- | --- | --- | --- | --- |
| **1 (Fast)** | **Lint, Manifest & JS/Site Checks** (`lint`, `manifest`, `dashboard-js`) | PR & push to `master` | `ruff`, `mypy --strict`, zero Hermes imports in `waltz/kernel/`, `plugin.yaml`, desktop/site syntax and tests | Required (via `CI Required Checks`) |
| **2 (L1)** | **L1 Offline Unit Suite** (`python-tests`) | After Stage 1 | `pytest` on `tests/` (Python 3.11, 3.12, 3.13) | Required (via `CI Required Checks`) |
| **3 (L2 + L3)** | **L2 + L3 Compat E2E** (`compat-e2e`) | After Stage 2 | Pinned Hermes release matrix (`actions/cache` for upstream venv) + `compat/run.py --suite all` | Required (via `CI Required Checks`) |
| **4 (Gate)** | **`CI Required Checks`** (`ci-gate`) | After Stages 1–3 (`!cancelled()`) | Static branch-protection aggregator verifying all stages succeeded | Required on `master` |
| **Manual** | **Upstream Hermes Release Check** | Manual (`workflow_dispatch`) | Target upcoming/latest Hermes release tag (`inputs.hermes_tag`) | Advisory |

---

## 5. Non-Goals

- Benchmarking real LLM prompt comprehension, reasoning quality, or latency.
- Introducing cross-process virtual clocks (`FileClock`) for E2E tests.
- Replacing L1 unit tests with L3 E2E tests.
- Building automated RTM tooling or enforcing 100% PRD sentence-to-test traceability.
