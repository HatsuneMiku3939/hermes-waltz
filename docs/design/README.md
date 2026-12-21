# Technical Design

- [000 — Core Automation Principles](000-principles.md): Mental model for always-on rhythm, deterministic core vs. model judgment, the five primitives, and attention-first safety principles.
- [001 — Kernel & Plugin Architecture](001-architecture.md): Four-layer Ports & Adapters layout, five-stage deterministic wake pipeline, two-stage triage filter, SQLite state schema, verified Hermes integration boundaries, and upstream contribution track.
- [002 — Vanished Item Detection & Bounded Refetch](002-vanished-item-refetch.md): First-class per-source vanished-item detection (`in_latest_poll`), batch-first read-only refetch interface, burst cap fallback, and `404`/`429`/`5xx` error semantics.
- [003 — Multi-Profile Isolation](003-multi-profile-isolation.md): Profile ownership across shared gateways, SQLite and dashboard discovery, scoped dispatch, scheduler workers and triage subprocesses.
- [004 — Read-Only Tool Polling](004-readonly-tool-polling.md): Dynamic route-level opt-in, deterministic read-only policy enforcement, plain MCP and plugin tool polling, and shared phone source refactoring.
- [005 — Unreachable Channel Warnings & Clean Route Re-binding](005-unreachable-channel-and-rebind.md): Per-route delivery health state, daily-brief retry loop guard, lossless `waltz_bind` re-binding, Hermes `inject_message` boundary, and Settings UI warning banners.
- [006 — Security Model & Trust Boundaries](006-security-model.md): Trust assumptions, attack surfaces (Connector, plain MCP, plugin polling, triage, multi-profile runtime, Dashboard API), control matrix, failure-mode semantics, and hardening backlog.
- [007 — Built-In Connectors](007-built-in-connectors.md): Adapter contracts, shared helper reuse, read-only allowlist additions, validation, registry, Dashboard API, and desktop UI wiring for built-in connectors (`googletasks`, `linear`, `notion`, etc.).
- [008 — Time Semantics and All-Day Item Contract](008-time-and-all-day-contract.md): Four-category time metadata model, source normalization rules (including Google Tasks date handling), unified `waltz/kernel/schedule.py` parsing, and consumer policies for Daily Brief, triage context, and `remind_before`.
- [009 — Item Lifecycle and Status Contract](009-item-lifecycle-and-status-contract.md): Separation between deterministic kernel `lifecycle` (`active`, `completed`, `cancelled`, `archived`, `deleted`) and verbatim display `status`, unified `waltz/kernel/lifecycle.py` resolution, source mappings, opt-in `lifecycle_map` for `notion` and `custom_sources`, and consumer filtering policies.

Design documents in Git describe intended architecture and contracts; they do not by themselves represent completed implementation.
