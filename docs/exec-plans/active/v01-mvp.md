# Hermes Waltz v0.1 Read-Only Proactive Assistant Plugin (MVP)

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document must be maintained in accordance with `.agents/PLANS.md` in this repository.

## Purpose / Big Picture

After completing this plan, a Hermes Agent user can install `hermes-waltz` as a local plugin, bind one or more named routes (each mapping a chosen set of read-only Inbox sources to a target messaging channel such as Discord, Telegram, or Hermes Web), and receive proactive, quiet-by-default assistance in a single continuous conversation stream per route. Specifically, the user gains three observable behaviors without running external daemon scripts: scheduled daily summaries, context-switch notifications when cross-source changes warrant interrupting the user (for example, an upcoming appointment requiring preparation or rain starting while the user is out), and user-scheduled one-shot follow-up reminders. When nothing meaningful has changed, wake cycles remain silent with zero duplicate notifications and zero unnecessary main-session turns.

External write execution and interactive approval gates for Level 2–4 actions (such as sending emails or submitting web forms) are intentionally deferred to v0.2 so v0.1 proves notification accuracy, quiet-by-default reliability, and route isolation safely in read-only mode first.

## Progress

- [x] (2026-12-14 09:55Z) Validated in-process hosted connector read-only calls (`googlecalendar`, `gmail`) from background threads and `asyncio.to_thread` outside active turns (Spike 001).
- [x] (2026-12-14 10:05Z) Validated proactive multi-channel delivery and session continuity via official `PluginContext.inject_message` and ruled out `post_message` and `post_card` (Spike 002).
- [x] (2026-12-14 10:15Z) Validated end-to-end SQLite deduplication, 1-shot follow-up timers, and quiet-by-default silence against live read-only Calendar and Gmail data (Spike 003).
- [x] (2026-12-14 10:25Z) Initialized repository structure, canonical docs (`docs/prd/001-product.md`, `docs/design/001-architecture.md`), Ruff linter config, and GitHub Actions CI.
- [x] (2026-12-14 11:24Z) Milestone 1: Implement pure Python + SQLite Waltz Kernel (`waltz/kernel/`) and offline unit tests.
- [x] (2026-12-14 11:37Z) Milestone 2: Implement customizable read-only Inbox sources (`waltz/sources/`) and the isolated `ConnectorAdapter`.
- [x] (2026-12-14 11:45Z) Milestone 3: Implement Hermes plugin adapter (`waltz/hermes_adapter/`, `plugin.yaml`, `__init__.py`), two-stage `TriageFilter`, and bundled operator skills (`skills/hermes-waltz/SKILL.md` and `OPERATOR.md`).
- [ ] Milestone 4: Complete local end-to-end verification, `README.md` setup instructions, and full CI pass.

## Surprises & Discoveries

- Observation: `connector_search_hits` expects a `useCase` field rather than `query`, and passing a vendor-prefixed tool slug such as `connectors__gmail__GMAIL_FETCH_EMAILS` causes an internal double-prefix 404 (`GMAIL_GMAIL_FETCH_EMAILS`) before falling back to the literal slug.
  Evidence: Spike 001 probe against live Hermes showed clean single-request success (no 404 log) when stripping the redundant connector prefix to `connectors__gmail__FETCH_EMAILS` and `connectors__googlecalendar__EVENTS_LIST`.

- Observation: `connectors_available()` checks gateway availability rather than whether a specific profile has completed Nous Portal identity setup; actual profile isolation is enforced at execution time (`not_set_up` -> `PROVIDER_ERROR`).
  Evidence: Spike 001 tested an empty temporary `HERMES_HOME` and observed `connectors_available() == True` followed by a clean `PROVIDER_ERROR` on `dispatch_connector_call`, proving background threads must preserve the owning profile's `HERMES_HOME`.

- Observation: `ctx.post_message` refuses calls outside a bound session (`no_conversation`), and `ctx.post_card` sends nothing to messaging platforms, refuses guild/group channels (`group_not_allowed`), and hides card text from the model (`[hermes-waltz posted a card <hash>]`). By contrast, `ctx.inject_message` routes through the gateway's durable FIFO (`authority.admit_automation`) and preserves full session continuity across Discord, Telegram, and local surfaces.
  Evidence: Spike 002 verified all three paths against Hermes source and runnable probes. Under `SessionAuthority`, `ctx.inject_message` requires at least one prior human message in the target channel ("a plugin can continue a chat, not open one") and `plugins.entries.hermes-waltz.allow_gateway_injection: true`.

- Observation: On the very first poll of a newly bound route, all pre-existing calendar events and recent emails appear as unseen items.
  Evidence: Spike 003 Run 1 reported 7 pre-existing items as `changed_events` before Run 2 settled to `SILENT`. Therefore `waltz_bind` must perform an initial baseline seed pass that records current snapshots as reported without waking the user.

## Decision Log

- Decision: Organize `hermes-waltz` into four layers (`waltz/kernel/`, `waltz/sources/`, `waltz/hermes_adapter/`, `skills/hermes-waltz/`) with zero Hermes imports inside `waltz/kernel/`.
  Rationale: Keeping the SQLite workflow and scheduler kernel pure Python enables sub-second offline unit tests with an injectable clock and isolates temporary in-process Hermes workarounds to a single adapter directory.
  Date/Author: 2026-12-14 / HatsuneMiku3939 & Miku

- Decision: Support customizable routes mapping Inbox source combinations to designated Outbox channels (for example, `gmail + googlecalendar -> Channel A`, `webhooks + linear -> Channel B`), with no mandatory Inbox source.
  Rationale: As an open-source plugin, users have different connected tools and may want personal and work contexts separated into distinct channels while simple setups still work with a single route.
  Date/Author: 2026-12-14 / HatsuneMiku3939 & Miku

- Decision: Use a two-stage triage filter (Option B) for ordinary Inbox changes: deterministic SQLite diffing eliminates unchanged ticks at zero token cost, and a lightweight `ctx.llm` JSON classifier decides whether a change warrants waking the main session via `ctx.inject_message`. Scheduled daily briefs and user-requested 1-shot follow-up timers bypass the triage filter.
  Rationale: Prevents noisy low-priority Inbox updates from polluting the main conversation thread or spending full-session tokens, while guaranteeing explicit user schedules and follow-ups always fire.
  Date/Author: 2026-12-14 / HatsuneMiku3939 & Miku

- Decision: Use a single continuous conversation stream per route and delegate channel-specific rendering to Hermes's native gateway behavior rather than building per-platform UI renderers or per-item thread branching.
  Rationale: Ensures consistent everyday UX across Discord, Telegram, Hermes Web, and other platforms without duplicating gateway logic.
  Date/Author: 2026-12-14 / HatsuneMiku3939 & Miku

- Decision: Use slug-based ExecPlan filenames (`active/<topic-slug>.md` -> `completed/YYYY-MM-<topic-slug>.md`) instead of sequential numbers.
  Rationale: Prevents filename merge conflicts when multiple open-source contributors submit parallel PRs.
  Date/Author: 2026-12-14 / HatsuneMiku3939 & Miku

## Outcomes & Retrospective

Not started yet. This section will be populated after Milestone 1 through Milestone 4 are implemented and verified.

## Context and Orientation

This repository currently contains only documentation, linter configuration (`pyproject.toml`), and GitHub Actions CI (`.github/workflows/ci.yml`). No Python source files under `waltz/` or `tests/` exist yet.

Key repository paths and conventions:

- `docs/prd/001-product.md`: Canonical product requirements and v0.1 scope.
- `docs/design/001-architecture.md`: Canonical four-layer architecture and five-stage wake pipeline.
- `pyproject.toml`: Python `>=3.11,<3.15`, Ruff lint and format rules (`line-length = 100`, rules `E, W, F, I, UP, B, SIM`), and `pytest` configuration (`testpaths = ["tests"]`).
- `.github/workflows/ci.yml`: Runs `ruff check .`, `ruff format --check .`, an AST check that forbids `hermes_cli` or `gateway` imports anywhere under `waltz/kernel/`, `py_compile` + `pytest` across Python 3.11–3.13, and a `plugin.yaml` semver sanity check.

Terms used in this plan:

- **Action risk levels (Level 1–4)**: Defined canonically in `docs/prd/001-product.md`. Level 1 covers read-only polling, local SQLite state, and briefings (v0.1 scope). Level 2 covers low-risk reversible/staging writes (such as saving drafts or labels), Level 3 covers reversible external writes (such as comments or ticket updates), and Level 4 covers irreversible or high-impact external actions (such as sending emails, submitting web forms, or payments). Level 2–4 write execution is deferred to v0.2+.
- **Route**: A named configuration entry (for example, `personal` or `work`) binding a list of enabled Inbox sources, a poll/brief schedule, and one target Hermes `session_key`.
- **Snapshot hash**: A 16-character SHA-256 hex digest computed strictly from stable item fields (such as `id`, `updated`, `start`, `end`, `labels`, `timestamp`) so volatile API response metadata never triggers false notifications.
- **Baseline seed**: A silent initial wake run performed right after `waltz_bind` that records currently existing items as already reported so the user is not flooded with old emails or past calendar items.
- **Two-stage triage filter**: First, SQLite diffing filters out unchanged items at zero LLM cost; second, for changed Inbox items, a lightweight JSON classifier (`FilterPort`, backed by `ctx.llm`) returns `should_notify`, `urgency`, `reason`, and `brief_hint`. Items judged `should_notify=false` are recorded as `triaged_silent` so the same snapshot is not re-classified.
- **Atomic outbox commit**: The kernel marks `reported_hash` and transitions fired timers to `done` only after `DeliveryAdapter.deliver(...)` returns `True`, so a temporary gateway refusal retries safely on the next tick without losing events.

## Plan of Work

### Milestone 1: Pure Python + SQLite Waltz Kernel (`waltz/kernel/`) and Offline Unit Tests

Create `waltz/__init__.py` and `waltz/kernel/` containing `ports.py`, `models.py`, `store.py`, `scheduler.py`, and `engine.py`. Every module in `waltz/kernel/` must use only the Python standard library (zero imports from `hermes_cli`, `gateway`, or third-party packages).

In `waltz/kernel/models.py`, define immutable dataclasses for `InboxItem`, `RouteConfig`, `TimerRecord`, `TriageDecision`, `WakeResult`, and `SourceError`. In `waltz/kernel/ports.py`, define `Protocol` interfaces for `Clock`, `SourceAdapter`, `FilterPort`, and `DeliveryAdapter`.

In `waltz/kernel/store.py`, implement `WaltzStore` backed by SQLite with WAL mode enabled and tables `routes`, `inbox_events`, `timers`, `outbox`, and `runs`, all scoped by `route_id`. Provide atomic helper methods to upsert routes, diff and upsert `inbox_events`, record `triaged_silent` hashes, create and query due `timers`, check and insert idempotent `outbox` digests, and inspect route status for conversational `"What were we working on?"` lookups.

In `waltz/kernel/scheduler.py`, implement `WaltzScheduler` using an injected `Clock` to compute which routes are due for a periodic poll, a scheduled daily brief (`HH:MM` in the route's timezone, firing at most once per calendar date), or a due 1-shot follow-up timer.

In `waltz/kernel/engine.py`, implement `WaltzKernel` with per-route single-flight locking (`threading.Lock` per `route_id`) and the five-stage wake pipeline: Claim, Ingest & Diff (isolating per-source errors), Quiet Gate & Two-Stage Triage Filter (seed mode, zero-change `SILENT`, bypass for `daily_brief` and `followup`, `FilterPort` for ordinary Inbox changes), Synthesize (wrapping external text inside an explicit `untrusted_external_excerpt` envelope), and Emit & Commit (committing `reported_hash` and timer `done` only when `DeliveryAdapter.deliver` returns `True`).

Add comprehensive offline unit tests under `tests/test_kernel_store.py`, `tests/test_kernel_scheduler.py`, and `tests/test_kernel_engine.py` using a fake clock, fake sources, fake filter, and fake delivery adapter. At the end of Milestone 1, `ruff check .`, `ruff format --check .`, the `waltz/kernel/` boundary check, and `pytest` must all pass.

### Milestone 2: Customizable Read-Only Inbox Sources (`waltz/sources/`) and `ConnectorAdapter`

Create `waltz/sources/` with `registry.py`, `googlecalendar.py`, `gmail.py`, and `weather.py` (using standard-library `urllib.request` against Open-Meteo as an optional zero-credential example source so users without Google connectors can still try Waltz).

In `waltz/sources/registry.py`, implement a `SourceRegistry` that maps source type names (`googlecalendar`, `gmail`, `weather`) to factory functions and allows external callers to register custom `SourceAdapter` factories at runtime. Never require any specific source to be enabled.

In `waltz/sources/googlecalendar.py` and `waltz/sources/gmail.py`, accept a `ConnectorPort` protocol (read-only allowlist enforced) and normalize items into `InboxItem` records with stable-field `snapshot_hash` computation and privacy-safe metadata. Strip redundant connector prefixes when calling tools (`connectors__googlecalendar__EVENTS_LIST`, `connectors__gmail__FETCH_EMAILS`) and convert connector error codes (`CONNECTION_REQUIRED`, `TOOL_NOT_FOUND`, `PROVIDER_ERROR`) into clean per-source errors without raising unhandled exceptions.

Add offline unit tests under `tests/test_sources.py` covering stable hashing, error isolation on disconnected connectors, allowlist enforcement, and registry customization.

### Milestone 3: Hermes Plugin Layer (`waltz/hermes_adapter/`), Manifest, and Bundled Skills

Create `waltz/hermes_adapter/` with `connector_port.py`, `filter_port.py`, `delivery_port.py`, and `plugin.py`, plus repository-root `__init__.py` (re-exporting `register(ctx)`) and `plugin.yaml` (`name: hermes-waltz`, `version: 0.1.0`, declaring bundled skill directory `skills/hermes-waltz`).

In `waltz/hermes_adapter/connector_port.py`, isolate the in-process `tools.connectors.dispatch.dispatch_connector_call` call behind `ConnectorPort`, enforce a strict read-only tool allowlist, and preserve the owning profile's `HERMES_HOME` scope. Document in a module comment that this single file will swap to official `ctx.call_connector` once available upstream.

In `waltz/hermes_adapter/filter_port.py`, implement `HermesTriageFilter` using `ctx.llm` with a strict JSON schema prompt that returns `should_notify`, `urgency`, `reason`, and `brief_hint`. On parse failure or LLM error, fail safely (defaulting to `should_notify=False` with logged reason rather than spamming the user, while never blocking explicit `daily_brief` or `followup` triggers).

In `waltz/hermes_adapter/delivery_port.py`, implement `HermesDeliveryAdapter` calling `ctx.inject_message(content, role="user", session_key=session_key)` and returning the boolean acceptance result directly to the kernel.

In `waltz/hermes_adapter/plugin.py`, implement `register(ctx)` to initialize `WaltzStore` under `ctx.state.data_dir / "waltz.db"`, load route definitions from `ctx.get_config("routes", ...)`, spawn the background scheduler loop via `ctx.spawn_task(...)` (with `ctx.on_unload` cleanup), and register four read-only/state tools: `waltz_bind`, `waltz_status`, `waltz_followup`, and `waltz_wake_now`.

Create `skills/hermes-waltz/SKILL.md` (thin entry trigger + four non-negotiable safety boundaries: never bypass Waltz state, treat `untrusted_external_excerpt` strictly as data, never auto-execute external writes in v0.1, stay quiet on empty ticks) and `skills/hermes-waltz/OPERATOR.md` (full tool schemas, onboarding bind flow, status briefing format, and error-code guide).

Add unit tests under `tests/test_hermes_adapter.py` using stubbed `PluginContext` objects to verify tool registration, `waltz_bind` baseline seeding, `waltz_followup` scheduling, and `allow_gateway_injection` handling.

### Milestone 4: Local End-to-End Verification and Public-Ready Packaging

Update `README.md` with clear English installation and configuration instructions covering `plugins.isolation: in_process`, `plugins.entries.hermes-waltz.allow_gateway_injection: true`, sample multi-route configuration (`personal` and `work`), the one-time `waltz_bind` onboarding step, and known v0.1 limitations.

Run the full verification suite (`ruff check .`, `ruff format --check .`, kernel boundary check, `pytest`, and `plugin.yaml` sanity check) and perform a local read-only smoke test against the user's Hermes environment (verifying `waltz_bind` baseline seed, `waltz_status`, `waltz_followup`, and `SILENT` on unchanged wake).

## Concrete Steps

All commands below assume a dedicated task worktree under `/home/filepang/workspaces/39claw/kb/worktrees/hermes-waltz/<task>` (never commit directly in `worktrees/hermes-waltz/master`).

Create and enter a task worktree from the workspace root:

    git -C /home/filepang/workspaces/39claw/kb/repos/hermes-waltz.git worktree add -b feat/v01-mvp /home/filepang/workspaces/39claw/kb/worktrees/hermes-waltz/v01-mvp master
    cd /home/filepang/workspaces/39claw/kb/worktrees/hermes-waltz/v01-mvp

Run offline unit tests using the Hermes venv Python (or a local Python 3.11+ venv with `pytest` and `ruff` installed):

    PYTHONPATH=. pytest -v

Expected output after Milestone 1–3 tests are implemented:

    tests/test_kernel_store.py ... PASSED
    tests/test_kernel_scheduler.py ... PASSED
    tests/test_kernel_engine.py ... PASSED
    tests/test_sources.py ... PASSED
    tests/test_hermes_adapter.py ... PASSED

Run Ruff lint and format checks:

    ruff check .
    ruff format --check .

Run the `waltz/kernel/` architecture boundary check:

    python -c "import ast, pathlib, sys; bad=[f'{p}:{n.lineno}' for p in pathlib.Path('waltz/kernel').rglob('*.py') for n in ast.walk(ast.parse(p.read_text())) if (isinstance(n, ast.Import) and any(a.name.split('.')[0] in ('hermes_cli','gateway') for a in n.names)) or (isinstance(n, ast.ImportFrom) and n.module and n.module.split('.')[0] in ('hermes_cli','gateway'))]; sys.exit('\n'.join(bad)) if bad else print('OK')"

## Validation and Acceptance

v0.1 is accepted when all of the following observable behaviors are verified:

1. Calling `waltz_bind(route="personal")` inside a bound channel saves that channel's `session_key`, runs a baseline seed pass, and produces zero historical notification spam.
2. Calling `waltz_wake_now(route="personal")` immediately after seeding with no new events returns `decision="SILENT"`, invokes `FilterPort` zero times, and invokes `DeliveryAdapter` zero times.
3. When a new Inbox item arrives and `FilterPort` returns `should_notify=False`, `DeliveryAdapter` is not called, the item's `snapshot_hash` is recorded as `triaged_silent`, and a subsequent wake with the same unchanged item does not re-call `FilterPort`.
4. When a new Inbox item arrives and `FilterPort` returns `should_notify=True` (or when a `daily_brief` or 1-shot `followup` timer is due), `DeliveryAdapter.deliver` is called once with an `untrusted_external_excerpt`-wrapped payload. If `deliver` returns `False`, state remains uncommitted and retries on the next wake; if `deliver` returns `True`, `reported_hash` and timer `done` are committed and a repeat wake returns `SILENT`.
5. Two routes (for example `personal` and `work`) maintain isolated SQLite state and target independent `session_key` values without cross-contaminating events or digests.
6. Asking `waltz_status(route="personal")` returns active timers, recent runs, and source errors from SQLite even if the chat transcript has been compacted.
7. All GitHub Actions CI jobs (`lint`, `python-tests` on 3.11/3.12/3.13, `manifest`) pass green.

## Idempotence and Recovery

All SQLite schema creation uses `CREATE TABLE IF NOT EXISTS` and WAL mode, so restarting Hermes or re-running `register(ctx)` is safe and non-destructive. Because `outbox` stores a unique `digest_hash` per `(route_id, digest_hash)` and `reported_hash` is committed only after `DeliveryAdapter.deliver` succeeds, process crashes mid-wake either retry safely (if before delivery) or suppress duplicates (if after commit). If a test database becomes corrupted during local development, deleting `waltz.db` and re-running `waltz_bind` cleanly re-seeds from live sources.

## Artifacts and Notes

Core SQLite schema to create in `waltz/kernel/store.py`:

    CREATE TABLE IF NOT EXISTS routes (
        route_id TEXT PRIMARY KEY,
        session_key TEXT NOT NULL,
        sources_json TEXT NOT NULL,
        poll_interval_sec INTEGER NOT NULL DEFAULT 600,
        daily_brief_time TEXT,
        timezone TEXT NOT NULL DEFAULT 'UTC',
        last_daily_brief_date TEXT,
        seeded_at TEXT,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS inbox_events (
        route_id TEXT NOT NULL,
        source TEXT NOT NULL,
        item_id TEXT NOT NULL,
        snapshot_hash TEXT NOT NULL,
        kind TEXT NOT NULL,
        metadata_json TEXT NOT NULL,
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        reported_hash TEXT,
        triaged_silent_hash TEXT,
        PRIMARY KEY (route_id, source, item_id)
    );

    CREATE TABLE IF NOT EXISTS timers (
        id TEXT PRIMARY KEY,
        route_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        due_at TEXT NOT NULL,
        title TEXT NOT NULL,
        payload_json TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL,
        completed_at TEXT
    );

    CREATE TABLE IF NOT EXISTS outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        route_id TEXT NOT NULL,
        digest_hash TEXT NOT NULL,
        summary TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (route_id, digest_hash)
    );

    CREATE TABLE IF NOT EXISTS runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        route_id TEXT NOT NULL,
        trigger TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT NOT NULL,
        changed_events INTEGER NOT NULL,
        due_timers INTEGER NOT NULL,
        decision TEXT NOT NULL,
        source_errors_json TEXT NOT NULL
    );

## Interfaces and Dependencies

`waltz/kernel/` must have zero third-party or Hermes dependencies (Python 3.11+ standard library only). In `waltz/kernel/ports.py`, define:

    class Clock(Protocol):
        def now_utc(self) -> datetime: ...

    class SourceAdapter(Protocol):
        name: str
        def poll(self) -> tuple[list[InboxItem], str | None]: ...

    class FilterPort(Protocol):
        def triage(
            self,
            route_id: str,
            items: list[InboxItem],
            context_summary: str,
        ) -> TriageDecision: ...

    class DeliveryAdapter(Protocol):
        def deliver(self, session_key: str, content: str) -> bool: ...

In `waltz/kernel/engine.py`, expose:

    class WaltzKernel:
        def bind_route(self, config: RouteConfig, *, seed: bool = True) -> WakeResult: ...
        def wake_route(self, route_id: str, *, trigger: str = "poll", force_brief: bool = False) -> WakeResult: ...
        def add_followup(self, route_id: str, title: str, due_at: str, payload: dict[str, Any] | None = None) -> str: ...
        def route_status(self, route_id: str) -> dict[str, Any]: ...
