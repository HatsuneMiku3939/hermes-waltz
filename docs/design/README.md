# Technical Design

- [000 — Core Automation Principles](000-principles.md): Mental model for always-on rhythm, deterministic core vs. model judgment, the five primitives, and attention-first safety principles.
- [001 — Kernel & Plugin Architecture](001-architecture.md): Four-layer Ports & Adapters layout, five-stage deterministic wake pipeline, two-stage triage filter, SQLite state schema, verified Hermes integration boundaries, and upstream contribution track.
- [002 — Vanished Item Detection & Bounded Refetch](002-vanished-item-refetch.md): First-class per-source vanished-item detection (`in_latest_poll`), batch-first read-only refetch interface, burst cap fallback, and `404`/`429`/`5xx` error semantics.
- [003 — Multi-Profile Isolation](003-multi-profile-isolation.md): Profile ownership across shared gateways, SQLite and dashboard discovery, scoped dispatch, scheduler workers and triage subprocesses.
- [004 — Read-Only Tool Polling](004-readonly-tool-polling.md): Operator-managed per-profile allowlists, three-layer read-only policy enforcement, plain MCP and plugin tool polling, and shared phone source refactoring.

Design documents in Git describe intended architecture and contracts; they do not by themselves represent completed implementation.
