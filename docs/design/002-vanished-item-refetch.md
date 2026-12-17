# 002 — Vanished Item Detection & Bounded Refetch

## Purpose

Query-scoped Inbox sources such as Gmail (`in:inbox is:unread`), Google Calendar (`timeMin=now`, `timeMax=now+lookahead_hours`), and future first-class task/to-do sources only return items that currently match the poll query. When an item leaves the query window — because a user marked an email read, archived or deleted it, completed or canceled a task, or rescheduled/cancelled a calendar event — the next `poll()` simply omits that item.

Today, Hermes Waltz only synthesizes `status: "removed"` for vanished future `googlecalendar` events (`kind="calendar_event"`), and ignores vanished items for all other sources. Even for `googlecalendar`, synthesizing `"removed"` cannot distinguish a deleted/cancelled event from an event postponed beyond `lookahead_hours`.

This design introduces **first-class, per-source vanished-item tracking with bounded batch refetch** so triage receives the actual terminal or updated state of items that disappeared since the immediately preceding successful poll — without introducing N+1 API storms, infinite re-triage loops, or Custom Connector complexity.

---

## Scope & Non-Goals

### In Scope

- First-class `SourceAdapter` implementations (`googlecalendar`, `gmail`, and future first-class task/to-do adapters).
- Per-source opt-in/default configuration via `source_configs.<source>.track_vanished` (boolean) and optional `max_refetch_per_poll` (integer cap, default `10`).
- Exact-once vanished detection against the immediately preceding successful poll's direct item set (`inbox_events.in_latest_poll`).
- Batch-first read-only refetch interface (`refetch_items(item_ids: list[str])`) enforced by `READONLY_CONNECTOR_ALLOWLIST`.
- Deterministic fallback to synthetic `status: "vanished"` when the per-poll cap is exceeded or a transient error (`429`, `5xx`, timeout) occurs, and deterministic `status: "deleted"` mapping for `404` / `410 Gone` / `Not Found`.

### Out of Scope (YAGNI)

- **Custom Connectors (`GenericConnectorSource`)**: Not supported. Custom Connectors only configure a single list/search tool and remain exempt from vanished refetch.
- **Multi-poll carry-over queues or retry counters for vanished items**: Transient refetch failures fall back immediately to `status: "vanished"` rather than adding per-item retry state or causing retry storms.
- **Write/mutation actions during refetch**: Refetch is strictly read-only and happens inside Stage 2 before triage.

---

## Configuration & First-Class Defaults

Per-source configuration lives under `route.settings["source_configs"][<source>]`:

- `track_vanished` (`bool`): Enables vanished-item detection and refetch for that first-class source.
  - `googlecalendar`: default **`true`** (preserves and upgrades existing vanished-event detection so deleted/cancelled events and rescheduled events are distinguished accurately).
  - `gmail`: default **`false`** (bulk read/archive operations are common in email; operators opt in explicitly when they want read/archive/delete state transitions sent to triage).
  - Future first-class task/to-do sources (e.g., Google Tasks, Todoist, Linear): default **`true`** (task completion/cancellation is low-frequency and high-signal for triage and follow-up cleanup).
  - `weather`: not applicable (stateless forecast snapshots; ignored/unsupported).
- `max_refetch_per_poll` (`int`, optional, range `1..50`, default `10`): Maximum number of vanished items refetched from the external API in a single poll cycle for that source.

Validation lives in `waltz/sources/validation.py` (`validate_source_configs`) and applies identically to `waltz_configure` and the Dashboard API.

---

## Exact-Once Detection Contract (`in_latest_poll`)

Tracking vanished items by comparing `inbox_events.last_seen_at == source_state.last_ok_at` has a subtle loop hazard: if a vanished item is refetched (for example, a Gmail message marked read with `unread: false`) and written back through `upsert_and_diff_events`, updating `last_seen_at` to `started_iso` would cause the item to appear in the next poll's vanished set again, creating an infinite loop.

To prevent this deterministically, `inbox_events` gains an additive column:

```sql
ALTER TABLE inbox_events ADD COLUMN in_latest_poll INTEGER NOT NULL DEFAULT 0;
```

Lifecycle per source on every **healthy, non-truncated** poll (`outcome.ok and not outcome.truncated`):

1. **Candidate Selection**: Before updating `in_latest_poll` for the current poll, query `inbox_events` for `(route_id, source)` rows where `in_latest_poll = 1` and `item_id` is not in the current direct `poll()` result set (`polled_ids`).
   - **Time-Window Natural Expiry Guard (`lookahead_hours`)**: For time-windowed sources like `googlecalendar` (`poll()` queries `[now, now + lookahead_hours]`), items whose `metadata["start"]` is already `<= started_dt` naturally elapsed into the past and MUST be excluded from vanished candidates (preserving existing `after_utc=started_dt` semantics). Their `in_latest_poll` flag is cleared to `0` silently.
   - **Seed Exclusion**: During `seed=True` baseline runs, vanished detection does not run; direct `poll()` items are simply marked `in_latest_poll = 1`.
   - **Truncation & Error Guard**: If `not outcome.ok` or `outcome.truncated` (the bounded pagination cap of `max_pages=5` / `max_total_items=50` was reached), vanished detection is skipped for that source and existing `in_latest_poll` flags for that source are left unchanged so items pushed past page 5 never trigger false vanished alerts.
2. **State Update After Refetch/Fallback**:
   - Items returned directly by `adapter.poll()` are upserted with `in_latest_poll = 1`.
   - Items produced via `refetch_items(...)` or synthetic `"deleted"` / `"vanished"` fallback — as well as naturally elapsed calendar items — are persisted with `in_latest_poll = 0`.
3. **Zero-Loop Guarantee**: Because every refetched or fallback item exits the active poll set (`in_latest_poll = 0`), it is surfaced to triage **at most once** per disappearance. If the item later re-enters the source query (for example, the user marks the email unread again or reopens a task), the next direct `poll()` sets `in_latest_poll = 1` and resumes normal tracking automatically.

---

## Adapter Interface & Read-Only Security Boundary

### Optional Batch-First Refetch Protocol

In `waltz/kernel/ports.py`, `SourceAdapter` remains minimal (`name`, `poll()`), and an optional protocol (or duck-typed capability checked by the kernel) defines batch refetch:

```python
@dataclass(frozen=True)
class RefetchResult:
    """Outcome of a bounded batch refetch for vanished item IDs."""

    items: list[InboxItem] = field(default_factory=list)
    deleted_ids: list[str] = field(default_factory=list)
    failed_ids: list[str] = field(default_factory=list)
    error: str | None = None
```

First-class adapters that support refetch expose:

- `track_vanished: bool` (attribute/property reflecting configured value or adapter default)
- `max_refetch_per_poll: int` (attribute/property, default `10`)
- `refetch_items(item_ids: list[str]) -> RefetchResult`

Using a list-based signature (`item_ids: list[str]`) lets future adapters (e.g., Linear/GitHub GraphQL) resolve multiple IDs in a single API request while single-item REST adapters (`gmail`, `googlecalendar`) loop internally behind the same kernel contract.

### Read-Only Allowlist Additions (`waltz/sources/connector_port.py`)

First-class refetch tools MUST be explicitly added to `READONLY_CONNECTOR_ALLOWLIST` and validated via `enforce_readonly_allowlist(...)` before every call:

- `connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID`
  - Invoked with `user_id=self._user_id`, `message_id=item_id`, `format="metadata"` (headers, labels, and snippet without heavy MIME bodies, keeping token cost and prompt-injection surface minimal).
  - Normalizes into the same `InboxItem` schema and `snapshot_hash` fields (`id`, `threadId`, `labels`, `timestamp`) as `GmailSource.poll()`, so a transition from `UNREAD` to read/archived produces a new `snapshot_hash` with `unread: False` and updated `labels`.
- `connectors__googlecalendar__EVENTS_GET`
  - Invoked with `calendar_id=self._calendar_id`, `event_id=item_id`.
  - If Google Calendar returns `status: "cancelled"`, normalizes into an `InboxItem` with `status: "cancelled"` and updated `snapshot_hash`.
  - If the event still exists and was rescheduled outside `lookahead_hours`, normalizes into an `InboxItem` with its updated `start`/`end` and `snapshot_hash` so triage sees the new schedule rather than a false deletion.

---

## Burst Protection & Error Semantics

When vanished candidates are detected for a `track_vanished=True` source:

1. **Cap Exceeded (`len(vanished_candidates) > max_refetch_per_poll`) — Fallback (Option A)**:
   - Do **not** issue any refetch API calls for this burst (protects against bulk email mark-read or bulk task cleanup causing N+1 API spikes).
   - Synthesize `status: "vanished"` items for the vanished candidates using their last stored metadata (`metadata["status"] = "vanished"`, `metadata["vanished_at"] = started_iso`, `snapshot_hash = compute_snapshot_hash({"id": stored.item_id, "status": "vanished"})`).
   - Record a concise diagnostic note in run `trace_json` (e.g., `vanished_refetch_capped: true`, candidate count, cap).
2. **Within Cap (`1 <= len(vanished_candidates) <= max_refetch_per_poll`)**:
   - Call `adapter.refetch_items([item.item_id for item in vanished_candidates])`.
   - **Fetched (`result.items`)**: Append to `polled_items` (marked `in_latest_poll = 0`). Because `snapshot_hash` reflects the new state (e.g., `unread: False`, `status: "cancelled"`, or moved `start`), `upsert_and_diff_events` emits them into `changed_items` for triage.
   - **Not Found (`result.deleted_ids` — HTTP `404`, `410 Gone`, or `NOT_FOUND` error)**: Not treated as a source error. Synthesize `status: "deleted"` (`metadata["status"] = "deleted"`, `metadata["deleted_at"] = started_iso`, `snapshot_hash = compute_snapshot_hash({"id": stored.item_id, "status": "deleted"})`) and mark `in_latest_poll = 0`.
   - **Transient Failure (`result.failed_ids` — HTTP `429`, `5xx`, timeout, or unexpected exception) — Single-Attempt Fallback (Option 1)**:
     - Record a non-fatal warning in `source_errors` / run `trace_json` (without aborting the wake or failing sibling sources).
     - Synthesize `status: "vanished"` (`metadata["status"] = "vanished"`, `metadata["vanished_at"] = started_iso`, `metadata["refetch_error"] = <bounded error>`) and mark `in_latest_poll = 0`.
     - No multi-poll retry queue is created, preventing retry storms while still informing triage that the item left the query window.

---

## Inactive Statuses & Downstream Compatibility

- `_INACTIVE_ITEM_STATUSES` in both `waltz/kernel/engine.py` and `waltz/kernel/store.py` expands from `{"removed", "cancelled", "canceled"}` to `{"removed", "cancelled", "canceled", "deleted", "vanished"}`.
- Daily Brief `upcoming_events` and `active_inbox_items`, as well as cross-source `reference_context`, continue to exclude inactive statuses automatically, and `remind_before` lead-time reminders do not fire for deleted/cancelled/vanished items.
- Triage (`light` and `full`) receives refetched items through the standard `changed_items` path, wrapped inside `<untrusted_external_excerpt>` with no change to existing trust boundaries or Two-Step Wake Delivery.
