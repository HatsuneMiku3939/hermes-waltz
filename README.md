# Hermes Waltz

**Proactive, quiet-by-default personal assistant plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent).**

Hermes Waltz polls your connected Inbox sources (Gmail, Google Calendar, Google Tasks, Linear, Notion, and custom MCP or plugin tools) on a schedule. When nothing changes, it runs zero LLM calls and sends zero messages. When something new arrives, it triages the item and takes the matching path:

- **Stay silent:** Skip routine noise with no chat notification.
- **Run a pre-authorized action:** Archive receipts, trash FYI mail, or register confirmed bookings within your Hermes channel's approval policy.
- **Defer until it matters:** Set per-item `remind_before` lead times or one-shot `waltz_followup` timers that survive restarts.
- **Ask in your existing chat:** Wake your bound Discord, Telegram, Hermes Webapp, or CLI channel when a change needs your judgment.
- **Daily brief (optional):** Summarize today's schedule, unread mail, and pending follow-ups once per local day.

Hermes provides the reasoning, tools, connectors, and approval policy. Your workspace provides memory and skills. Waltz provides the deterministic polling loop and SQLite state.

[Showcase & Use Cases](https://hatsunemiku3939.github.io/hermes-waltz/) · [Quick Start](#installation-and-quick-start) · [Supported Connectors](#supported-inbox-connectors) · [Developer Guide (`DEVELOPMENT.md`)](DEVELOPMENT.md) · [Discussions](https://github.com/HatsuneMiku3939/hermes-waltz/discussions)

<p align="center">
  <img src="docs/assets/discord-demo.gif" alt="Hermes Waltz Discord example showing a bouldering reminder, security alert, automatic Google Task creation, and one-line email cleanup" width="520" />
</p>
<p align="center">
  <sub>Synthetic example based on daily Discord use: calendar reminders cross-checked with mail, security alerts, automatic task creation, and one-line follow-up cleanup.</sub>
</p>

---

## How It Works

```text
  Gmail / Calendar / Tasks / Linear / Notion / Custom MCP
                             │
                             ▼
                  ┌─────────────────────┐
                  │     Waltz Kernel    │  SQLite WAL state
                  │  diff / dedup / hash│  No changes -> SILENT (0 LLM calls)
                  └──────────┬──────────┘
                             │ Changed item or due timer
                             ▼
                  ┌─────────────────────┐
                  │        Triage       │  light (fast) or full (with tools)
                  └────┬───────────┬────┘
         Quiet cleanup │           │ Needs attention
                       ▼           ▼
                    SILENT     Your bound channel
                               (Discord / Telegram / Web / CLI)
```

Waltz relies on the connectors, MCP servers, skills, and approval boundaries you already configured in Hermes.

---

## Installation and Quick Start

### Requirements

- [Hermes Agent](https://github.com/NousResearch/hermes-agent) `>= 0.22.6` (Python 3.11+)
- At least one connected Hermes channel (Discord, Telegram, Webapp, or CLI)
- Optional: Hermes hosted connectors (such as Gmail or Google Calendar) connected via `manage_connections`, or an MCP server

### 1. Install the Plugin and Webapp Sidebar

```bash
git clone --branch v0.19.1 https://github.com/HatsuneMiku3939/hermes-waltz.git ~/.hermes/plugins/hermes-waltz
mkdir -p ~/.hermes/desktop-plugins/hermes-waltz
cp ~/.hermes/plugins/hermes-waltz/desktop/plugin.js ~/.hermes/desktop-plugins/hermes-waltz/plugin.js
```

### 2. Enable the Plugin and Restart the Gateway

```bash
hermes plugins enable hermes-waltz
hermes config set plugins.entries.hermes-waltz.allow_gateway_injection true
```

Confirm `plugins.isolation: in_process` is set in `~/.hermes/config.yaml` (required for background hosted connector polling):

```yaml
plugins:
  isolation: in_process
  entries:
    hermes-waltz:
      enabled: true
      allow_gateway_injection: true
```

Verify the installation and restart the gateway:

```bash
hermes plugins doctor hermes-waltz
hermes gateway restart
```

### 3. Bind Your First Route

> Under Hermes `SessionAuthority`, `ctx.inject_message` delivers only to an existing conversation. Send at least one message in your target channel before binding.

In Discord, Telegram, or Hermes Webapp, tell Hermes to bind the channel:

```text
Bind this channel as my "personal" Waltz route with gmail and googlecalendar,
polling every 10 minutes with a 07:30 Asia/Tokyo daily brief.
```

First bind runs a silent baseline seed (`seed=True`). Existing items enter SQLite without triggering alerts, so Waltz processes only new or updated items going forward.

### 4. Configure in Chat or in the Webapp Sidebar

Tell Hermes what you want to change in plain language, or open **Waltz** in the Hermes Webapp sidebar (`⌘K` -> `Open Hermes Waltz`). Both paths write to SQLite and apply on the next scheduler tick with no restart.

```text
You: Set quiet hours from 23:00 to 07:00 and add a rule to move promotional FYI mail to Trash without notifying me.
Hermes (waltz_configure): Updated quiet hours and gmail triage_rules for route "personal".
```

Live settings available in both chat and the Webapp sidebar:

- **Schedule & Quiet Hours:** Poll interval, local IANA timezone, and overnight quiet hours.
- **Daily Brief:** On/off toggle, local delivery time, and `brief_instructions`.
- **Triage & Auto-Actions:** `light` vs `full` mode, source-scoped `triage_rules`, and pre-authorized `auto_actions`.
- **Inbox Sources:** Built-in connectors plus custom read-only connectors, MCP tools, and plugin tools.
- **Run Trace Inspector & Item "Why" Replay:** Per-run view of fetched items, triage decisions (`SILENT`, `TRIAGED_SILENT`, `DELIVERED`, `TRIAGE_ERROR`), timers, and source errors, plus clickable chronological item-level timelines (`waltz_explain_item`).
- **Deterministic Route Health Badge:** Zero-LLM route health checks (`healthy` / `degraded` / `unhealthy`) for scheduler stalls, missing `workspace_dir`, unreachable channels, outbox backlogs, repeated `TRIAGE_ERROR` loops, and consecutive source errors, with one-shot pointer transition alerts.
- **Route Settings Export & Import (UI-Only):** Versioned JSON (`schema_version: 1`) backup and restore with pre-apply diff preview, strict validation parity, and environment-mismatch protection (`workspace_dir`, pinned `connector_alias`) while preserving bindings and runtime state.
- **Triage Sandbox (Chat):** Preview draft `triage_instructions`, `triage_rules`, and `auto_actions` against past inbox events, past runs, or synthetic items with zero database writes or external tool calls.

---

## Supported Inbox Connectors

### Built-in Connectors

These hosted connectors ship with dedicated forms in the Webapp sidebar and `waltz_configure`:

| Connector | Key Options | Defaults |
| --- | --- | --- |
| **`gmail`** | `query`, `max_results`, `track_vanished`, `connector_alias`, `extra_params` | `in:inbox is:unread`, `10` |
| **`googlecalendar`** | `calendar_id`, `lookahead_hours`, `max_results`, `track_vanished`, `connector_alias` | `primary`, `24h`, `10` |
| **`googletasks`** | `show_completed`, `due_lookahead_days`, `tasklist_filter`, `max_results`, `connector_alias` | incomplete tasks, `50` |
| **`linear`** | `assignee_id`, `project_id`, `exclude_completed`, `max_results`, `connector_alias` | `me`, open issues, `50` |
| **`notion`** | `database_ids` (required), `filter`, `title_property`, `status_property`, `due_property`, `connector_alias` | `last_edited_time`, `25` |

### Selecting a hosted connector account

For multiple connected accounts under the same app, use a separate route per account and set
top-level `connector_alias` on each built-in hosted connector (`gmail`, `googlecalendar`,
`googletasks`, `linear`, or `notion`) **before the first poll** via `waltz_bind`,
`waltz_configure`, or the Webapp sidebar. For example, the `sources` argument to `waltz_bind`
can contain:

```json
[
  {"type": "gmail", "connector_alias": "work-mail"},
  {"type": "googlecalendar", "connector_alias": "work-calendar"},
  {"type": "googletasks", "connector_alias": "work-tasks"},
  {"type": "linear", "connector_alias": "work-linear"},
  {"type": "notion", "connector_alias": "work-notion", "database_ids": ["<database-id>"]}
]
```

Use the actual alias for each connector. Waltz trims and saves these source settings with the
route and forwards `connector_alias` on list polls, `LinearSource` `GET_CURRENT_USER` lookups,
and individual refetch calls without leaking list-only `extra_params`. Keep the built-in source
names. Use a new route to switch accounts: previously tracked items belong to the old route.
Unconfigured sources still use the host's default behavior. Waltz cannot verify which account
an alias resolves to or automatically recover an alias that was never saved by an earlier
release.

### Custom Sources

Attach any read-only tool available in your Hermes environment through `custom_sources` in the Webapp UI or `waltz_configure`:

- **Hosted Connector (`kind: "connector"`):** `connectors__<app>__<ACTION>`
- **Plain MCP (`kind: "mcp"`):** Read-only tools from MCP servers listed in `plugins.entries.hermes-waltz.mcp_allowlist` (for example, GitHub MCP `list_notifications`)
- **Plugin Tool (`kind: "plugin"`):** Read-only tools registered by other Hermes plugins

Waltz validates read-only tool names at save time and before every poll. External text is wrapped in `<untrusted_external_excerpt>` tags to block prompt injection.

---

## Registered Tools (11)

| Tool | Purpose |
| --- | --- |
| `waltz_bind` | Bind a route to the current session, store `workspace_dir`, and run a silent baseline seed |
| `waltz_configure` | Update route settings, sources, quiet hours, `triage_rules`, and `auto_actions` live |
| `waltz_status` | Read active timers, recent runs, tracked events, source errors, and compact route health summary from SQLite |
| `waltz_health` | Run zero-LLM deterministic operational health checks for one route or all routes in the active profile (read-only) |
| `waltz_followup` | Schedule a durable one-shot follow-up timer (`"48h"`, `"1h30m"`, or ISO-8601 UTC) |
| `waltz_wake_now` | Trigger an immediate poll or forced daily brief (`force_brief: true`) |
| `waltz_list_inbox` | List or search recent inbox events and recent runs for a bound route (read-only) |
| `waltz_preview_triage` | Preview triage context, wake payload, and rule diff for past or synthetic items without DB writes or external side effects |
| `waltz_explain_item` | Replay the chronological history of a tracked item (ingest, `snapshot_hash` changes, matched rules, triage verdict, reminders, delivery) with zero LLM calls or DB writes |
| `waltz_record_triage` | Internal tool called by `full` triage runs to persist structured decisions to SQLite |
| `waltz_get_wake_payload` | Internal tool called by the bound session to read full wake payloads from a compact outbox pointer |

---

## Roadmap

Planned areas of work (subject to change; feedback welcome in [GitHub Discussions](https://github.com/HatsuneMiku3939/hermes-waltz/discussions)):

- **Observe (Trial) Mode & Automation Discovery:** Test proposed triage rules and auto-actions against live polls in dry-run trace mode before promoting them to active.
- **Silent Feed & Noise Control:** Non-intrusive background feed for useful low-urgency updates, plus per-thread/item mute and auto-decay.
- **Working Context & Open Loops:** Lightweight cross-source ledger linking goals, decisions, and waiting items across connectors to improve daily briefs and triage context.

---

## Community and Documentation

- **Setups, questions, and ideas:** [GitHub Discussions](https://github.com/HatsuneMiku3939/hermes-waltz/discussions) (`Q&A`, `Ideas`, `Recipes & Setups`)
- **Architecture and local testing:** [DEVELOPMENT.md](DEVELOPMENT.md)
- **Contributing:** [CONTRIBUTING.md](CONTRIBUTING.md)
- **Specs and design archive:** [docs/README.md](docs/README.md)
- **Changelog:** [CHANGELOG.md](CHANGELOG.md)

## License

MIT
