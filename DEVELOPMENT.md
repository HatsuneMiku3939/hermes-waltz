# Hermes Waltz Developer Guide

This document covers repository architecture, multi-profile isolation, local verification, and upstream Hermes dependencies. For end-user installation and usage, see [README.md](README.md). For pull request guidelines, see [CONTRIBUTING.md](CONTRIBUTING.md).

---

## 1. Architecture and Boundaries

Hermes Waltz splits runtime code into four layers. CI enforces the `waltz/kernel/` import boundary with an AST check.

```text
hermes-waltz/
├── waltz/
│   ├── kernel/          # Pure Python stdlib + SQLite WAL (zero hermes_cli / gateway / fastapi imports)
│   ├── sources/         # Read-only Inbox adapters (5 built-in connectors, phone, generic connector/mcp/plugin)
│   └── hermes_adapter/  # Hermes PluginContext bridge, 7 tools, Two-Step Wake, light/full triage
├── dashboard/           # FastAPI backend (/api/plugins/hermes-waltz/*) and classic dashboard UI
├── desktop/             # Zero-build single-file ESM Webapp sidebar plugin (desktop/plugin.js)
├── skills/hermes-waltz/ # Bundled operator skill (SKILL.md)
├── compat/              # Pinned Hermes L2 contract tests and L3 Fake-LLM E2E suite
├── tests/               # Offline L1 unit and FastAPI TestClient tests
└── docs/                # PRDs (prd/), design docs (design/), ExecPlans (exec-plans/), AC map (testing/)
```

### Core Invariants

1. **Kernel purity:** `waltz/kernel/` imports zero modules from `hermes_cli`, `gateway`, or `fastapi`.
2. **Quiet by default:** Unchanged polls run zero LLM calls and emit zero messages. Transient triage failures record `TRIAGE_ERROR` and leave changed items uncommitted for retry on the next poll.
3. **Read-only polling and untrusted data boundaries:** Polling sources pass read-only validation at config save time and before every dispatch. External excerpts stay inside `<untrusted_external_excerpt>` delimiters.
4. **Single approval layer:** Waltz maintains no duplicate approval state machine and delegates execution approvals to the bound Hermes session policy.

---

## 2. Local Setup and Verification

Install the `dev` dependency group on Python 3.11+ and run `make check`:

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python --group dev
PATH="$PWD/.venv/bin:$PATH" make check PYTHON="$PWD/.venv/bin/python" RUFF="$PWD/.venv/bin/ruff" MYPY="$PWD/.venv/bin/mypy"
```

`make check` runs:

- `ruff check .` and `ruff format --check .`
- `mypy` (`--strict`)
- Desktop ESM checks (`node scripts/build_desktop_plugin.mjs --check`, `node --test 'desktop/tests/**/*.test.mjs'`, `node --check dashboard/dist/index.js`)
- `pytest` (L1 unit and FastAPI TestClient tests)

### Plugin Validation and Compatibility Suite

```bash
# Validate manifest, capabilities, and Catalog Rule 9 against an installed Hermes CLI
hermes plugins validate .

# Run pinned Hermes L2 contract tests and L3 Fake-LLM E2E suite
python compat/run.py --hermes-tag v1.0.8 --suite all
```

Test pyramid design and acceptance criteria traceability:

- [Test Strategy (`docs/design/010-test-strategy.md`)](docs/design/010-test-strategy.md)
- [Acceptance Criteria & Test Layer Map (`docs/testing/acceptance-criteria.md`)](docs/testing/acceptance-criteria.md)
- Search all 33 AC tags across tests: `rg '\[[A-Z]+-AC-\d{3}\]' tests/ compat/`

---

## 3. Multi-Profile (Multiplexed Gateway) Isolation

When running under `gateway.multiplex_profiles: true`, every operation binds one trusted owner profile through `waltz/hermes_adapter/profile_scope.py` without mutating process-global `os.environ["HERMES_HOME"]`. See [Multi-Profile Isolation (`docs/design/003-multi-profile-isolation.md`)](docs/design/003-multi-profile-isolation.md) for the full contract.

- **SQLite storage:** Each profile stores `waltz.db` under `<owner_home>/plugin-data/hermes-waltz/waltz.db`. Cross-profile paths, symlink escapes, and conflicting paths fail closed before opening SQLite.
- **Connector, MCP, and plugin dispatch:** Adapters enter the owner's context-local home and secret scope before dispatch. Missing credentials in a secondary profile fail closed rather than falling back to the launch profile.
- **Light and full triage:** Full triage spawns `hermes chat --oneshot` with an allowlisted environment built from an empty dict (stripping `HERMES_SESSION_*`) and pins `-p <profile>` to prevent `active_profile` hijacking.
- **Protected wake payloads:** `waltz_get_wake_payload` resolves caller ownership from `gateway.session_context:get_session_env("HERMES_SESSION_KEY", "")` and fails closed on missing or mismatched keys.

### Verified Versions and Current Limits

- **CI verified against:** Hermes Agent `v1.0.8` (`Hermes Compat & Fake-LLM E2E` job in `.github/workflows/ci.yml`). Earlier release logs live in [docs/hermes-compatibility-matrix.md](docs/hermes-compatibility-matrix.md).
- **Connector isolation mode:** Hosted connector sources currently require `plugins.isolation: in_process`.
- **Scope boundary:** Multi-profile isolation prevents accidental cross-profile reads, writes, credential leaks, and deliveries within Waltz. It does not replace OS-level user sandboxing.

---

## 4. Known Upstream Hermes Dependencies

Remaining private Hermes seams stay isolated inside `waltz/hermes_adapter/` ([upstream issue candidates](docs/upstream-issue-candidates.md)):

- Background connector dispatch (`tools.connectors.dispatch.dispatch_connector_call` -> planned proposal for `ctx.call_connector` + `connectors.read`)
- Host-isolated session key lookup (currently `gateway.session_context:get_session_env` -> planned proposal for `ctx.session_key()` under `plugins.isolation: host`)
- Declarative capability consent for `allow_gateway_injection` and background `ctx.fork_session`

---

## 5. Documentation Index

- [Documentation Index (`docs/README.md`)](docs/README.md)
- [Product Requirements (`docs/prd/README.md`)](docs/prd/README.md)
- [Architecture & Design (`docs/design/README.md`)](docs/design/README.md)
- [Coding Conventions (`docs/coding-conventions.md`)](docs/coding-conventions.md)
- [Hermes Compatibility Runbook (`docs/runbooks/hermes-compatibility.md`)](docs/runbooks/hermes-compatibility.md)
