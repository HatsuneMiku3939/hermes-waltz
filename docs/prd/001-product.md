# 001 — Product & User Experience

## Purpose

Hermes Waltz brings the always-on proactive personal assistant experience (comparable to Claude Duet, OpenAI Dots, and Meta Muse) to Hermes Agent as an open-source, self-hosted plugin. It combines deterministic state management with customizable Inbox sources and Hermes's native messaging channels.

## Core Usage Scenes

1. **Daily Summary**: Proactively starts the day with a concise briefing anchored on the user's schedule and pending context.
2. **Context-Switch Alerts**: Interrupts during the day only when the user's current action or context needs to change — for example, time to prepare or leave for the next appointment, or rain/snow starting while the user is out (inferred from calendar events and conversation context, without requiring GPS sensors).
3. **Follow-Up Execution**: Carries out user-requested follow-ups in the background (such as drafting/replying to emails or taking web actions), gated by risk.

## Interaction & Channel Model

- **Customizable Routes (`Inbox -> Outbox`)**: Users configure one or more routes mapping a combination of Inbox sources to a designated Outbox channel (for example, `gmail + googlecalendar -> Channel A` for personal life, and `webhooks + linear -> Channel B` for work). Simple setups use a single route.
- **No Mandatory Inbox**: No specific Inbox source (such as weather or a specific mail provider) is required. Sources are enabled only when configured and available in the user's environment.
- **Single Continuous Stream per Route**: Within each route's target channel, summaries, context-switch alerts, and follow-up conversations continue in one stream without per-item thread branching.
- **Delegated Channel UX**: The plugin delegates channel-specific presentation and delivery to Hermes's native gateway behavior rather than re-implementing per-platform UIs.
- **Conversational State Lookup**: Users check in-flight or awaiting-approval work naturally in chat (for example, asking *"What were we working on earlier?"*), answered from the deterministic SQLite state store rather than a mandatory dashboard.
- **Risk-Tiered Execution & Quiet Waiting**: Low-risk actions may run automatically and report afterward; high-risk or irreversible external actions prepare drafts/inputs and wait at an approval gate (`awaiting-approval`). Pending approvals wait silently without nagging the user.
- **Quiet-by-Default**: When no meaningful change or due timer exists, wake cycles stay silent.

## Release Scope

### v0.1 (Read-Only MVP)

- Per-route channel binding (`waltz_bind`) with initial baseline seeding (records current snapshots without flooding the user with historical items).
- Customizable read-only Inbox source adapters (example built-ins: `googlecalendar`, `gmail`, plus extension slots for weather, Linear, webhooks, and custom adapters).
- Deterministic SQLite core with deduplication, daily brief schedules, 1-shot follow-up timers, two-stage triage filtering, and quiet-by-default outbox.
- Conversational tools (`waltz_bind`, `waltz_status`, `waltz_followup`, `waltz_wake_now`) and bundled operator skills (`SKILL.md` + `OPERATOR.md`).

### Deferred to v0.2+

- External write execution and interactive approval gates (`waltz_apply`, `waltz_approve`) for Level 2–4 actions (sending emails, submitting web forms, modifying external tickets).
