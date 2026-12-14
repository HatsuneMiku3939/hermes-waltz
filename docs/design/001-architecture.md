# 001 — Kernel & Plugin Architecture

## Overview

Hermes Waltz is structured around a deterministic **Waltz Kernel** (SQLite-backed workflow and scheduler engine) separated from Hermes runtime details via explicit Ports & Adapters. This keeps the core fast to test in isolation, makes Inbox sources easy to customize or contribute, and isolates temporary workarounds until upstream Hermes plugin APIs mature.

## Four-Layer Layout

```text
waltz/
├── hermes_adapter/          # All Hermes runtime coupling lives here
│   ├── plugin.py            # register(ctx), ctx.spawn_task, waltz_* tools
│   ├── connector_port.py    # In-process connector adapter (replaceable by ctx.call_connector)
│   ├── filter_port.py       # Lightweight ctx.llm JSON triage classifier
│   └── delivery_port.py     # Proactive delivery via ctx.inject_message
├── kernel/                  # Pure Python + SQLite (zero Hermes imports)
│   ├── ports.py             # Protocols: SourceAdapter, DeliveryAdapter, FilterPort, Clock
│   ├── store.py             # SQLite SSOT: routes, inbox_events, timers, outbox, runs
│   ├── scheduler.py         # Per-route poll intervals, daily briefs, 1-shot follow-ups
│   └── engine.py            # 5-stage deterministic wake pipeline + per-route lock
└── sources/                 # Customizable read-only Inbox adapters (one file per source)
    ├── registry.py          # Config-driven source loader + custom source registration
    ├── googlecalendar.py
    ├── gmail.py
    └── ...                  # linear.py, webhook.py, weather.py, etc.

skills/hermes-waltz/         # Two-tier operator documentation
├── SKILL.md                 # Thin entry trigger + safety boundaries
└── OPERATOR.md              # Canonical tool contract, error codes, operating loop
```

## Five-Stage Deterministic Wake Pipeline (`waltz/kernel/engine.py`)

Every wake trigger for a route — periodic poll, scheduled daily brief, 1-shot follow-up timer, webhook push, or manual wake — executes the same five-stage pipeline:

1. **Claim (Per-Route Single-Flight Lock)**: Acquires a per-route lock so overlapping triggers never duplicate work or race on state transitions.
2. **Ingest & Diff (Error-Isolated Sources)**: Polls each `SourceAdapter` attached to the route in read-only mode. Normalizes items into stable `snapshot_hash` values (computed only from stable fields such as `id`, `updated`, `start`, `end`, `labels`, `timestamp`) and diffs against `inbox_events`. A failing or disconnected source records an entry in `source_errors` without blocking sibling sources.
3. **Quiet Gate & Two-Stage Triage Filter**:
   - In `seed` mode (immediately after binding a route), records current snapshots as reported and exits silently.
   - If zero changed events, zero due timers, and no scheduled brief are present, exits `SILENT` with zero LLM calls and zero gateway deliveries.
   - Scheduled daily briefs (`daily_brief`) and explicit user-scheduled 1-shot `followup` timers bypass the triage filter and proceed directly to Stage 4.
   - Ordinary Inbox changes pass through `FilterPort` (a lightweight `ctx.llm` JSON classifier returning `should_notify`, `urgency`, `reason`, `brief_hint`). If `should_notify` is `false`, the main session is not woken and the item hash is recorded as `triaged_silent` so the same snapshot is not re-classified.
4. **Synthesize (Payload Packaging)**: Bundles passed events, due timers, and route state into a compact structured wake payload with external text explicitly wrapped as untrusted data (`untrusted_external_excerpt`).
5. **Emit & Commit (Atomic Commit)**: Invokes `DeliveryAdapter` (`ctx.inject_message`). Only after `accepted == True` does the kernel commit `reported_hash`, mark fired timers `done`, and insert the idempotent `outbox` digest row. If delivery is refused or unavailable, state remains uncommitted so the next tick retries without losing events.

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

## Planned Upstream Hermes Issues

After shipping a working local v0.1 prototype, file concrete upstream feature requests on `NousResearch/hermes-agent`:

1. Official capability-gated `PluginContext` API (`connectors.read` / `connectors.invoke`, `ctx.call_connector(...)`, `ctx.call_mcp(...)`) that also works under `plugins.isolation: host`.
2. Promote `allow_gateway_injection` into the standard `capabilities:` manifest consent flow (`plugin_capabilities.py`) to simplify plugin installation.
