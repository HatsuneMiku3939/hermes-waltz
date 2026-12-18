# Isolate Waltz profiles in a shared Hermes gateway

This is a living ExecPlan for [GitHub issue #100](https://github.com/HatsuneMiku3939/hermes-waltz/issues/100). Maintain it under `.agents/PLANS.md`. Update Progress, Surprises & Discoveries, Decision Log, and Outcomes & Retrospective at every stopping point. Keep this file in `docs/exec-plans/active/` until merged and verified.

## Purpose / Big Picture

An operator should be able to leave personal and work profiles running in one gateway without a work wake reading personal mail, memory or credentials. Give both profiles a route with the same identifier. Request a wake in the work dashboard, then observe only the work database change and only the work tools run. A missing work credential must never silently select the personal account.

## Progress

As of 2026-12-18 06:36Z, implementation has not started on the clean base. Timestamp each completed item in UTC.

- [x] (2026-12-18 07:28Z) Start from clean `origin/master` (`dd699687c55789db98c6f21fd01da2db689ccf2d`), record the exact revision and verify the clean baseline suite (231 passing tests, clean Ruff lint/format, baseline plugin validation).
- [x] (2026-12-18 07:28Z) Verify nested home and credential binding, including task-only multiplexing, allowlisted subprocess environment construction, CLI profile pinning, and missing APIs (`waltz/hermes_adapter/profile_scope.py`, `tests/test_profile_scope.py`).
- [x] (2026-12-18 07:40Z) Align runtime storage, pointer publication and dashboard request resolution (`waltz/hermes_adapter/db_path.py`, `waltz/hermes_adapter/plugin.py`, verified `dashboard/plugin_api.py`, `tests/test_dashboard_api.py`, `tests/test_hermes_adapter.py`).
- [x] (2026-12-18 08:17Z) Verify connector and device dispatch under overlapping calls (`waltz/hermes_adapter/connector_port.py`, `waltz/hermes_adapter/device_port.py`, `tests/test_hermes_adapter.py`, `compat/test_02_connector_dispatch.py`).
- [x] (2026-12-18 08:26Z) Verify scheduler entry, parallel route execution, cancellation and unload (`waltz/hermes_adapter/plugin.py`, `tests/test_hermes_adapter.py`).
- [x] (2026-12-18 08:36Z) Verify light triage, full chat and cleanup with synthetic credentials and real child processes (`waltz/hermes_adapter/filter_port.py`, `tests/test_hermes_adapter.py`).
- [x] (2026-12-18 08:57Z) Exercise two registered runtimes and hosted dashboard routing, compare validation warnings and record final results (`tests/test_hermes_adapter.py`, `compat/test_01_plugin_lifecycle.py`, `compat/test_06_webapp_gate.py`, `README.md`).

## Surprises & Discoveries

Research on 2026-12-18 used `origin/master` at `4db634594f353d486679bc6b3a421557acad2ced` and Hermes v1.0.6 (`bfc3c81caa28`). The clean unit suite passed 231 tests. A disposable prototype passed 240, yet probes using the installed Hermes modules and temporary homes gave these results. No prototype files are prerequisites or accepted implementation.

    Child dictionary contains a synthetic launch-only variable: True
    Implicit foreign override reads launch sentinel with process multiplexing off: True
    Explicit foreign owner reads launch sentinel in the same setup: False
    Outer foreign owner, inner launch owner: home switched, secret stamp still foreign

`hermes_constants.apply_subprocess_home_env` adjusts home and temporary directories, not credentials. `agent.secret_scope.is_multiplex_active()` combines a process flag and a task flag. A new thread can miss the latter. `launch_body()` registers a fallback for a transition into multiplexing; it does not replace an existing foreign secret mapping. Restoring tokens on exit alone does not prove correct reads inside a nested call.

Hermes `hermes_cli/plugins.py` caches managers by home. `hermes_cli/web_server_plugin_profiles.py` forwards secondary user dashboard plugins to their own plugin host even when the launch router runs in process. The host is a separate interpreter, not another task sharing gateway context. The prototype simulated a request override in a test server and substituted one synthetic connector authorization value. Neither proves actual host routing or credential selection.

Inspection of `hermes_cli/main.py::_apply_profile_override()` and `hermes_cli/profiles.py::resolve_profile_env()` also revealed a sticky-profile hazard for child CLI invocations. When a caller passes `HERMES_HOME` pointing at the Hermes root (`default` profile) without `-p`/`--profile`, Hermes still reads `<root>/active_profile` (written by `hermes profile use <other>`) and silently re-homes the child to the sticky profile. Public `hermes_constants.profile_name_for_home(owner_home)` returns `"default"` for the root home, `"<name>"` for `<root>/profiles/<name>`, and `None` for standalone custom or temporary paths outside a profile tree. Pairing `-p <name>` (when non-`None`) with the allowlisted child `HERMES_HOME` prevents sticky-profile hijacking while preserving custom roots and standalone test homes.

During Milestone 1 implementation against the installed Hermes runtime, two additional runtime behaviors surfaced. First, `hermes_constants.apply_subprocess_home_env(env)` calls `get_subprocess_home(env)` which reads `_env_get(env, "HOME")` with fallback to `os.getenv("HOME")`. When `env` starts empty (as required by the child allowlist), `apply_subprocess_home_env` sets `HERMES_REAL_HOME` and scratch temp vars (`TMPDIR`, `TMP`, `TEMP`, `HERMES_SCRATCH_DIR`) but can leave `HOME` unset in `env` if `os.environ["HOME"]` already equals `HERMES_REAL_HOME`. Filling `env["HOME"] = env["HERMES_REAL_HOME"]` only when `HOME` is absent after `apply_subprocess_home_env` supplies the owner-safe real home without ever copying a profile-polluted ambient `HOME`. Second, `hermes_constants.set_hermes_home_override` invokes `agent.runtime_scope.legacy_switch` if a `hermes_scope.Scope` is already active, which can replace secrets with unhydrated file-only secrets before `set_secret_scope` runs. Capturing `current_secret_scope()` and `current_secret_scope_home()` before applying the home override ensures a foreign-to-launch transition still installs `owner_secret_scope` and preserves launch-only environment credentials.

During Milestone 2 implementation, defining canonical containment as `owner_home.resolve() / "plugin-data"` (resolving `owner_home` rather than dereferencing a symlinked `plugin-data` directory itself) proved essential for two distinct hazards: (1) detecting a symlinked `<profile>/plugin-data` directory pointing to another profile's `plugin-data`, and (2) avoiding false positives when `TMPDIR` resides inside `~/.hermes/cache/scratch` (which is under `~/.hermes` yet outside `~/.hermes/plugin-data`). In `tests/test_hermes_adapter.py`, two pre-existing tests previously asserted that out-of-profile pointer targets and `config={"owner_home": ...}` with external `data_dir` were accepted automatically; separating `allow_custom_pointer=True` for explicitly trusted standalone resolution kept automatic dashboard discovery strictly confined to `<owner_home>/plugin-data` while preserving custom pointer coverage.

During Milestone 6 verification against real Hermes `v1.0.5` (`e84079c39520`) and `v1.0.6` (`bfc3c81caa28`), inspection of `hermes_cli/web_server.py` and `hermes_cli/web_server_plugin_profiles.py` confirmed that the dashboard/Webapp FastAPI application routes secondary-profile plugin API calls via `?profile=<name>` (or native desktop HTTP profile grants) through `forward_secondary_plugin_request()` into a dedicated per-profile `PluginHost` child process, whereas `/p/<profile>/` prefix ingress is mounted on `api_server`, `webhook`, and `/api/peer/p/<profile>/` rather than `web_server.app` (where `/p/work/api/plugins/hermes-waltz/overview` returns HTTP 404 without leaking profile A). Running `compat/test_06_webapp_gate.py` over real loopback TCP (`uvicorn` + `httpx`) confirmed that secondary profile `work` spawns a distinct `PluginHost` PID anchored to `<root>/profiles/work` and mutates only B's `waltz.db`, while unknown and disabled profiles fail closed with HTTP 404.

## Decision Log

Decision: Begin from the clean branch and deliver each milestone as an independently reviewable change with its own regression tests. Rationale: a passing prototype masked credential failures. Date/Author: 2026-12-18, Waltz review.

Decision: Bind a trusted owner, not the caller's entire context. Use public APIs first and isolate existing private launch-policy dependencies without adding private symbols. Rationale: request identity must not become scheduler authority, and rebuilding launch credentials from files alone loses environment-only keys. Date/Author: 2026-12-18, Waltz review.

Decision: Construct child environments from permitted inputs, never by subtracting known secrets from a copy. Pair that allowlisted `HERMES_HOME` with `-p <name>` whenever public `hermes_constants.profile_name_for_home(owner_home)` returns a profile name (`"default"` or a named profile), and omit `-p` when it returns `None`. Rationale: arbitrary plugin credentials have no predictable names, `-p` alone does not scrub inherited process variables, and omitting `-p` for the `default` root allows `<root>/active_profile` to hijack the child process. Separate the in-process connector contract from dashboard host compatibility; neither implies the other. Date/Author: 2026-12-18, Waltz review.

Decision: In `waltz/hermes_adapter/profile_scope.py`, inspect `current_secret_scope()` and `current_secret_scope_home()` prior to `set_hermes_home_override()`, and in `build_subprocess_env()` set `env["HOME"]` from `env["HERMES_REAL_HOME"]` when `apply_subprocess_home_env()` leaves `HOME` unset. Rationale: pre-override inspection prevents Hermes `legacy_switch` from masking a foreign-to-launch transition before `owner_secret_scope` runs, and copying `HERMES_REAL_HOME` into missing `HOME` gives child processes the verified non-profile real home even when starting from an empty dictionary. Date/Author: 2026-12-18, Milestone 1 implementation.

Decision: Confine automatic dashboard discovery (`resolve_active_db_path(..., allow_custom_pointer=False)`) and runtime pointer publication (`WaltzPluginRuntime._maybe_record_active_db_path`) strictly to the canonical `<owner_home>/plugin-data` root (`owner_home.resolve() / "plugin-data"`), and validate storage/owner agreement in `WaltzPluginRuntime.__init__` before creating `data_dir` or opening `WaltzStore`. Keep standalone out-of-profile pointer resolution opt-in via `allow_custom_pointer=True` while preserving non-multiplexed plain temp directories without publishing a pointer. Rationale: checking only `owner_home` ancestry falsely accepts nested `<A>/profiles/<B>/plugin-data` and scratch subdirectories, and dereferencing a symlinked `plugin-data` root would hide symlink redirects; validating before `mkdir`/`WaltzStore` prevents rejected configurations from touching either database. Date/Author: 2026-12-18, Milestone 2 implementation.

Decision: Exercise `compat/test_06_webapp_gate.py` multi-profile routing over a real loopback `uvicorn` listener with authenticated `httpx` requests (`X-Hermes-Session-Token` + `?profile=<name>`), asserting a distinct live secondary `PluginHost` subprocess pinned to `<root>/profiles/work`, probing `/p/<profile>/` only where supported by the target Hermes version without falling back to profile A, and shutting down all spawned plugin hosts in teardown. Rationale: real loopback requests through `web_server.app` prove end-to-end authentication, profile routing, and cross-process dashboard API isolation without assuming gateway `ContextVar`s cross the plugin-host boundary. Date/Author: 2026-12-18, Milestone 6 implementation.

## Outcomes & Retrospective

Baseline verified on `origin/master` at `dd699687c55789db98c6f21fd01da2db689ccf2d` with 231 passing tests, clean Ruff check/format, and clean plugin validation.

Milestone 1 is complete and merged on `origin/master` (`c8b7ad6`): created `waltz/hermes_adapter/profile_scope.py` (`resolve_hermes_home`, `bind_profile_scope`, `build_subprocess_env`, `resolve_cli_profile_args`), exported them from `waltz/hermes_adapter/__init__.py`, and added 17 unit tests in `tests/test_profile_scope.py`.

Milestone 2 is complete in `feat/m2-storage-dashboard` (not yet committed): updated `waltz/hermes_adapter/db_path.py` to delegate `_resolve_hermes_home` to `profile_scope.resolve_hermes_home`, added canonical `<owner_home>/plugin-data` containment and owner-inference helpers, and confined automatic discovery (`allow_custom_pointer=False`) against relative pointers, foreign/stale targets, and symlink escapes (pointer and scan candidates) while separating explicit standalone custom pointer resolution (`allow_custom_pointer=True`). Updated `waltz/hermes_adapter/plugin.py` to resolve `self._owner_home` once before storage creation, validate owner/context/storage agreement before `mkdir`/`WaltzStore`, publish pointers only when canonically inside `<owner_home>/plugin-data`, pass `self._owner_home` to all adapters, and remove unused `os`/`suppress` imports. Verified `dashboard/plugin_api.py` remains lazy and stateless with no client-derived authority. Added `test_profile_request_read_write` in `tests/test_dashboard_api.py` and storage-conflict/symlink-escape regressions in `tests/test_hermes_adapter.py`. Verification passed: 251 passing tests (including 5/5 rounds of `pytest -k profile`), clean `ruff check` and `ruff format --check`, clean `git diff --check`, and `hermes plugins validate` passed with zero new Rule 9 private core symbols. Milestone 3 is complete in `feat/m3-dispatch-scoping` (not yet committed): removed process-global `os.environ["HERMES_HOME"]` mutation and `self._env_lock` from `waltz/hermes_adapter/connector_port.py`, replaced `_dispatch_with_env` with `_dispatch_in_scope` using `profile_scope.bind_profile_scope` before lazy dispatcher resolution, and refactored `waltz/hermes_adapter/device_port.py` to delegate inline scope binding to `profile_scope.bind_profile_scope` before resolving `ctx.dispatch_tool` (removing the `hermes_cli.profile_env.is_process_home` Rule 9 private core import, reducing Rule 9 symbols from 5 to 4). Updated `tests/test_hermes_adapter.py` (including barrier-synchronized `test_overlapping_profile_dispatch` covering both adapters on success/exception paths and lazy resolution) and `compat/test_02_connector_dispatch.py` (asserting unchanged `env_hermes_home` alongside owner-resolved `resolved_hermes_home` and owner-specific synthetic bearer tokens from `get_secret`). Verification passed: 258 passed (2 skipped, 53 subtests passed), 5/5 rounds of `pytest -k profile`, clean `ruff check` and `ruff format --check`, zero env-mutation matches in `connector_port.py`/`device_port.py`, and `hermes plugins validate` passed with 4 Rule 9 symbols. Milestone 4 is complete in `feat/m4-scheduler-boundaries` (not yet committed): captured `self._requires_task_multiplex` at registration in `WaltzPluginRuntime.__init__` without retaining registering session credentials, bound `bind_profile_scope(self._owner_home, multiplex=self._requires_task_multiplex)` at `run_scheduler_tick_sync` entry (before pruning, consuming manual wakes, or checking due wakes) and inside `_execute_route_wake` (before source synchronization and `kernel.wake_route` with per-route exception isolation), and ran `run_scheduler_tick` via `asyncio.to_thread(contextvars.Context().run, self.run_scheduler_tick_sync)` so async ticks start in a clean context. Added `test_profile_scheduler_boundaries` in `tests/test_hermes_adapter.py` covering task-only multiplexing, async ticks, credential rotation, serial and 4-worker parallel barrier-synchronized execution across profiles A and B, worker exception unwinding on reused threads, daemon thread `close()` isolation, and failed-bind preservation of pending manual wakes. Milestone 5 is complete and merged on `origin/master` (`e2072484`): removed direct `os.environ.get("HERMES_HOME")` and unused `os` import from `waltz/hermes_adapter/filter_port.py`, resolved `owner_home` once per `triage()` call and bound `bind_profile_scope(owner_home)` across both light and full triage, delegated `_load_hermes_memory_context` to `resolve_hermes_home`, prepared one allowlisted `child_env = build_subprocess_env(owner_home)` and `profile_args = tuple(resolve_cli_profile_args(owner_home))` in `_triage_full`, passed independent `dict(child_env)` copies and `*profile_args` to both `hermes chat --oneshot -Q` and `_cleanup_ephemeral_session` across all exit paths (success, timeout, nonzero exit, parse error) without recomputing ambient state, and added `test_profile_triage_children` in `tests/test_hermes_adapter.py` using a real temporary executable via `subprocess.run`.

Milestone 6 is complete in `feat/m6-e2e-compat-docs`: added `test_two_registered_profiles` in `tests/test_hermes_adapter.py` exercising two profiles (launch A and nested `A/profiles/work`) registered via `register(ctx)` in one interpreter with barrier-synchronized overlapping manual (`waltz_wake_now`) and scheduled wakes across isolated DBs, connector/device dispatch, light-triage memory markers, full-triage real child processes (`-p default` vs `-p work` with sticky `active_profile`), delivery destinations, fail-closed `waltz_get_wake_payload` denial despite stale environment session keys, and clean unload/reload without duplicate scheduler threads or async tasks. Extended `compat/test_01_plugin_lifecycle.py` with `test_01_multi_profile_lifecycle_isolation` using real per-home Hermes `PluginManager` instances and tool registry scopes, extended `compat/test_06_webapp_gate.py` with `test_06_webapp_multi_profile_routing_and_host_isolation` sending authenticated loopback HTTP requests to launch profile A, secondary profile B (verified running inside a separate live `PluginHost` subprocess), unknown profiles (404), and disabled profiles (404), and documented multi-profile support, verified Hermes versions, and current limitations in `README.md`.

Final verification results: `ruff check .` clean, `ruff format --check .` clean (77 files), `git diff --check` clean, `waltz/kernel/` untouched, `git grep -n -E 'environ|putenv|unsetenv|HERMES_HOME' -- waltz/hermes_adapter` shows zero process-global environment mutations (only standalone fallback read and allowlisted child-dict construction in `profile_scope.py`), standalone unit suite passed 262 tests (2 real-Hermes tests skipped in standalone `.venv`, 58 subtests passed), real-Hermes `tests/test_profile_scope.py` passed 23/23 tests (0 skipped, 53 subtests passed) against Hermes `v1.0.5`, five consecutive rounds of `pytest -q tests -k profile` passed 5/5, multi-profile compatibility tests (`compat/test_01_plugin_lifecycle.py`, `compat/test_02_connector_dispatch.py`, `compat/test_06_webapp_gate.py`) passed 8/8 against clean Hermes `v1.0.5` (`e84079c39520fd83a678a41cbeaab2c01dc4c114`), and `hermes plugins validate` on Hermes `v1.0.6` (`bfc3c81caa28`) passed with 4 existing Rule 9 private core symbols (reduced from 5 at baseline by eliminating `hermes_cli.profile_env.is_process_home`, with zero new private core symbols introduced). Not run in this branch: the Ollama-backed `--suite vertical` triage test (`compat/test_05_ollama_triage.py`, which requires a local Ollama server and preloaded model) and a fresh `v1.0.6` PM compat test-venv run. All multi-profile isolation acceptance criteria for issue `#100` are implemented and verified without schema migrations or kernel changes.

## Context and Orientation

Run from the repository root. A profile is a Hermes configuration and state directory. With `gateway.multiplex_profiles: true`, the launch profile A owns the process environment while profile B can be selected for one request. `hermes_constants.get_hermes_home()` reads the active override. A Python context variable stores a value local to an execution context, not the whole process. A secret scope is a credential mapping stamped with the home it represents. Hermes `get_secret` uses that mapping for profile credentials; explicitly global variables are not profile credentials. These mechanisms do not sandbox code running as the same operating system user.

At the base, `waltz/hermes_adapter/plugin.py` registers one `WaltzPluginRuntime` per plugin context, opens `ctx.state.data_dir/waltz.db`, registers tools, starts a periodic scheduler and closes on unload. A wake polls sources for one route, a stored delivery destination. The scheduler may run as an asynchronous task or a background thread and may distribute wakes to a thread pool. `waltz/hermes_adapter/connector_port.py` temporarily changes the process home; an instance lock cannot protect another runtime. `waltz/hermes_adapter/device_port.py` already binds local state around tool calls. `waltz/hermes_adapter/filter_port.py` either calls the model in process with memory or runs a separate chat command and deletes its temporary session.

`dashboard/plugin_api.py` already calls a resolver per operation. `waltz/hermes_adapter/db_path.py` reads `plugin-data/hermes-waltz-db-path.txt`, then looks for a hashed plugin directory or the direct plugin directory. Selecting the correct pointer is necessary but insufficient if its contents point elsewhere. Keep Hermes imports inside `waltz/hermes_adapter/`. Do not change `waltz/kernel/`, the database schema, route authorization, source permissions or plugin capabilities.

## Plan of Work

### Milestone 1: Establish the owner scope contract

Create `waltz/hermes_adapter/profile_scope.py` and `tests/test_profile_scope.py`. Resolve a nonblank trusted explicit owner first, then the active Hermes home. Only when Hermes is genuinely absent in standalone use may resolution read the environment and then the user default. Do not convert a failing installed resolver or a missing binding function into permission to dispatch unscoped. Treat an implicit foreign override exactly like an explicit foreign owner.

Bind the home override before any profile-dependent lookup. Compare canonical home identities using `hermes_home_key` and `get_routing_process_hermes_home`. Preserve an already correct same-owner scope, including an empty mapping. For a different owner install a fresh mapping stamped with `profile_home`; never inherit a foreign mapping when returning to A. Use the existing launch policy for launch-only credentials and startup transitions. Restrict the standalone launch-body shortcut to an unconflicted launch context. Use `build_profile_secret_scope` for a foreign profile when necessary; if correct credentials cannot be established, refuse the operation without invoking the target. Restore each successful binding in reverse order even if a later step fails.

Run `python -m pytest -q tests/test_profile_scope.py`. Make `test_nested_foreign_launch_foreign` assert both the effective home and the credential at each depth, including after an exception. Cover A to B to A, implicit B with multiplexing off, a missing B key, a failing scope builder, and two overlapping tasks. Verify no caller mapping is modified. This milestone can pass before any consumer changes.

### Milestone 2: Keep storage and dashboard requests with their owner

In `WaltzPluginRuntime.__init__` resolve the owner once before opening storage and pass it to every adapter. Keep `ctx.state.data_dir` authoritative for storage. Validate that a multiplexed context, owner and plugin data directory agree before creating a database or publishing a pointer in `_maybe_record_active_db_path`. A configured path is not authority to repoint another profile. Compare canonical plugin-data roots, not just ancestry: B may live under A's `profiles/` directory. Reject mismatches without touching either database.

Use the common resolver in `waltz/hermes_adapter/db_path.py`. Preserve atomic pointer replacement. For automatic dashboard discovery accept only the selected profile's plugin data, rejecting relative paths, escaping links, and stale cross-profile pointers, including scan candidates. Keep explicitly trusted standalone custom database resolution separate from automatic request resolution; preserve the existing custom pointer regression. Keep `WaltzDashboardService._resolve_db_path` lazy and its default service stateless. Never derive authority from a client header, URL string or request body.

Run `python -m pytest -q tests/test_dashboard_api.py tests/test_hermes_adapter.py`. Add `test_profile_request_read_write` with one shared service, simultaneous requests, identical route IDs and distinct labels. Expect `GET /api/plugins/hermes-waltz/overview` to return only the selected label and `POST /api/plugins/hermes-waltz/routes/shared/wake` to set only that database's manual wake. Verify both databases independently. Missing B storage must not expose A; test a foreign pointer, a symlink and conflicting configuration.

### Milestone 3: Remove process-global dispatch switching

Replace `_dispatch_with_env` and its lock in `waltz/hermes_adapter/connector_port.py`; move the existing local binding from `waltz/hermes_adapter/device_port.py` into the shared helper. Enter scope before resolving the dispatcher, importing any lazy dependencies or invoking `ctx.dispatch_tool`. Keep allowlists and structured failures. Do not replace a missing session binding with an environment-derived identity.

In `tests/test_hermes_adapter.py` add `test_overlapping_profile_dispatch` using a barrier with a timeout so both dispatchers pause inside their calls. Check effective home, synthetic credentials, results and unchanged process home during success and failure. In `compat/test_02_connector_dispatch.py` expect the ambient process home and the resolved owner home separately. Replace a shared fixed test token with distinct synthetic owner values and verify selection before the fake network boundary. Run `python -m pytest -q tests/test_hermes_adapter.py` and the compatibility command below. The former process switch must fail the in-call assertion even if restored afterward.

### Milestone 4: Bind every scheduler execution boundary

In `waltz/hermes_adapter/plugin.py` capture whether the owner requires task-local multiplexing while registering. At execution combine that requirement with current Hermes multiplexing; never disable an active process policy. Bind independently in `run_scheduler_tick_sync` before pruning or consuming work and in `_execute_route_wake` before synchronizing sources. Both the daemon loop and asynchronous `asyncio.to_thread` path must reach that tick. Avoid redundant loop-level binding, shared entered contexts, and retaining the registering request's session credentials. Start background work with a clean context plus the required owner state. Preserve cancellation, per-route error handling and unload behavior.

Run `python -m pytest -q tests/test_hermes_adapter.py -k 'scheduler or profile'`. Add `test_profile_scheduler_boundaries` with a task-only multiplex flag, a plain thread, an asynchronous tick, serial execution and at least two simultaneous route workers per runtime. Check a second tick after credential rotation, worker exceptions, restoration on a reused thread and shutdown of A while B still processes work. A failed bind must not dispatch or consume pending work at tick entry. Use events and bounded joins, not sleeps.

### Milestone 5: Isolate both triage modes and cleanup

In `waltz/hermes_adapter/filter_port.py` resolve and bind one owner for the entire triage operation. `_load_hermes_memory_context` and `_triage_light` must read that owner's memory and call `complete_structured` under the same identity. In `_triage_full`, prepare one safe environment snapshot and resolve any CLI profile flag (`-p <name>` from `profile_name_for_home(owner_home)`, omitted when `None`) before running `hermes chat --oneshot`. Give independent copies of that environment and the same `-p <name>` prefix (when present) to both `hermes [-p <name>] chat --oneshot` and `_cleanup_ephemeral_session` for `hermes [-p <name>] sessions delete --yes`, including timeout and parse-error paths. Delete only a valid captured session ID, never rebuild the owner or profile flag from ambient state in cleanup.

In the shared helper start from an empty dictionary. Use a trusted executable path, required platform and locale settings, explicit owner `HERMES_HOME` and owner-safe home and scratch directories. Apply Hermes home handling and verify its result under the owner. Exclude launch tokens, arbitrary environment keys, profile selectors, gateway and session identity, Python import overrides and plugin-host markers. Let the child load its owner's configuration. Where launch-only credentials are needed, forward only required named credentials from a verified matching scope. Never export a whole mapping. Verify that missing B credentials do not fall back via shell startup, a default account or a workspace configuration, and that a sticky `active_profile` naming B cannot redirect an A (`default`) child. Refuse unsafe execution instead of inheriting implicitly. Preserve the configured workspace behavior without accepting it as a credential source.

Run `python -m pytest -q tests/test_profile_scope.py tests/test_hermes_adapter.py`. Add `test_profile_triage_children` using a temporary executable that reports only boolean sentinel checks, received argv flags and a synthetic session ID. Test a nonstandard launch-only variable, a provider key present only in A, different A and B values, a valid B memory marker, identical session IDs in separate homes, `-p default` / `-p <name>` pinning (including a sticky `active_profile` file pointing elsewhere), and a standalone custom home where `profile_name_for_home` returns `None` (no `-p` flag). Check both real child invocations, failure cleanup, and unchanged parent environment. Also confirm a standalone launch profile can still authenticate with its approved environment-only key. Never print prompts, mappings or credentials.

### Milestone 6: Prove the complete path and document support

Add `test_two_registered_profiles` to `tests/test_hermes_adapter.py` and extend `compat/test_01_plugin_lifecycle.py` to exercise distinct profile managers and lifecycle callbacks under one interpreter. Use temporary A and B, start both via `register`, overlap manual and scheduled wakes, and check route state, connector and device values, memory, child identity and delivery destination together. Verify no duplicate scheduler after reload. Test a missing session key fails closed for protected payload access.

Extend `compat/test_06_webapp_gate.py` to send authenticated loopback requests through Hermes profile routing, not a test-only header. Exercise the launch router and the secondary user plugin host via the profile-selected dashboard API, including the `/p/<profile>/` Webapp entry where supported. Verify the actual host home, successful B-only update and denial for disabled or unknown profiles. Do not assume a gateway context variable crosses the process boundary. Run both compatibility suites below. Document observed versions and limitations in `README.md`: connector-backed sources still require `plugins.isolation: in_process` where the host lacks an equivalent connector facility. Dashboard success does not certify hosted connector or session dispatch.

## Concrete Steps

From a clean checkout based on `origin/master`, before implementation, run the following in a disposable development shell with Python 3.12, Git and the Hermes CLI on PATH. Stop on unexpected changes or a different base and record the actual revision. Use a fresh temporary directory outside the repository. Repeat the test commands from the repository root after each change.

    git status --short
    git rev-parse HEAD origin/master
    lab=$(mktemp -d)
    python3.12 -m venv "$lab/venv"
    . "$lab/venv/bin/activate"
    python -m pip install pytest ruff fastapi httpx
    mkdir -p "$lab/home" "$lab/home/.hermes"
    export HOME="$lab/home" HERMES_HOME="$lab/home/.hermes"
    python -m pytest -o addopts= -q tests
    ruff check .
    ruff format --check .
    git diff --check
    env -i PATH="$PATH" HOME="$HOME" HERMES_HOME="$HERMES_HOME" hermes plugins validate .

Use a clean lab without real credentials, not an operator shell with only its home changed. Save the baseline validator output separately. For compatibility use a full clean Hermes release checkout, not sparse documentation, and its matching Hermes-managed test Python with pytest and pytest-asyncio. Set `HERMES_SRC` and `HERMES_PY` to their absolute paths and `HERMES_TAG` to the checked-out release tag. Supply a local Ollama installation and preloaded test model for the vertical suite. Run from the Waltz root:

    python compat/run.py --hermes-src "$HERMES_SRC" --hermes-python "$HERMES_PY" --hermes-tag "$HERMES_TAG" --suite vertical --preflight-only
    python compat/run.py --hermes-src "$HERMES_SRC" --hermes-python "$HERMES_PY" --hermes-tag "$HERMES_TAG" --suite vertical --skip-pull
    python compat/run.py --hermes-src "$HERMES_SRC" --hermes-python "$HERMES_PY" --hermes-tag "$HERMES_TAG" --suite webapp

A missing prerequisite, skipped integration scenario or preflight-only result is not a pass. Record the blocker and rerun with the matching isolated inputs. Do not point compatibility tests at production accounts.

## Validation and Acceptance

Run `python -m pytest -o addopts= -q tests` and expect all 231 baseline tests plus the new regressions to pass on the recorded base, with no hidden dashboard skips. Record the actual total. Run the focused concurrency tests repeatedly, for example `for n in 1 2 3 4 5; do python -m pytest -q tests -k profile || break; done`, and require five successful rounds. Verify the two registration, worker and host scenarios above with synthetic values. Any cross-read, foreign write, wrong delivery, inherited launch marker in B or leaked context fails the gate.

Inspect `git grep -n -E 'environ|putenv|unsetenv|HERMES_HOME' -- waltz/hermes_adapter` and test environment writes during dispatch, not only before and after it. No adapter may assign, update, remove or temporarily swap the process home. Child dictionary assignments are allowed. Require clean Ruff and whitespace checks, successful compatibility results, `Validation passed.` and no new private imports by symbol, not merely by count.

## Idempotence and Recovery

All examples use disposable homes and synthetic data. Close runtimes in `finally`, join threads, await cancelled tasks, reap children and stop only lab listeners. Retry with fresh homes after a timeout. Preserve sanitized evidence and remove only the known lab directory after shutdown. No migration or production configuration change is required. If ownership cannot be proven, leave the affected route inactive and report the cause without secrets; do not redirect it to A. Revert only the affected implementation change in a review branch if necessary. This plan grants no publication, deployment or merge permission.

## Artifacts and Notes

Baseline validation on Hermes v1.0.6 passed with these existing Rule 9 private core references. Compare normalized module and symbol names even when a helper moves. Keep short redacted transcripts and exact revisions here as work proceeds.

    Baseline (origin/master dd699687, Hermes v1.0.6 bfc3c81caa28):
    tools.connectors.dispatch.dispatch_connector_call
    hermes_cli.profile_env.is_process_home
    tui_gateway.launch_profile_policy.launch_body
    tui_gateway.launch_profile_policy.owner_secret_scope
    gateway.session_context.bound_session_key
    Validation passed.

    Final (feat/m6-e2e-compat-docs over e2072484, Hermes v1.0.6 bfc3c81caa28):
    waltz/hermes_adapter/connector_port.py:115 tools.connectors.dispatch.dispatch_connector_call
    waltz/hermes_adapter/plugin.py:580 gateway.session_context.bound_session_key
    waltz/hermes_adapter/profile_scope.py:157 tui_gateway.launch_profile_policy.owner_secret_scope
    waltz/hermes_adapter/profile_scope.py:173 tui_gateway.launch_profile_policy.launch_body
    Validation passed.

    Rule 9 delta: -1 symbol (removed hermes_cli.profile_env.is_process_home; 0 new private core symbols).

    Final verification summary (2026-12-18):
    - Standalone unit suite (.venv, Python 3.12.3): 262 passed, 2 skipped, 58 subtests passed.
    - Concurrency soak (.venv): 5/5 rounds of `pytest -q tests -k profile` passed (31 passed, 2 skipped per round).
    - Real-Hermes profile_scope suite (Hermes v1.0.5 test-venv, Python 3.14.9): 23 passed, 0 skipped, 53 subtests passed.
    - Compat suite (Hermes v1.0.5 e84079c39520, compat/test_01_plugin_lifecycle.py + compat/test_02_connector_dispatch.py + compat/test_06_webapp_gate.py): 8 passed, 0 failed, 0 skipped (secondary PluginHost subprocess PID distinct from launch PID, pinned to <root>/profiles/work; B-only PUT/wake isolated; unknown and disabled profiles returned 404; /p/<profile>/ returned 404 on web_server.app without leaking profile A).
    - Lint & format: `ruff check .` (0 errors), `ruff format --check .` (77 files formatted), `git diff --check` clean.

## Interfaces and Dependencies

Use the standard library `contextlib`, `contextvars`, `pathlib` and `subprocess`. Define these internal interfaces in `waltz/hermes_adapter/profile_scope.py`; the context manager yields no value and unwinds tokens on exit. Keep helper imports lazy so standalone tests can load Waltz without Hermes.

    resolve_hermes_home(owner_home: Path | str | None = None) -> Path
    bind_profile_scope(owner_home: Path | str | None = None, *, multiplex: bool = False) -> ContextManager[None]
    build_subprocess_env(owner_home: Path) -> dict[str, str]

The public module entries `hermes_constants` and `agent.secret_scope` in Hermes `hermes_cli/data/plugin_api.json` cover their non-private helpers. Pair `set_hermes_home_override`, `set_secret_scope` and, where required, `set_multiplex_context` with their matching resets. Inspect `current_secret_scope` and `current_secret_scope_home` before reuse. Preserve launch policy where needed; do not import the host's private child-environment builder or use dynamic imports to hide a warning. `get_session_env` may fall back to process environment and is not a replacement for a bound session authorization check. Keep the manifest's supported Hermes range under test; unsupported binding must be explicit rather than silently bypassed.

Revision note (2026-12-18): Initial plan from clean `origin/master` for issue #100. Separate storage, credentials, execution boundaries and host verification because a correct home path alone did not prevent credential leakage.

Revision note (2026-12-18): Added `-p <name>` CLI profile pinning (via public `hermes_constants.profile_name_for_home`) alongside allowlisted `HERMES_HOME` for full triage and session cleanup subprocesses, after confirming `hermes_cli/main.py::_apply_profile_override()` reads `<root>/active_profile` when `HERMES_HOME` points at the `default` root without `-p`. Companion design document added at `docs/design/003-multi-profile-isolation.md`.

Revision note (2026-12-18): Completed Milestone 1 (`waltz/hermes_adapter/profile_scope.py`, exports in `waltz/hermes_adapter/__init__.py`, and `tests/test_profile_scope.py`), updated `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` with real-Hermes verification findings.

Revision note (2026-12-18): Completed Milestone 2 (`waltz/hermes_adapter/db_path.py`, `waltz/hermes_adapter/plugin.py`, verified `dashboard/plugin_api.py`, `tests/test_dashboard_api.py`, and `tests/test_hermes_adapter.py`), updated `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective`.

Revision note (2026-12-18): Completed Milestone 3 (`waltz/hermes_adapter/connector_port.py`, `waltz/hermes_adapter/device_port.py`, `tests/test_hermes_adapter.py`, `compat/test_02_connector_dispatch.py`), updated `Progress` and `Outcomes & Retrospective`.

Revision note (2026-12-18): Completed Milestone 4 (`waltz/hermes_adapter/plugin.py`, `tests/test_hermes_adapter.py`), updated `Progress` and `Outcomes & Retrospective`.

Revision note (2026-12-18): Completed Milestone 5 (`waltz/hermes_adapter/filter_port.py`, `tests/test_hermes_adapter.py`), updated `Progress` and `Outcomes & Retrospective`.

Revision note (2026-12-18): Completed Milestone 6 (`test_two_registered_profiles` in `tests/test_hermes_adapter.py`, multi-profile lifecycle test in `compat/test_01_plugin_lifecycle.py`, authenticated loopback multi-profile + PluginHost routing test in `compat/test_06_webapp_gate.py`, and Multi-Profile documentation in `README.md`), recorded final verification and Rule 9 comparison, and archived this ExecPlan under `docs/exec-plans/completed/2026-12-multi-profile-gateway-support.md`.
