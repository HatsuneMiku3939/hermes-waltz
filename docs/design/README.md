# Technical Design

- [000 — Core Automation Principles](000-principles.md): Mental model for always-on rhythm, deterministic core vs. model judgment, the five primitives, and attention-first safety principles.
- [001 — Kernel & Plugin Architecture](001-architecture.md): Four-layer Ports & Adapters layout, five-stage deterministic wake pipeline, two-stage triage filter, SQLite state schema, verified Hermes integration boundaries, and upstream contribution track.
- [002 — Vanished Item Detection & Bounded Refetch](002-vanished-item-refetch.md): First-class per-source vanished-item detection (`in_latest_poll`), batch-first read-only refetch interface, burst cap fallback, and `404`/`429`/`5xx` error semantics.
- [004 — Security Model & Trust Boundaries](004-security-model.md): Single-operator trust assumptions, trusted vs. untrusted zones, threat model (Hard vs. Soft controls), fail-closed/fail-safe semantics, operator hardening checklist, and known hardening gaps.

Design documents in Git describe intended architecture and contracts; they do not by themselves represent completed implementation.
