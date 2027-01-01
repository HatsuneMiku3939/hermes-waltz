# 001 — Kernel & Plugin Architecture

## Overview

Hermes Waltz is structured around a deterministic **Waltz Kernel** (SQLite-backed workflow and scheduler engine) separated from Hermes runtime details via explicit Ports & Adapters. This keeps the core fast to test in isolation, makes Inbox sources easy to customize or contribute, and isolates temporary workarounds until upstream Hermes plugin APIs mature.

## Layered Repository Layout

```text
waltz/
├── hermes_adapter/          # All Hermes runtime coupling (Inbound + Outbound + Composition Root)
│   ├── plugin.py            # Thin Composition Root: WaltzPluginRuntime wiring + register(ctx)
│   ├── config.py            # Plugin config parsers, route normalization, source spec builder
│   ├── context_guard.py     # Bound session key lookup and profile/storage ownership guards
│   ├── tool_schemas.py      # Shared JSON tool schemas for waltz_* tools
│   ├── tools_common.py      # Shared tool helpers (error_json, session/route lookup)
│   ├── tools_config.py      # Configuration and binding tool handlers (waltz_bind, waltz_configure)
│   ├── sandbox_tools.py     # Read-only sandbox tool handlers (waltz_list_inbox, waltz_preview_triage)
│   ├── tools.py             # Inbound Tool Adapter: waltz_* tool registration and core handlers
│   ├── scheduler_runner.py  # Inbound Scheduler Driver: async + daemon-thread loops, concurrency, pruning
│   ├── connector_port.py    # Outbound Adapter: in-process read-only connector dispatch
│   ├── mcp_port.py          # Outbound Adapter: plain MCP read-only tool dispatch
│   ├── plugin_port.py       # Outbound Adapter: plugin read-only tool dispatch
│   ├── triage_prompts.py    # Light and Full triage prompt templates and parsing helpers
│   ├── filter_port.py       # Outbound Adapter: two-mode triage (light: ctx.llm + memory; full: hermes chat -Q)
│   ├── delivery_port.py     # Outbound Adapter: proactive delivery via ctx.inject_message
│   ├── db_path.py           # Active waltz.db path resolution shared between gateway and dashboard API
│   ├── profile_scope.py     # Profile and subprocess isolation guards
│   └── redaction.py         # Secret redaction for error/trace details
├── kernel/                  # Pure Python stdlib + SQLite WAL (zero hermes_cli / gateway / fastapi imports)
│   ├── models.py            # Route settings, duration parsing, remind_before, scoped rules (triage_rules / auto_actions)
│   ├── lifecycle.py         # Canonical item lifecycle normalization and active/inactive filtering
│   ├── schedule.py          # Unified timed/all-day schedule parsing, HH:MM parsing, upcoming sort keys
│   ├── formatting.py        # Shared untrusted excerpt delimiters, single-line sanitization, title/timer summaries
│   ├── ports.py             # Protocols: SourceAdapter, DeliveryAdapter, FilterPort, Clock
│   ├── wake_trace.py        # Run-trace assembly, wake-outcome recording, and triggered-reminder helpers
│   ├── scheduler.py         # Per-route poll intervals, quiet hours, daily briefs, 1-shot follow-ups, manual wakes
│   ├── ingestion.py         # Stage 2: source polling, vanished-item reconciliation, due-reminder evaluation, run_ingest_stage
│   ├── triage.py            # Stage 3: quiet gate, source-scoped rule filtering, triage context, run_triage_stage
│   ├── briefing.py          # Daily brief context collection, lookahead sorting, sanitization, coverage notes
│   ├── payload.py           # Stage 4: outbox payload_data codec, untrusted escaping, compact/full wake rendering
│   ├── sandbox.py           # Pure read-only triage context and wake payload preview orchestrator
│   ├── outbox_drain.py      # OutboxDeliverer collaborator: Stage 4/5 emission, backoff retries, expiry, render_payload
│   ├── engine.py            # Thin 5-stage WaltzKernel orchestrator (zero mixins, per-route locks, source registry)
│   └── store/               # Domain-scoped SQLite SSOT behind the WaltzStore facade
│       ├── __init__.py      # WaltzStore facade + public helper re-exports
│       ├── schema.py        # DDL, migrations, indexes, timestamp/JSON row helpers
│       ├── routes.py        # Route CRUD, seed state, daily brief date, manual wake queue, source poll state
│       ├── inbox.py         # inbox_events upsert/diff, latest-poll tracking, remind_before
│       ├── reference_context.py # Bounded SQL reference-context queries (upcoming, related, timers)
│       ├── followup_links.py# Follow-up metadata bounding and inbox item snapshot link resolution
│       ├── timers.py        # 1-shot follow-up timer persistence
│       ├── outbox.py        # Durable outbox queue, backoff retry, TTL expiry, atomic commit_delivery
│       └── runs.py          # runs ledger, triage_results ledger, trace parsing, route_status, pruning
└── sources/                 # Read-only Inbox adapters & validation
    ├── registry.py          # Config-driven source loader
    ├── connector_port.py    # Hosted connector port protocol
    ├── mcp_port.py          # Plain MCP tool port protocol
    ├── plugin_port.py       # Plugin tool port protocol
    ├── item_mapping.py      # External payload -> InboxItem mapping
    ├── tool_policy.py       # Read-only tool policy enforcement
    ├── googlecalendar.py    # Default singleEvents=True, orderBy="startTime", extra_params
    ├── gmail.py             # Default query="in:inbox is:unread", preset-bounded snippet cap (default 400 chars), extra_params
    ├── phone.py             # Phone Inbox adapters
    ├── generic_connector.py # Custom Connector adapter
    ├── generic_mcp.py       # Custom MCP adapter
    ├── generic_plugin.py    # Custom Plugin adapter
    └── validation/          # Shared strict validation for Dashboard API and waltz_configure
        ├── __init__.py      # Public validation exports
        ├── route_settings.py# Poll interval, timezone, quiet hours, brief, triage, workspace_dir
        ├── rules.py         # triage_rules and auto_actions validation
        ├── source_configs.py# Built-in source configs and deep_merge_source_configs
        ├── custom_sources.py# Custom connector, MCP, and plugin source validation
        └── apply.py         # apply_route_update orchestration

dashboard/                   # FastAPI backend (/api/plugins/hermes-waltz/*) + classic dashboard fallback
desktop/
├── src/                     # Modular .mjs sources (constants, styles, formatters, drafts, components/*, index)
├── tests/                   # Zero-dependency Node built-in unit & compliance tests (node --test)
└── plugin.js                # Deterministically assembled single-file ESM for Hermes Webapp / Desktop
scripts/
└── build_desktop_plugin.mjs # Zero-dependency Node assembly script with --check drift verification
compat/
├── harness/                 # Modular compatibility test harness (config, preflight, profile, ollama, gateway, evidence)
└── test_01..06_*.py         # Release compatibility gates
tests/                       # 1:1 mirrored offline test tree (tests/<pkg>/test_<mod>.py, pytest --import-mode=importlib)
skills/hermes-waltz/SKILL.md # Single bundled operator skill (tools, query pitfalls, wake handling, remind_before)
```

## Five-Stage Deterministic Wake Pipeline (`waltz/kernel/engine.py`)

Every wake trigger for a route — periodic poll, scheduled daily brief, 1-shot follow-up timer, or manual wake — executes the same five-stage pipeline:

1. **Claim (Per-Route Single-Flight Lock)**: Acquires a per-route lock so overlapping triggers never duplicate work or race on state transitions.
2. **Ingest, Diff, Vanished Refetch & Proximity Promotion (Error-Isolated Sources)**: Polls each `SourceAdapter` attached to the route in read-only mode. Normalizes items into stable `snapshot_hash` values (computed only from stable fields) and diffs against `inbox_events`. For first-class sources with `track_vanished: true` (default `true` for `googlecalendar` and future task/to-do sources, `false` for `gmail`), healthy non-truncated polls compare direct poll IDs against the previous poll's active set (`in_latest_poll = 1`) and perform a bounded batch read-only refetch (`refetch_items`, cap default `10`) with deterministic `deleted` / `vanished` fallbacks (see [`002-vanished-item-refetch.md`](002-vanished-item-refetch.md)). Unseen items older than `route.seeded_at` are silently absorbed (`historical_absorbed`). Unchanged items with stored `remind_before` offsets whose future timestamp enters an unfired lead-time window are deterministically promoted as `remind_due` (resetting fired offsets automatically if `snapshot_hash` changes). A failing or disconnected source records an entry in `source_errors` without blocking sibling sources.
3. **Quiet Gate & Two-Mode Triage Filter**:
   - In `seed` mode (immediately after binding a route), records current snapshots as reported and exits silently.
   - If zero changed/promoted events, zero due timers, and no scheduled brief are present, exits `SILENT` with zero LLM calls and zero gateway deliveries.
   - Scheduled daily briefs (`daily_brief`) and explicit user-scheduled 1-shot `followup` timers bypass the triage filter and proceed directly to Stage 4.
   - Ordinary Inbox changes and `remind_due` items pass through `FilterPort` with composed context (`triage_instructions` + source-matched `triage_rules` + compact summary of enabled source-matched `auto_actions`). Both `light` (`ctx.llm.complete_structured` + compact memory, no tools) and `full` (`hermes chat --oneshot -Q --in <workspace_dir>`, never `--yolo`, under the host Hermes approval policy, calling `waltz_record_triage`) record decisions into the SQLite `triage_results` ledger. Full Triage may perform optional idempotent background housekeeping when consistent with `triage_instructions`, but must never call `waltz_configure` or mutate `auto_actions`/`triage_rules`. If `notify` is `false`, the main session is not woken and the item hash is recorded as `triaged_silent` (while still persisting any `remind_before` offsets). Transient triage errors or timeouts record `TRIAGE_ERROR` and leave items uncommitted for clean retry.
4. **Synthesize & Outbox Enqueue (Payload Packaging)**: Bundles triaged targets (`selected_item_ids` when present, with safe fallback to all changed items), due timers, and route state into structured `payload_data` persisted in the SQLite Durable Outbox (`outbox` table) and synthesizes the full `[hermes-waltz]` wake payload (with external text wrapped in `<untrusted_external_excerpt>`) to record trace diagnostics (`payload_preview`, `injected_auto_actions`, `selected_event_count`). `daily_brief` wakes include `brief_instructions` and exclude `auto_actions`; non-`daily_brief` wakes include source-matched enabled `auto_actions` (wake-coupled — no separate Action-only Wake path) as `Pre-authorized Auto-Actions` under the bound session's approval policy. `auto_actions` and `triage_rules` are operator-configured policy only and must never be mutated from untrusted external data.
5. **Emit Pointer, Commit & Lazy Fetch (Two-Step Wake Delivery)**: Invokes `DeliveryAdapter` (`ctx.inject_message`) with a **compact two-line pointer trigger** referencing `outbox_id` (rather than the full multi-kilobyte payload) so Webapp and mobile chat transcripts stay readable. The pointer instructs the bound session to delegate via `delegate_task` to `waltz_get_wake_payload(outbox_id=<id>)` (with a direct-call fallback when `delegate_task` is unavailable). When `waltz_get_wake_payload` is invoked, `WaltzKernel.render_outbox_payload()` (delegated to `OutboxDeliverer.render_payload()`) enforces fail-closed session key ownership matching via `get_session_env("HERMES_SESSION_KEY", "")` (inherited by `delegate_task` children through `contextvars.copy_context()`), rejects `expired` or missing rows, and dynamically re-synthesizes the full wake payload against the current `RouteConfig.settings`. Only after `accepted == True` from `DeliveryAdapter` does the kernel mark the outbox row `sent`, commit `reported_hash`/`notified_revision`, mark fired timers `done`, and consume fired `remind_before` offsets; refused deliveries remain `pending` for bounded exponential-backoff `outbox_retry`. Every run persists a structured `trace_json` snapshot inspectable via `/routes/{route_id}/runs/{run_id}` and the Webapp Run Trace Inspector.

## Route Model (`Inbox -> Outbox`)

Each route binds:

- `route_id`: Logical name (e.g., `personal`, `work`).
- `sources`: Ordered list of enabled `SourceAdapter` instances.
- `session_key`: Target Hermes session key bound via `waltz_bind` in the user's chosen channel.
- `schedule`: Poll interval and optional daily brief schedule.

SQLite tables (`inbox_events`, `timers`, `outbox`, `runs`) are scoped by `route_id`, keeping personal and work contexts cleanly isolated while allowing single-route users to operate with minimal configuration.

## Verified Hermes Integration Boundaries (2026-12-14 Spikes)

Three local feasibility spikes validated the runtime assumptions against stock Hermes:

- **Spike 001 (`connector-adapter-inprocess` — VALIDATED)**: Under `plugins.isolation: in_process`, calling `tools.connectors.dispatch.dispatch_connector_call` from background OS threads and `asyncio.to_thread` succeeds outside any active turn for connected hosted connectors (`googlecalendar`, `gmail`). Disconnected connectors (`CONNECTION_REQUIRED`), unknown tools (`TOOL_NOT_FOUND`), and uninitialized `HERMES_HOME` profiles (`not_set_up` -> `PROVIDER_ERROR`) return structured errors cleanly. Tool names must strip redundant vendor prefixes (e.g., `connectors__gmail__FETCH_EMAILS`) to avoid an initial 404 fallback.
- **Spike 002 (`gateway-proactive-delivery` — VALIDATED via `ctx.inject_message`)**: `ctx.post_message` refuses calls outside a bound session (`no_conversation`), and `ctx.post_card` is Desktop/Webapp display-only, DM-only (`group_not_allowed`), and hides card text from the model. `ctx.inject_message(content, session_key=...)` is the official multi-channel path: it routes through the gateway's durable FIFO and live platform adapter, preserving full session continuity when the user replies. Requires `plugins.entries.hermes-waltz.allow_gateway_injection: true` and at least one prior human message in the target channel (satisfied naturally by `waltz_bind`).
- **Spike 003 (`sqlite-wake-synthesize-quiet` — VALIDATED)**: End-to-end 4-run validation against live read-only Calendar and Gmail data confirmed unified cross-source digests on Run 1, zero-token `SILENT` on unchanged Run 2, 1-shot follow-up firing on Run 3, and `SILENT` recovery on Run 4.

## Planned Upstream Hermes Proposals

File concrete upstream feature proposals on `NousResearch/hermes-agent` and migrate off private imports once official APIs land:

1. Official capability-gated `PluginContext` API (`connectors.read` / `connectors.invoke`, `ctx.call_connector(...)`, `ctx.call_mcp(...)`) that also works under `plugins.isolation: host`.
2. Official `ctx.session_key()` API working under `plugins.isolation: host` (complementing in-process `gateway.session_context:get_session_env("HERMES_SESSION_KEY", "")`).
3. Promote `allow_gateway_injection` into the standard `capabilities:` manifest consent flow (`plugin_capabilities.py`) and support lease-free background `ctx.fork_session(session_key=...)`.
