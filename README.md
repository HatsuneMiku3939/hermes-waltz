# Hermes Waltz

An open-source, proactive always-on personal assistant plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent).

Hermes Waltz pairs a deterministic SQLite workflow and scheduler kernel with customizable read-only Inbox sources and Hermes's native multi-channel gateway. Instead of streaming noisy polling updates, it stays quiet when nothing matters and speaks only when a daily brief is due, a user-requested follow-up fires, or a cross-source context switch warrants interrupting you.

## Overview

- **Always-on rhythm (3 core scenes):**
  1. **Scheduled Daily Briefs** — Morning or wall-clock summaries delivered once per calendar day in the route's timezone (`daily_brief_time`).
  2. **Context-Switch Alerts** — Cross-source notifications when something newly changed in your Inbox sources warrants attention (for example, an upcoming calendar change or weather shift).
  3. **One-Shot Follow-Up Reminders** — User-scheduled reminders (`waltz_followup`) backed by durable SQLite timers so they survive session compaction or restarts.
- **Level 1 Read-Only v0.1 Scope:** Polls read-only Inbox sources, maintains local SQLite state, and delivers proactive briefings into your bound chat stream. External writes and interactive approval gates (Levels 2–4) are deferred to v0.2.
- **Route Mapping (`Inbox -> Outbox`):** Named routes (such as `personal` and `work`) bind any combination of Inbox sources to a target Hermes `session_key` (Discord, Telegram, Hermes Web, or CLI). **No Inbox source is mandatory** — you can run with Google Calendar, Gmail, zero-credential Open-Meteo weather, custom adapters, or follow-up timers alone.
- **Two-Stage Triage Filter:**
  1. **Deterministic SQLite Diff (zero LLM cost):** Stable-field `snapshot_hash` comparison eliminates unchanged items silently.
  2. **Lightweight JSON Triage (`ctx.llm`):** Only newly changed Inbox items are evaluated for `should_notify`; low-priority items are recorded as `triaged_silent` so they are never re-classified on subsequent ticks. Explicit `daily_brief` and `followup` triggers bypass the triage filter.

## Installation & Required Hermes Config

### 1. Install the Plugin

Clone or copy this repository into `~/.hermes/plugins/hermes-waltz`:

```bash
git clone <your-repo-url> ~/.hermes/plugins/hermes-waltz
```

Hermes Agent `>=0.22.6` discovers the plugin via [`plugin.yaml`](plugin.yaml) and registers the bundled operator skill in [`skills/hermes-waltz/`](skills/hermes-waltz/SKILL.md).

### 2. Required `~/.hermes/config.yaml` Entries

Add the following settings to your Hermes `config.yaml`:

```yaml
plugins:
  # Required in v0.1 so connector-backed Inbox sources (googlecalendar, gmail)
  # can invoke Hermes hosted connectors until upstream ctx.call_connector lands.
  isolation: in_process

  entries:
    hermes-waltz:
      enabled: true
      # Required so Waltz can deliver proactive briefs and follow-ups into
      # your bound channel via ctx.inject_message.
      allow_gateway_injection: true
      config:
        tick_interval_sec: 30
        routes:
          personal:
            sources:
              - googlecalendar
              - gmail
              - type: weather
                latitude: 35.6762
                longitude: 139.6503
                label: Tokyo
            poll_interval_sec: 600
            daily_brief_time: "08:00"
            timezone: "Asia/Tokyo"
          work:
            # No Inbox source is mandatory; mix and match sources per route.
            sources:
              - type: googlecalendar
                calendar_id: primary
                lookahead_hours: 12
            poll_interval_sec: 900
            daily_brief_time: "09:00"
            timezone: "UTC"
```

> [!NOTE]
> Under Hermes `SessionAuthority`, `ctx.inject_message` can continue an existing conversation, not open a brand-new one. Send at least one human message in your target channel before binding a route.

## Quick Start (Onboarding)

1. **Start a conversation in your chosen main channel** (Discord, Telegram, Hermes Web, or CLI) by sending at least one message.
2. **Bind the route** by invoking `waltz_bind` (or asking Hermes to bind your `personal` Waltz route to this channel). `waltz_bind` saves the channel's `session_key` and performs a **silent baseline seed** so pre-existing emails and calendar items do not flood your chat.
3. **Inspect durable state** anytime with `waltz_status` to view active timers, recent wake runs, tracked event counts, and any per-source errors.
4. **Schedule a one-shot follow-up** with `waltz_followup` (using `delay_minutes` or an ISO-8601 UTC `due_at` timestamp).
5. **Run a manual check** with `waltz_wake_now` (pass `force_brief: true` to bypass triage and emit a briefing immediately).

## Dashboard UI & Settings

Hermes Waltz exposes two native Hermes configuration surfaces:

- **Hermes Web Dashboard (`Waltz` tab at `/hermes-waltz`):** Open the `Waltz` tab in Hermes Dashboard to inspect all bound routes, edit each route's Inbox sources, `poll_interval_sec`, `daily_brief_time`, and `timezone`, schedule or cancel 1-shot follow-up timers, inspect recent wake runs and source errors, or delete unused routes. Edits are persisted directly to SQLite `waltz.db` and picked up by the running `waltz-scheduler` on its next tick without restarting the gateway.
- **Plugin-level defaults (`hermes plugins config hermes-waltz`):** `plugin.yaml` declares a `config_schema` for `tick_interval_sec`, `default_poll_interval_sec`, and `default_timezone`, allowing you to inspect and edit plugin defaults natively via `hermes plugins config hermes-waltz` or the Dashboard's Plugins settings panel.

## Architecture & Development

Hermes Waltz is organized into four layers with a strict isolation boundary:

- `waltz/kernel/` — Pure Python 3.11+ & SQLite (`WAL` mode) workflow engine, scheduler, and store (`zero` imports from `hermes_cli` or `gateway`).
- `waltz/sources/` — Customizable read-only Inbox source adapters (`googlecalendar`, `gmail`, `weather`) and `SourceRegistry`.
- `waltz/hermes_adapter/` — Hermes `PluginContext` integration (`ConnectorPort`, `FilterPort`, `DeliveryAdapter`, `WaltzPluginRuntime`, and `waltz_*` tools).
- `skills/hermes-waltz/` — Bundled `SKILL.md` and `OPERATOR.md` guidance for Hermes.

### Documentation

- [Design Principles (`docs/design/000-principles.md`)](docs/design/000-principles.md)
- [Kernel & Plugin Architecture (`docs/design/001-architecture.md`)](docs/design/001-architecture.md)
- [Product Requirements (`docs/prd/001-product.md`)](docs/prd/001-product.md)
- [v0.1 MVP Execution Plan (`docs/exec-plans/completed/2026-12-v01-mvp.md`)](docs/exec-plans/completed/2026-12-v01-mvp.md)

### Local Verification Commands

Run offline unit tests:

```bash
PYTHONPATH=. python3 -m unittest discover -s tests -p "test_*.py" -v
```

Run Ruff lint, formatting, and the `waltz/kernel/` boundary check:

```bash
ruff check .
ruff format --check .
python3 -c "import ast, pathlib, sys; bad=[f'{p}:{n.lineno}' for p in pathlib.Path('waltz/kernel').rglob('*.py') for n in ast.walk(ast.parse(p.read_text())) if (isinstance(n, ast.Import) and any(a.name.split('.')[0] in ('hermes_cli','gateway') for a in n.names)) or (isinstance(n, ast.ImportFrom) and n.module and n.module.split('.')[0] in ('hermes_cli','gateway'))]; sys.exit('\n'.join(bad)) if bad else print('OK')"
```

## Known v0.1 Limitations & Roadmap

- **Read-Only Level 1 Only:** v0.1 does not execute external writes (sending emails, creating calendar events, modifying tickets). Level 2–4 external write execution and interactive approval gates are planned for v0.2.
- **Planned Upstream Hermes Enhancements:**
  - `ctx.call_connector` / `ctx.call_mcp` support so connector-backed Inbox sources can run under `plugins.isolation: host` instead of requiring `plugins.isolation: in_process`.
  - Declarative `capabilities:` consent flow for `allow_gateway_injection` during plugin installation.
