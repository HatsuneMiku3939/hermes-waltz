# Product Requirements

- [001 — Product & User Experience](001-product.md): Core usage scenes, route mapping (`Inbox -> Outbox`), quiet-by-default behavior, delegated Hermes approval model, and `v0.9.0` release scope.
- [002 — Settings UI & Operator Controls](002-settings-ui.md): Hermes Webapp `Waltz` sidebar UI, collapsible sections with live status summaries, deterministic health badges, JSON route export/import, zero-redeploy per-route configuration, chat parity (`waltz_configure`), and paginated clickable Run Trace Inspector with item-level replay.
- [003 — Sources, Triage & Post-Triage Automation](003-sources-triage-automation.md): Built-in sources & read-only Custom Connectors, two-mode triage (`light`/`full` + `triage_results` ledger + source-scoped `Triage Rules`), `remind_before` lead-time reminders, post-triage `Auto-Actions`, and chat-first Triage Sandbox & item-level "Why" replay (`[TRG-004]`).
- [004 — Built-In Inbox Connectors](004-built-in-connectors.md): Canonical catalog, defaults, read-only invariants, and lifecycle contracts for all five first-class built-in hosted connectors (`googlecalendar`, `gmail`, plus planned `googletasks`, `linear`, and `notion`).

## Requirement IDs & Acceptance Criteria

Core behavioral invariants across these PRDs carry stable domain-prefixed requirement IDs (`[<DOMAIN>-NNN]`). Their acceptance criteria (`<DOMAIN>-AC-NNN`) and lowest-cost test layer assignments (`L1`/`L2`/`L3`) are maintained centrally in [Acceptance Criteria & Test Layer Map](../testing/acceptance-criteria.md) under the policy defined in [Design 010 — Test Strategy, Pyramid, and Lightweight AC Mapping](../design/010-test-strategy.md).
