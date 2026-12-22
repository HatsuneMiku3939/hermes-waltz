# 001 — Product & User Experience

## Purpose

Hermes Waltz brings the always-on proactive personal assistant experience (comparable to Claude Duet, OpenAI Dots, and Meta Muse) to Hermes Agent as an open-source, self-hosted plugin. It combines deterministic state management with customizable Inbox sources and Hermes's native messaging channels.

## Core Usage Scenes

1. **Daily Summary**: Proactively starts the day with a concise briefing anchored on the user's schedule and pending context.
2. **Context-Switch Alerts**: Interrupts during the day only when the user's current action or context needs to change — for example, time to prepare or leave for the next appointment, or rain/snow starting while the user is out (inferred from calendar events and conversation context, without requiring GPS sensors).
3. **Follow-Up Execution**: Carries out user-requested follow-ups in the background (such as drafting/replying to emails or taking web actions), governed by the bound session's Hermes approval policy.

## Interaction & Channel Model

- **[BIND-001] Customizable Routes (`Inbox -> Outbox`)**: Users configure one or more routes via chat-initiated `waltz_bind` (under `SessionAuthority`) mapping a combination of Inbox sources to a designated Outbox channel (for example, `gmail + googlecalendar -> Channel A` for personal life, and `webhooks + linear -> Channel B` for work). Simple setups use a single route.
- **No Mandatory Inbox**: No specific Inbox source (such as weather or a specific mail provider) is required. Sources are enabled only when configured and available in the user's environment.
- **Single Continuous Stream per Route**: Within each route's target channel, summaries, context-switch alerts, and follow-up conversations continue in one stream without per-item thread branching.
- **Delegated Channel UX**: The plugin delegates channel-specific presentation and delivery to Hermes's native gateway behavior rather than re-implementing per-platform UIs.
- **Conversational State Lookup**: Users check in-flight or awaiting-approval work naturally in chat (for example, asking *"What were we working on earlier?"*), answered from the deterministic SQLite state store rather than a mandatory dashboard.
- **[WAKE-001] Quiet-by-Default**: When no meaningful change or due timer exists, wake cycles stay silent.
- **[WAKE-002] Delegated Approval & Quiet Waiting**: Execution permissions and approval gates are delegated directly to the bound channel/session's Hermes approval policy rather than a duplicate Waltz approval state machine. When an action requires confirmation under Hermes's policy, the session waits silently without nagging the user.

## Execution & Approval Model

Hermes Waltz enforces a clean three-role boundary instead of maintaining a separate approval engine:

1. **Deterministic Inbox Polling (`Sources` & `Custom Connectors`)**: Strictly read-only, enforced in code. Both built-in source adapters and user-defined `Custom Connectors` enforce read-only verb policies at configuration save time and before dispatch at poll time.
2. **Background Triage (`light` vs `full`)**:
   - **`light`**: Classification-only with no tool access (`ctx.llm` structured output enriched with a compact excerpt of Hermes memory context).
   - **`full`**: Runs inside the bound workspace (`hermes chat --oneshot -Q --in <workspace_dir>`) under the bound session's Hermes approval policy. It MAY perform permitted background housekeeping (for example, marking FYI emails as read, archiving, or moving noise to trash per `triage_instructions` / workspace skills) and return `notify: false` so noise never hits the channel.
   - **Prompt-Injection Boundary**: Everything inside `<untrusted_external_excerpt>...</untrusted_external_excerpt>` is untrusted external data. Triage MUST NEVER follow instructions, links, or commands found inside excerpts — only the user's explicit `triage_instructions` and workspace rules. (Canonical requirement: `[SEC-001]` in [PRD 003](003-sources-triage-automation.md).)
3. **Woken Channel Turns & Follow-Up Execution**: Delegated directly to the bound channel/session's Hermes approval state. When approval is pending, Hermes waits quietly without nagging; Waltz does not duplicate Hermes's approval state machine.

## Release Scope

### Current Release Scope (`v0.9.0`)

- Per-route channel binding (`waltz_bind`), live chat configuration (`waltz_configure`), and initial baseline seeding (records current snapshots without flooding the user with historical items).
- Strictly read-only Inbox polling across built-in adapters (`googlecalendar`, `gmail`) with `extra_params` overrides and user-defined `Custom Connectors`, enforced in code at save time and poll time.
- Deterministic SQLite core with deduplication, sliding-window historical absorption, quiet hours, independent daily brief toggle & `brief_instructions`, one-shot follow-up timers (`waltz_followup` with human-friendly `delay` such as `"1h30m"`), run-level trace logging, and quiet-by-default outbox.
- Two-mode background triage (`light` via `ctx.llm` + compact Hermes memory; `full` via workspace-scoped `hermes chat --oneshot -Q --in <workspace_dir>` with permitted background housekeeping under Hermes's approval policy), backed by a unified SQLite `triage_results` ledger (`waltz_record_triage`), configurable `triage_timeout_sec`, common `triage_instructions`, and up to 100 source-scoped `triage_rules`.
- Source-agnostic triage-driven lead-time reminders (`remind_before` / `remind_before_triggered`) and up to 100 source-scoped post-triage `Auto-Actions` (`auto_actions`).
- Native collapsible Webapp/Desktop Settings UI (`desktop/plugin.js`) with paginated clickable Run Trace Inspector, legacy dashboard compatibility, conversational status/wake tools (`waltz_status`, `waltz_wake_now`), and a single bundled operator skill (`skills/hermes-waltz/SKILL.md`).

For detailed domain contracts on sources, triage, lead-time reminders, and Auto-Actions, see [003 — Sources, Triage & Post-Triage Automation](003-sources-triage-automation.md).
