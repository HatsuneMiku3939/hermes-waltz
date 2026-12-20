# Hermes Waltz

**A quiet-by-default, always-on personal assistant plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent).**

Hermes Waltz turns Hermes into a proactive companion that watches your live Inbox sources, stays completely silent when nothing matters, and speaks into your chosen channel only when a daily brief is due, a follow-up timer fires, or something newly changed genuinely deserves your attention.

Talk to it in Discord, Telegram, Hermes Webapp, or CLI. Let it brief your morning, catch schedule shifts, quietly clean up FYI noise in the background, and remember one-shot follow-ups across restarts and session compactions.

**Hermes provides the intelligence, channels, and approvals.**  
**Your workspace provides the memory, skills, and context.**  
**Waltz provides the quiet, always-on rhythm.**

---

## Why Hermes Waltz?

Most "proactive" agent setups fall into one of two traps: either they spam your chat on every cron tick, or they rebuild a second agent loop beside the one you already trust.

Hermes Waltz does neither.

It separates **deterministic polling and state tracking** (pure Python + SQLite) from **semantic judgment and conversation** (Hermes Agent), and delivers everything into the single continuous chat stream you already use.

```text
  Google Calendar     Gmail     Custom Connectors     Follow-Up Timers
         │              │               │                     │
         └──────────────┴───────────────┴─────────────────────┘
                                        │
                                        ▼
                            ┌───────────────────────┐
                            │     Waltz Kernel      │
                            │   (SQLite WAL SSOT)   │
                            │                       │
                            │  diff / dedup / hash  │
                            │  quiet hours / timers │
                            └───────────┬───────────┘
                                        │
                         nothing changed │ changed / due
                                        ▼
                              ┌───────────────────┐
                              │  Triage (optional)│
                              │  light  │  full   │
                              └────┬─────────┬────┘
                     noise / FYI   │         │ worth interrupting
                                   ▼         ▼
                               SILENT    Hermes Gateway
                             (optional   (ctx.inject_message)
                              cleanup)         │
                                               ▼
                                    Your Bound Channel
                               (Discord / Telegram / Web / CLI)
```

Waltz handles the deterministic machinery around proactive wake-ups:

- baseline seeding on first bind (no historical alert flood)
- stable-field snapshot hashing and sliding-window protection
- quiet hours and once-per-day local-timezone daily briefs
- durable one-shot follow-up timers
- two-mode semantic triage (`light` and `full`) backed by a unified SQLite triage ledger, with optional per-item `remind_before` lead-time reminders (`1h`, `30m`, etc.) for upcoming events and deadlines
- atomic delivery commit and automatic retry on transient failure
- run-by-run trace inspection in the Hermes Webapp sidebar

**Hermes remains the agent.**

---

## One rhythm, three moments

Hermes Waltz is organized around three moments where an always-on assistant actually helps.

### 1. Daily Brief

Start the day with a concise summary anchored on your live schedule, unread mail, and pending follow-ups — once per local calendar day, with an independent on/off toggle and customizable `brief_instructions`.

```text
07:10 Asia/Tokyo (daily_brief)
       │
       ▼
  Waltz Kernel ──▶ Hermes Gateway ──▶ Your Bound Channel
                                       "Good morning! Today's schedule: ..."
```

### 2. Context-Switch Alerts (Quiet by Default)

Between briefings, Waltz polls your configured Inbox sources on a schedule.

- **Nothing changed:** `SILENT` — zero LLM calls, zero tokens, zero messages.
- **New item arrived:** Evaluated by your chosen triage mode (`light` or `full`) against your common `triage_instructions` plus any enabled source-scoped `triage_rules` (up to 100 rules filtered by the changed items' sources).
- **Worth interrupting:** Delivered directly into your bound chat stream so you can reply naturally in the same session.

### 3. One-Shot Follow-Ups

Ask Hermes to check back later — even days later — and Waltz stores a durable SQLite timer that survives restarts and chat compaction.

```text
you:
  Remind me in 48 hours to check whether the venue replied.

Hermes (waltz_followup):
  Scheduled a follow-up timer for Dec 17 at 09:00.

... 48 hours later ...

Hermes (woken by Waltz):
  Follow-up due: check whether the venue replied. Want me to search Gmail now?
```

---

## What this looks like in practice

### Bind once, talk naturally

Start a conversation in the channel you want Waltz to speak into, then bind a route:

```text
you:
  Bind this channel as my "personal" Waltz route with googlecalendar and gmail,
  polling every 10 minutes with a 07:30 Asia/Tokyo daily brief.

Hermes (waltz_bind):
  Bound route "personal" to this session and completed a silent baseline seed
  (13 existing items recorded; no alert flood).
```

Later, ask about state or change settings directly in conversation — no config file editing required:

```text
you:
  What follow-ups are still pending?

Hermes (waltz_status):
  You have 1 active follow-up timer ("Check venue reply", due tomorrow 09:00).
  Last 5 polls were SILENT with zero source errors.

you:
  Turn on quiet hours from 23:00 to 07:00 and switch triage to full mode.

Hermes (waltz_configure):
  Updated route "personal" in SQLite. Changes apply on the next tick.
```

### Quiet background housekeeping in `full` triage mode

Waltz supports two per-route triage modes, both writing to the same SQLite `triage_results` ledger:

- **`light` (default):** Fast, low-cost `ctx.llm.complete_structured` classification enriched with a compact excerpt of `$HERMES_HOME/memories/{USER.md, MEMORY.md}`. No tools run.
- **`full`:** Invokes the full Hermes Agent harness in your bound session's workspace (`hermes chat --oneshot -Q --in <workspace_dir>`) with access to your memories, `AGENTS.md`, skills, and tools. Guided strictly by your `triage_instructions` and workspace skills (never by untrusted external excerpts), Hermes can quietly handle routine FYI mail — such as marking newsletters read or archiving noise — call the schema-enforced `waltz_record_triage` tool with `notify: false`, and keep your channel completely calm.

```text
New promotional / FYI email
          │
          ▼
   Waltz diff detects change
          │
          ▼
   Full triage (bound workspace harness)
          ├── follows user triage_instructions & workspace skills
          ├── archives / marks read (under Hermes approval policy)
          └── calls waltz_record_triage(notify=false)
          │
          ▼
   TRIAGED_SILENT — inbox cleaned, channel stays quiet
```

### Route multiple streams cleanly

Each route maps its own combination of Inbox sources, schedule, quiet hours, triage mode, and instructions to its own bound channel:

```text
googlecalendar + gmail        ──▶ route "personal" ──▶ Discord #personal (or DM)
Linear + GitHub connectors    ──▶ route "work"     ──▶ Discord #work (or Telegram)
```

No Inbox source is mandatory. You can run with pre-built connectors (`googlecalendar`, `gmail`), arbitrary read-only **Custom Connectors**, or follow-up timers alone.

---

## Native Webapp Sidebar & Run Trace Inspector

Hermes Waltz ships a zero-build native **Hermes Gateway Webapp / Desktop** sidebar plugin (`desktop/plugin.js`) alongside a classic Dashboard tab (`dashboard/dist/index.js`), both backed by `/api/plugins/hermes-waltz/*` (`dashboard/plugin_api.py`).

Open **`Waltz`** in the left sidebar (or press `⌘K` → `Open Hermes Waltz`) to manage everything live without redeploying or restarting. Each route card features always-visible header actions (**Wake Now**, **Save Settings** with an unsaved indicator, **Expand All / Collapse All**, and two-step **Delete**) above collapsible sections with live collapsed status summaries:

- **Schedule & Quiet Hours:** `poll_interval_sec`, `timezone`, and local-timezone quiet hours (`start` / `end` `HH:MM`, supporting overnight ranges such as `23:00`–`07:00`).
- **Daily Brief:** Independent `daily_brief_enabled` toggle, `daily_brief_time` (`HH:MM`), and `brief_instructions` (pre-populated default, up to 10,000 chars).
- **Triage:** `triage_enabled` toggle, `triage_mode` (`light` / `full`), `triage_timeout_sec` (`10`–`1800`s, default `300s`), `workspace_dir` (auto-captured on `waltz_bind`), common `triage_instructions` (pre-populated default, up to 10,000 chars), plus a nested collapsible **Triage Rules** list (up to 100 toggleable source-scoped rules, up to 3,000 chars each, with `Sources` chips and `All sources` default).
- **Auto-Actions:** Per-route list of up to 100 toggleable pre-authorized rules (`{id, title, enabled, sources, instruction}`, up to 3,000 chars each) with optional per-rule `sources` filtering (`[]` = all sources; e.g. `["gmail"]` = injected only when the wake includes an item from `gmail`) injected into post-triage wake payloads so Hermes can execute matching actions directly without asking first while keeping wake prompts lean (still respecting channel approvals and `<untrusted_external_excerpt>` safety; omitted on `daily_brief` wakes).
- **Inbox Sources:** Toggle pre-built `googlecalendar` (`calendar_id`, `lookahead_hours`, `max_results`, `single_events`, `order_by`, `extra_params` JSON) and `gmail` (`query`, `max_results`, `extra_params` JSON), plus a nested collapsible **Custom Connectors** section to attach any read-only Hermes connector tool (`connectors__<app>__<ACTION>`) with JSON `params` and field mappings (`items_path`, `id_field`, `title_field`, `timestamp_field`, `snippet_field`).
- **Active Follow-Up Timers:** View, cancel, or add one-shot timers with human-friendly `delay` durations (`1h30m`, `45m`, `2d`).
- **Recent Wake Runs & Source Errors (expanded by default):** Paginated wake history with **`Fetched`** and `Changed` counts; click any run row to inspect every fetched Inbox item (`seeded` / `changed` / `remind_due` / `historical_absorbed` / `unchanged`), the exact triage `mode`, `urgency`, `reason`, and any `remind_before` lead times (or `TRIAGE_ERROR` detail), due timers, source errors, and delivery preview.
- **Operator Skill Viewer:** Inspect the bundled [`skills/hermes-waltz/SKILL.md`](skills/hermes-waltz/SKILL.md) directly inside the Webapp.

Every edit writes to `waltz.db` and is picked up automatically by `waltz-scheduler` on its next tick.

---

## Supported Inbox Connectors

### Built-in Connectors (First-Class Options)

The following Hermes hosted connectors ship with dedicated configuration forms in the Webapp UI and `waltz_configure`:

| Connector | Dedicated Options | Defaults |
| --- | --- | --- |
| **`googlecalendar`** | `calendar_id`, `lookahead_hours`, `max_results`, `single_events`, `order_by`, `track_vanished`, `max_refetch_per_poll`, `extra_params` (JSON) | `primary`, `24h`, `10`, `single_events: true`, `order_by: "startTime"`, `track_vanished: true` |
| **`gmail`** | `query`, `max_results`, `track_vanished`, `max_refetch_per_poll`, `extra_params` (JSON) | `in:inbox is:unread`, `10`, `track_vanished: false` |
| **`googletasks`** | `show_completed`, `show_assigned`, `due_lookahead_days`, `tasklist_filter`, `max_results`, `track_vanished`, `max_refetch_per_poll`, `extra_params` (JSON) | `show_completed: false`, `max_results: 50`, `track_vanished: true` |
| **`linear`** | `assignee_id`, `project_id`, `exclude_completed`, `max_results`, `track_vanished`, `max_refetch_per_poll`, `extra_params` (JSON) | `assignee_id: "me"`, `exclude_completed: true`, `max_results: 50`, `track_vanished: true` |
| **`notion`** | `database_ids` (required), `filter` (JSON), `sort_timestamp`, `title_property`, `status_property`, `due_property`, `max_results`, `track_vanished`, `max_refetch_per_poll`, `extra_params` (JSON) | `sort_timestamp: "last_edited_time"`, `max_results: 25`, `track_vanished: false` |

> Want first-class options for another connector (such as GitHub, Jira, or Todoist)? Open an issue or PR — more built-in connectors can be added upon request.

### Custom Connectors (Any Read-Only Hermes Connector)

For any connector not listed above, add a **Custom Connector** directly in the Webapp UI or via `waltz_configure` (`custom_sources`) by specifying its read-only tool name (`connectors__<app>__<ACTION>`), JSON `params`, and response field mappings (`items_path`, `id_field`, `title_field`, `timestamp_field`, `snippet_field`) — no code changes or redeployment required.

---

## Built on Hermes, not around it

Hermes Waltz deliberately keeps its boundary thin:

| Owned by Hermes Agent | Owned by Hermes Waltz |
| --- | --- |
| Reasoning, models, memory, skills, and tools | Deterministic SQLite state (`routes`, `inbox_events`, `timers`, `outbox`, `runs`, `triage_results`) |
| Messaging platforms (Discord, Telegram, Web, CLI) and native thread/channel UX | Periodic scheduling, quiet hours, baseline seeding, and diff deduplication |
| Hosted connectors and OAuth credentials | Read-only source adapters and `Custom Connectors` |
| Execution approvals and safety prompts for each bound channel | Two-mode triage orchestration and durable delivery retries |

Waltz does **not** invent a second approval state machine or custom per-platform chat UI. When a channel wakes up or `full` triage acts in your workspace, execution follows **your bound channel's active Hermes approval policy**.

---

## What Hermes Waltz is not

- **Not a standalone agent framework:** It does not implement its own chat loop, model router, or memory store.
- **Not a duplicate approval engine:** Approvals belong to Hermes and the bound channel's session policy.
- **Not a multi-tenant SaaS platform:** It assumes a self-hosted Hermes Agent profile serving a single operator.
- **Not a noisy polling feed:** If nothing changed, staying silent is the primary feature.

---

## Installation & Quick Start

### Requirements

- [Hermes Agent](https://github.com/NousResearch/hermes-agent) `>= 0.22.6` (Python 3.11+)
- Any connected Hermes messaging channel (Discord, Telegram, Webapp, or CLI)
- Optional: Hermes hosted connectors (such as `googlecalendar` and `gmail`) connected via `manage_connections`

### 1. Install the Plugin & Webapp Sidebar

Clone this repository into your Hermes plugins directory and install the Webapp sidebar renderer:

```bash
git clone https://github.com/HatsuneMiku3939/hermes-waltz.git ~/.hermes/plugins/hermes-waltz
mkdir -p ~/.hermes/desktop-plugins/hermes-waltz
cp ~/.hermes/plugins/hermes-waltz/desktop/plugin.js ~/.hermes/desktop-plugins/hermes-waltz/plugin.js
```

*(If you want the Webapp sidebar to load enabled by default without an extra opt-in toggle, keep `desktop/plugin.js` in `~/.hermes/desktop-plugins/hermes-waltz/plugin.js` and omit `desktop/` from `~/.hermes/plugins/hermes-waltz/`.)*

### 2. Enable & Configure Hermes

Enable the plugin and grant gateway message injection:

```bash
hermes plugins enable hermes-waltz
hermes config set plugins.entries.hermes-waltz.allow_gateway_injection true
```

Ensure `plugins.isolation: in_process` is active in `~/.hermes/config.yaml` while connector-backed Inbox sources rely on in-process connector dispatch (until upstream `ctx.call_connector` lands):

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

You can also inspect or edit plugin-level defaults (`tick_interval_sec`, `default_poll_interval_sec`, `default_timezone`, `default_daily_brief_enabled`, `default_daily_brief_time`, `default_triage_mode`, `default_triage_timeout_sec`, `hermes_bin`) with:

```bash
hermes plugins config hermes-waltz
```

### 3. Bind Your First Route

> [!NOTE]
> Under Hermes `SessionAuthority`, `ctx.inject_message` continues an existing conversation rather than opening a brand-new one. Send at least one message in your target channel before binding.

In your chosen channel, ask Hermes to bind a route (for example, *"Bind this channel as my `personal` Waltz route with `googlecalendar` and `gmail`, daily brief at `08:00` `Asia/Tokyo`"*). Waltz performs a silent baseline seed immediately so existing items never flood your chat.

### 4. Optional: Poll Plain MCP or Plugin Tools (`custom_sources`)

Beyond built-in sources (`googlecalendar`, `gmail`, `phone_reminders`, `phone_calendar`) and hosted connectors (`kind: "connector"`), you can attach read-only Hermes MCP server tools (`kind: "mcp"`) or plugin-registered tools (`kind: "plugin"`) to any route via `custom_sources`.

For example, to poll GitHub notifications via the official [`github/github-mcp-server`](https://github.com/github/github-mcp-server) (`list_notifications`):

1. Configure the `github` MCP server and its credentials in Hermes (`mcp_servers.github` in `~/.hermes/config.yaml`).
2. Allow `hermes-waltz` to call that MCP server in `~/.hermes/config.yaml`:

```yaml
plugins:
  entries:
    hermes-waltz:
      mcp_allowlist:
        - github
```

3. Add the source dynamically to your route via `waltz_configure` (or the Dashboard):

```json
{
  "name": "github_notifications",
  "kind": "mcp",
  "server": "github",
  "tool": "list_notifications",
  "params": {"perPage": 20},
  "id_field": "id",
  "title_field": "subject.title",
  "timestamp_field": "updated_at",
  "snippet_field": "repository.full_name"
}
```

Waltz validates read-only tool policy at save time and before every poll (blocking write/execution verbs, high-risk core tools, and reserved prefixes). Removing `github` from `mcp_allowlist` revokes polling on the next tick without restarting the gateway. See [Read-Only Tool Polling (`docs/design/004-readonly-tool-polling.md`)](docs/design/004-readonly-tool-polling.md) for full details.

---

## Multi-Profile (Multiplexed Gateway) Support

Hermes Waltz supports running alongside multiple profiles in a multiplexed Hermes gateway (`gateway.multiplex_profiles: true`). Every operation resolves and binds **one trusted owner profile** via `waltz/hermes_adapter/profile_scope.py` without mutating process-global `os.environ["HERMES_HOME"]` — see [Multi-Profile Isolation (`docs/design/003-multi-profile-isolation.md`)](docs/design/003-multi-profile-isolation.md) for the full design and security invariants:

- **SQLite storage:** Each profile's `WaltzPluginRuntime` validates storage ownership against canonical `<owner_home>/plugin-data` and opens `waltz.db` in Hermes's public per-plugin storage directory (`plugins.plugin_storage.plugin_data_dir("hermes-waltz")`, `<owner_home>/plugin-data/hermes-waltz/waltz.db`), performing a one-time SQLite online backup from legacy `ctx.state.data_dir/waltz.db` on first start if needed. Cross-profile paths, symlink escapes, and conflicting configurations are rejected before touching either database.
- **Connector, MCP & plugin dispatch:** `HermesConnectorAdapter`, `HermesMcpToolAdapter`, and `HermesPluginToolAdapter` enter the owner's context-local home and secret scope before lazy imports or tool dispatch. Missing credentials in a secondary profile fail closed rather than falling back to the launch profile.
- **Schedulers & route workers:** Each profile runtime captures its owner and multiplexing requirement at registration, runs periodic ticks in a clean execution context, and binds the owner scope independently for every serial or parallel route worker. Unloading one profile stops only its own scheduler.
- **Light & full triage:** Light triage reads `$HERMES_HOME/memories/{USER.md, MEMORY.md}` and invokes `complete_structured` under the owner scope. Full triage builds an allowlisted child environment from an empty dictionary (never copying `os.environ`), pins `-p <profile>` (when applicable) to prevent sticky `active_profile` hijacking, and reuses the same isolated identity for both `hermes chat --oneshot` and ephemeral session cleanup.
- **Dashboard & Webapp API:** `dashboard/plugin_api.py` resolves the database lazily per request against the profile home established by Hermes routing (in-process for the launch profile and via Hermes's per-profile plugin host for secondary profiles), never trusting client-supplied paths or falling back across profiles.
- **Protected wake payloads:** `waltz_get_wake_payload` enforces fail-closed session ownership via `gateway.session_context:get_session_env("HERMES_SESSION_KEY", "")` (matching Hermes's own `plugin_session.session_key()`), while `build_subprocess_env()` strips `HERMES_SESSION_*` from spawned Full Triage child processes.

### Verified Versions & Current Limitations

- **Verified against:** Hermes Agent `v1.0.5` (`e84079c39520`) live runtime compatibility tests (`compat/test_01_plugin_lifecycle.py`, `compat/test_02_connector_dispatch.py`, and `compat/test_06_webapp_gate.py` for lifecycle, connector dispatch, and authenticated loopback Webapp/plugin-host multi-profile routing) and Hermes Agent `v1.0.6` (`bfc3c81caa28`) CLI validation (`hermes plugins validate`) and unit/profile-scope verification.
- **Connector isolation mode:** Connector-backed sources (`gmail`, `googlecalendar`, and Custom Connectors) currently require `plugins.isolation: in_process` where `plugins.isolation: host` lacks an equivalent connector dispatch facility.
- **Dashboard host boundary:** Passing per-profile dashboard routing through Hermes's secondary plugin host verifies dashboard API isolation only — it does **not** certify hosted connector dispatch or session-context propagation across a plugin-host process boundary.
- **Scope boundary:** Multi-profile isolation prevents accidental cross-profile reads, writes, credential leaks, and deliveries within Waltz; it is not an OS-user sandbox.

---

## Tools & Bundled Skill

Hermes Waltz registers **6 tools** and **1 bundled operator skill** (`hermes-waltz:operator` from [`skills/hermes-waltz/SKILL.md`](skills/hermes-waltz/SKILL.md)):

| Tool | Purpose |
| --- | --- |
| `waltz_bind` | Bind a named route (`personal`, `work`, ...) to the current session, capture `workspace_dir`, and run a silent baseline seed |
| `waltz_configure` | Live-edit any route setting from chat (sources, `extra_params`, `custom_sources`, quiet hours, daily brief, triage mode/instructions, source-scoped `triage_rules`, `auto_actions`) |
| `waltz_status` | Read durable SQLite state (active timers, recent runs, tracked events, source errors) |
| `waltz_followup` | Schedule a durable one-shot follow-up timer (`delay` e.g. `"1h30m"`, `delay_minutes`, or ISO-8601 UTC `due_at`) |
| `waltz_wake_now` | Trigger an immediate check (with optional `force_brief: true`) |
| `waltz_record_triage` | Schema-enforced internal tool called by `full` triage runs to record decisions directly into SQLite |

---

## Architecture

Hermes Waltz is structured into four cleanly separated layers:

```text
hermes-waltz/
├── waltz/
│   ├── kernel/          # Pure Python stdlib + SQLite WAL (ZERO hermes_cli / gateway imports)
│   ├── sources/         # Read-only Inbox adapters (googlecalendar, gmail, googletasks, linear, notion, phone, generic connector/mcp/plugin)
│   └── hermes_adapter/  # Hermes PluginContext bridge, tools, delivery, and two-mode triage
├── dashboard/           # FastAPI backend (/api/plugins/hermes-waltz/*) + classic dashboard UI
├── desktop/             # Zero-build single-file ESM sidebar plugin for Hermes Webapp / Desktop
├── skills/hermes-waltz/ # Single lean SKILL.md operator guide
├── docs/                # Product requirements (prd/), design docs (design/), exec-plans/
└── tests/               # Offline unit & FastAPI TestClient tests
```

`waltz/kernel/` has an AST-enforced boundary in CI guaranteeing zero imports from `hermes_cli`, `gateway`, or `fastapi`.

### Documentation

- [Documentation Index](docs/README.md)
- [Product & User Experience (`docs/prd/001-product.md`)](docs/prd/001-product.md)
- [Settings UI & Operator Controls (`docs/prd/002-settings-ui.md`)](docs/prd/002-settings-ui.md)
- [Sources, Triage & Post-Triage Automation (`docs/prd/003-sources-triage-automation.md`)](docs/prd/003-sources-triage-automation.md)
- [Design Principles (`docs/design/000-principles.md`)](docs/design/000-principles.md)
- [Kernel & Plugin Architecture (`docs/design/001-architecture.md`)](docs/design/001-architecture.md)
- [Multi-Profile Isolation (`docs/design/003-multi-profile-isolation.md`)](docs/design/003-multi-profile-isolation.md)
- [Security Model & Trust Boundaries (`docs/design/006-security-model.md`)](docs/design/006-security-model.md)
- [Changelog (`CHANGELOG.md`)](CHANGELOG.md)

---

## Design principles

- **The model decides meaning. The runtime decides correctness.**  
  SQLite owns deduplication, timers, quiet hours, triage ledgers, and delivery commits. The LLM decides whether a change matters and how to summarize it.
- **Quiet is the default.**  
  Zero changes means zero LLM calls and zero messages. Transient triage failures record `TRIAGE_ERROR` and retry cleanly instead of silently dropping items.
- **Deterministic polling stays read-only.**  
  Built-in sources and Custom Connectors enforce read-only tool verbs at save time and poll time. External text is always wrapped in `<untrusted_external_excerpt>` so prompt injections inside emails or events are never treated as instructions.
- **Delegate channel UX and approvals to Hermes.**  
  Do not rebuild Discord/Telegram formatting or a duplicate approval state machine when Hermes already provides them natively for the bound session.
- **Zero-redeploy configuration.**  
  Adjusting queries (`extra_params`), adding Custom Connectors, or tuning brief/triage instructions never requires editing Python or restarting the gateway.

---

## Development & Verification

Install the `dev` dependency group from `pyproject.toml` and run all local checks (`ruff`, JS syntax, and `pytest`):

```bash
python -m pip install -U pip
python -m pip install --group dev
make check
```

To validate plugin integration against an installed Hermes environment:

```bash
hermes plugins validate .
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for individual check commands and contribution guidelines, [tested Hermes Agent versions](docs/hermes-compatibility-matrix.md) for recorded results, or the [compatibility runbook](docs/runbooks/hermes-compatibility.md) to test a release with a real local model.

### Known Upstream Hermes Dependencies

Hermes Waltz isolates its remaining private Hermes internals inside `waltz/hermes_adapter/`. We plan to file upstream feature proposals on `NousResearch/hermes-agent` and migrate to official `PluginContext` APIs once available:

- Background connector dispatch (`tools.connectors.dispatch.dispatch_connector_call` → planned upstream proposal for `ctx.call_connector` + `connectors.read` capability under `plugins.isolation: host`)
- Host-isolated session key lookup (currently using the public in-process `gateway.session_context:get_session_env("HERMES_SESSION_KEY", "")` → planned upstream proposal for `ctx.session_key()` under `plugins.isolation: host`)
- Planned upstream proposals for declarative capability consent on `allow_gateway_injection` and lease-free background `ctx.fork_session(session_key=...)`

---

## License

MIT
