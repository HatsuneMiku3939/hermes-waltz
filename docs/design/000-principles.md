# 000 — Core Automation Principles

This document captures the foundational mental model behind Hermes Waltz before diving into concrete modules and schemas in [001 — Kernel & Plugin Architecture](001-architecture.md).

## 1. Always-On Is a Rhythm, Not a Continuous Loop

An always-on assistant is not literally running an LLM continuously. It alternates between long periods of zero-token sleep and short, bounded **wakes**. Each wake inspects external changes or due timers, decides whether anything requires the user's attention, persists its state, and goes back to sleep.

## 2. Deterministic Core, Semantic Model

Unattended automation fails when model judgment and state mutation are tangled together. Hermes Waltz separates them strictly:

- **Deterministic core (code + SQLite SSOT)** owns locking, deduplication, idempotent delivery, timer deadlines, retry safety, and permission gates.
- **Model judgment (LLM)** owns semantic triage (*"does this change require interrupting the user?"*), cross-source synthesis (*"the user is likely out based on calendar and chat, and rain is starting"*), and natural conversation.

If a process crashes or restarts mid-wake, SQLite remains the single source of truth so work resumes cleanly without losing events or sending duplicates.

## 3. The Five Core Primitives

Hermes Waltz organizes proactive work around five primitives, scoped per **route** (a user-configured mapping from a set of Inbox sources to one Outbox channel):

- **Event Inbox**: A durable, error-isolated queue of normalized observations from customizable read-only sources. Each item is fingerprinted by a `snapshot_hash` over stable fields so unchanged items never re-trigger work, and one failing source never blocks sibling sources.
- **Timers**: Separate from the Inbox, storing both recurring schedules (such as a morning summary) and dynamic one-shot **follow-ups** registered during conversation.
- **Durable State & Context**: External systems remain the source of truth for their own records; local state stores only pointers, snapshot hashes, pending follow-ups, and already-reported digests so continuity survives session compaction.
- **Permissions & Safety Boundaries**: All external content is wrapped as untrusted data (`untrusted_external_excerpt`) so Inbox inputs cannot hijack execution. Actions follow the four-level permission ladder defined in [001 — Product & User Experience](../prd/001-product.md) (Level 1 read-only through Level 4 irreversible external actions).
- **Quiet Outbox**: Most wakes should end in silence (**Quiet-by-default**). When nothing changed, zero LLM tokens are spent. Ordinary changes pass a lightweight triage filter before waking the user's main conversation stream, and delivery state is committed atomically only after the gateway accepts the message.

## 4. Human Attention Is the Scarce Resource

- **Interrupt only on context switch**: A new message or event alone is rarely worth interrupting the user. Speak when the user's action needs to change, when a scheduled summary is due, or when a user-requested follow-up fires.
- **Synthesize across sources**: Gather changes across all sources in a route and speak once with combined context rather than emitting fragmented per-source alerts.
- **Wait quietly at approval gates**: When a high-risk action pauses at `awaiting-approval`, wait silently without nagging until the user responds.
- **Earn autonomy gradually**: Validate signal-to-noise ratio and quietness in read-only mode (Level 1) before enabling reversible staging (Level 2) or approval-gated external writes (Level 3–4).
