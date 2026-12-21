# 008 — Time Semantics and All-Day Item Contract

## Purpose

This document defines the unified time metadata contract across Waltz Inbox sources and kernel consumers, including how date-only (`YYYY-MM-DD`) and `all_day` items behave in Daily Briefs, triage reference context, `remind_before` lead-time triggers, historical absorption, and vanished-item window expiry.

Related documents:
- [Design 001 — Kernel & Plugin Architecture](001-architecture.md)
- [Design 007 — Built-In Connectors](007-built-in-connectors.md)
- [PRD 004 — Built-In Inbox Connectors](../prd/004-built-in-connectors.md)
- Public GitHub issue `#79`

---

## 1. Problem Statement and Scope

Time metadata and date-only handling are currently fragmented across sources and kernel stages:

1. **Inconsistent source keys**: Calendar sources emit `start` and `end`, `PhoneRemindersSource` emits `due`, `due_date`, `all_day`, and `timestamp` without `due_at`, and `GoogleTasksSource` emits raw UTC midnight timestamps (`YYYY-MM-DDT00:00:00.000Z`) for date-only tasks.
2. **Duplicated kernel parsing**: Separate parsers with conflicting rules live in `waltz/kernel/ingestion.py`, `waltz/kernel/briefing.py` (live and cached fallback paths), `waltz/kernel/store/inbox.py`, `waltz/kernel/store/schema.py`, and `waltz/kernel/wake_stages.py`.
3. **Calendar-only all-day handling**: `_extract_brief_upcoming_sort_time()` in `waltz/kernel/briefing.py` restricts date-only parsing to `item.kind == "calendar_event"` and `metadata["start"]`. Date-only reminders, Linear issues, Notion rows, and Google Tasks are excluded from Daily Brief `upcoming`, stale fallback entries, and triage `reference_context`.
4. **Silent bugs with `YYYY-MM-DD` and UTC midnight**:
   - `upsert_and_diff_events()` in `waltz/kernel/store/inbox.py` parses `metadata["timestamp"]` with `parse_utc_timestamp()`, which turns `YYYY-MM-DD` into `00:00:00+00:00` in Python 3.11+ and silently absorbs newly created all-day `phone_reminders` and `phone_calendar` items as `historical_absorbed` once `seeded_at` passes `00:00Z`.
   - `_resolve_vanished_items()` in `waltz/kernel/wake_stages.py` compares `parse_utc_timestamp(raw_start) <= started_dt`, causing mid-day (or UTC-negative previous-evening) cancellations of all-day calendar events to be skipped as already elapsed.

### Goals

- Establish one metadata contract for observed times, event intervals, deadlines, and reserved durations.
- Centralize timed and all-day schedule parsing in a single pure-Python kernel module (`waltz/kernel/schedule.py`).
- Surface `all_day` items from every source consistently in Daily Brief `upcoming` (live and stale fallback) and triage `reference_context` under `route.timezone`, without starving timed meetings under `max_upcoming` caps.
- Keep `remind_before` lead-time alerts restricted to timed items (both in evaluation and triage persistence).
- Fix date-only bugs in `upsert_and_diff_events()` historical absorption and `_resolve_vanished_items()` window expiry.

### Non-Goals

- Adding a route-level `all_day_reminder_time` setting (see Section 7).
- Implementing parsing, storage, or UI for `duration` in this iteration (the key and format are reserved for future work).
- Adding SQLite schema migrations (`inbox_events.metadata_json` already stores all metadata fields).

---

## 2. Time Semantic Model

Every time value emitted by an Inbox source falls into one of four semantic categories:

| Category | Meaning | Canonical Keys | Scheduled / Briefable | Notes |
| --- | --- | --- | --- | --- |
| 1. Observed / Occurred Time | When an item arrived or changed | `timestamp` | No (display and ordering) | Gmail receive time, issue `updatedAt`, Notion `last_edited_time` |
| 2. Event Interval | When an event starts and ends | `start`, optional `end` | Yes | Calendar events (`googlecalendar`, `phone_calendar`) |
| 3. Deadline / Due | When an item is due | `due_at` | Yes | Reminders, tasks, issues (`phone_reminders`, `googletasks`, `linear`, `notion`, custom sources) |
| 4. Duration *(reserved)* | How long an item takes or lasts | `duration` | Not yet | Reserved as an ISO-8601 duration string (for example `PT30M`, `P1D`); ignored by kernel scheduling until needed |

Kernel-internal timestamps (`TimerRecord.due_at`, `first_seen_at`, `last_seen_at`, `last_ok_at`, `daily_brief_time`, `quiet_hours`) remain governed by the kernel and are outside the source metadata contract.

---

## 3. Value Formats and `all_day` Rules

Scheduled fields (`start`, `end`, `due_at`) use two value precisions:

1. **Timed**: Timezone-aware ISO-8601 datetime string (for example `2026-12-20T14:00:00+09:00` or `2026-12-20T05:00:00Z`). Naive datetimes without timezone offsets are not treated as valid timed schedules.
2. **Date-only (All-day)**: Strict `YYYY-MM-DD` calendar date string with no timezone. The kernel interprets date-only values in `route.timezone` (falling back to UTC when unset or invalid).

### `all_day` Flag Contract

- **Source responsibility**: When a source knows an item is all-day or date-only, it SHOULD normalize the scheduled field (`start` or `due_at`) to `YYYY-MM-DD` and set `all_day: true` in `metadata`.
- **Kernel responsibility**: The kernel treats an item as all-day when **either** `metadata.get("all_day") is True` **or** the primary scheduled field (`start` or `due_at`) matches strict `YYYY-MM-DD`.
  - Custom MCP/plugin/connector sources that omit `all_day` still get all-day handling automatically when `due_at` is `YYYY-MM-DD`.
  - If a source emits `all_day: true` together with a valid ISO datetime (for example `2026-12-20T00:00:00+09:00`), the kernel respects `all_day: true` and extracts the calendar date via `parse_date_only_iso()` or full `datetime.fromisoformat().date()` validation (never raw string slicing), returning `None` if empty or invalid.

---

## 4. Source Normalization Contract

All eight built-in and generic source adapters align with the contract as follows (adapters reuse `parse_date_only_iso` from `waltz.kernel.schedule` rather than duplicating date regexes):

| Source | Module | Normalized Time Metadata | Compatibility Notes |
| --- | --- | --- | --- |
| `gmail` | `waltz/sources/gmail.py` | `timestamp` | Unchanged; observed time only. |
| `googlecalendar` | `waltz/sources/googlecalendar.py` | `start`, `end`, `all_day: true` (when `start` is `YYYY-MM-DD`) | Existing `start`/`end` values unchanged. |
| `phone_calendar` | `waltz/sources/phone.py` | `start`, `end`, `timestamp` (`= start`), `all_day: true` (when raw `all_day` is truthy or `start` is `YYYY-MM-DD`) | Keep `timestamp = start` for backward compatibility. |
| `phone_reminders` | `waltz/sources/phone.py` | `due_at` (`= (due_date or due) if all_day else (due or due_date)`), `all_day`, `timestamp` (`= due or due_date`), `due`, `due_date` | Prefer `due_date` over `due` when `all_day` is true so UTC-converted local midnights cannot shift the date back in UTC+ zones; keep `due`, `due_date`, and `timestamp` for backward compatibility. |
| `linear` | `waltz/sources/linear.py` | `due_at` (`YYYY-MM-DD`), `timestamp` (`updatedAt`), `all_day: true` (when `due_at` is `YYYY-MM-DD`) | Linear `dueDate` is date-only. |
| `notion` | `waltz/sources/notion.py` | `due_at` (`YYYY-MM-DD` or ISO datetime), `timestamp` (`last_edited_time`), `all_day: true` (when `due_at` is `YYYY-MM-DD`) | Supports both date-only and timed Notion date properties. |
| `googletasks` | `waltz/sources/googletasks.py` | `due_at` (`YYYY-MM-DD`), `timestamp` (`updated`), `all_day: true` (when `due_at` is present) | See Google Tasks date rule below. |
| Custom (`generic_*`) | `waltz/sources/item_mapping.py` | `timestamp`, optional `due_at` | Unchanged; kernel auto-detects `YYYY-MM-DD` in `due_at`. |

### Google Tasks Date Normalization Rule

Google Tasks API does not store due times. It returns the user's chosen calendar date with a fixed UTC midnight suffix (`YYYY-MM-DDT00:00:00.000Z`), not a localized midnight converted to UTC.

- **Do not** convert the timestamp into `route.timezone` before extracting the date. In UTC-negative timezones (such as `America/Los_Angeles` or `America/New_York`), converting `2026-12-21T00:00:00.000Z` to local time shifts the due date back by one day to `2026-12-20`.
- Extract the calendar date in `GoogleTasksSource` (via `parse_date_only_iso()` or full `datetime.fromisoformat(due).date().isoformat()`) and emit `due_at = "YYYY-MM-DD"` with `all_day = True`.
- This keeps `GoogleTasksSource` independent of `route.timezone`; the kernel applies `route.timezone` once during window evaluation.
- *UTC boundary note for `due_lookahead_days`*: `dueMax` is computed from `now_utc + timedelta(days=due_lookahead_days)` (defaults to `None`). In UTC+ timezones before local midnight crosses UTC midnight, `dueMax` stops at the previous UTC date's `23:59:59Z`; operators who want exact local-day coverage can leave `due_lookahead_days` unset or add one day of margin.

### Snapshot Hash Stability

Adding normalized fields (`due_at`, `all_day`) to `InboxItem.metadata` MUST NOT alter existing `snapshot_hash` inputs where doing so would cause unnecessary one-time `changed` wakes for already-stored items. Keep existing hash input shapes stable (for example `GoogleTasksSource` keeps raw `due` in `stable_fields["due"]`, and `PhoneRemindersSource` keeps `timestamp = due or due_date` in `stable_fields`).

---

## 5. Unified Kernel Schedule Module (`waltz/kernel/schedule.py`)

Create a pure-Python module `waltz/kernel/schedule.py` using only Python standard library modules (`collections.abc`, `dataclasses`, `datetime`, `typing`, `zoneinfo`). It has zero imports from `waltz/sources/`, `hermes_cli`, or `gateway`, passes `mypy --strict`, and stays acyclic under `tests/waltz/kernel/test_import_graph.py`.

### Data Types

```python
@dataclass(frozen=True)
class TimedSchedule:
    at_utc: datetime
    end_utc: datetime | None = None


@dataclass(frozen=True)
class AllDaySchedule:
    start_date: date
    end_date: date  # exclusive end date; single-day items use start_date + 1 day


ItemSchedule = TimedSchedule | AllDaySchedule
```

### Core Functions

1. **`parse_aware_utc_iso(value: Any) -> datetime | None`**
   Parses a timezone-aware ISO-8601 datetime string (requiring a date-time separator `T` or space and non-null `tzinfo`) and returns UTC `datetime`.
2. **`parse_date_only_iso(value: Any) -> date | None`**
   Parses a strict 10-character `YYYY-MM-DD` string and returns `date`.
3. **`parse_all_day_date(value: Any) -> date | None`**
   Parses a strict `YYYY-MM-DD` string via `parse_date_only_iso()`, or validates a full ISO-8601 datetime string via `datetime.fromisoformat(text).date()` (rejecting malformed trailing garbage and empty strings).
4. **`resolve_route_timezone(timezone_name: str | None) -> ZoneInfo | timezone`**
   Resolves an IANA timezone name, falling back to `UTC`.
5. **`extract_item_schedule(metadata: Mapping[str, Any] | None) -> ItemSchedule | None`**
   Finds the first non-empty scheduled field across `("start", "due_at")` without filtering on `item.kind` (so an empty `start: ""` falls through to `due_at`):
   - If `metadata.get("all_day") is True`: parses `start_date` via `parse_all_day_date(raw_primary)` (returning `None` if invalid/empty). When the primary key was `"start"`, also checks `parse_all_day_date(metadata.get("end"))` and uses it as `end_date` if strictly greater than `start_date`; otherwise sets `end_date = start_date + timedelta(days=1)`. Returns `AllDaySchedule`.
   - Else if `parse_aware_utc_iso(raw_primary)` succeeds: when the primary key was `"start"`, also parses optional `end_utc = parse_aware_utc_iso(metadata.get("end"))`. Returns `TimedSchedule`.
   - Else if `parse_date_only_iso(raw_primary)` succeeds: when the primary key was `"start"`, checks `parse_date_only_iso(metadata.get("end"))` for exclusive `end_date > start_date`, else `start_date + timedelta(days=1)`. Returns `AllDaySchedule`.
   - Otherwise returns `None`.
6. **`resolve_upcoming_sort_time(schedule: ItemSchedule, *, route_tz: ZoneInfo | timezone, now_utc: datetime, window_start: datetime, window_end: datetime) -> datetime | None`**
   - For `TimedSchedule`: returns `schedule.at_utc` if `window_start <= schedule.at_utc <= window_end`, else `None`.
   - For `AllDaySchedule`: computes `start_utc` and `end_utc` from `datetime(d.year, d.month, d.day, tzinfo=route_tz).astimezone(UTC)` across `[start_date, end_date)`. Returns `start_utc` if `start_utc <= window_end and end_utc > now_utc`, else `None`.
7. **`extract_remind_before_target(metadata: Mapping[str, Any] | None) -> datetime | None`**
   Returns a UTC `datetime` eligible for `remind_before` lead-time triggers:
   - If `metadata.get("all_day") is True`, returns `None`.
   - Calls `extract_item_schedule(metadata)`: returns `schedule.at_utc` for `TimedSchedule`, or `None` for `AllDaySchedule` (preventing date-only items from falling through to `timestamp`).
   - If `extract_item_schedule(metadata)` returns `None`, falls back to `parse_aware_utc_iso(metadata.get("timestamp"))` for backward compatibility with existing custom items and tests.

Dead private timestamp helpers in `waltz/kernel/ingestion.py` (`_parse_aware_utc_iso`, `_parse_date_only_iso`, `_resolve_route_timezone`, `_extract_scheduled_time`) and `waltz/kernel/store/schema.py` (`_parse_aware_utc_timestamp`) are removed once callers migrate to `waltz/kernel/schedule.py`. `_extract_future_event_time` in `ingestion.py` (re-exported by `engine.py` for existing tests) delegates directly to `extract_remind_before_target(item.metadata)`.

---

## 6. Consumer Policies and Integration Points

| Consumer | `TimedSchedule` | `AllDaySchedule` |
| --- | --- | --- |
| **Daily Brief `upcoming` (live)** | Included when inside `[window_start, window_end]` | Included when `[start_date, end_date)` in `route_tz` overlaps `(now_utc, window_end]`, regardless of `item.kind` |
| **Daily Brief `upcoming` (stale cached fallback)** | Same as live | Same as live via `_collect_cached_fallback_upcoming()` |
| **Triage `reference_context` (`upcoming_items`)** | Included when inside lookahead window | Included using `route_tz` so triage sees today's all-day events and tasks |
| **`remind_before` persistence & trigger** | Persisted by triage and evaluated at configured minute offsets | Filtered out at triage persistence and skipped at evaluation |
| **Historical absorption (`upsert_and_diff_events`)** | Guarded by `parse_aware_utc_iso(metadata["timestamp"])` | Skipped when `all_day: true` or `timestamp` is date-only (`YYYY-MM-DD`) |
| **Vanished-item window expiry (`_resolve_vanished_items`)** | Elapsed when `schedule.at_utc <= started_dt` | Elapsed when `end_utc <= started_dt` (`schedule.end_date` `00:00` in `route_tz`) |
| **Specific-time alert for an all-day item** | `remind_before` or follow-up timer | Operator-defined `auto_actions` schedules a follow-up timer via `waltz_followup` |

### Same-Day `max_upcoming` Starvation Prevention

Because `AllDaySchedule` items resolve to local `00:00` (`start_utc`), sorting strictly by `sort_dt` would place all date-only tasks and issues due today ahead of today's timed meetings (`09:30`, `10:00`, etc.). On a busy day with 10-15 due tasks, `max_upcoming` caps in `build_reference_context()` (`10`) and Daily Brief (`15`) would evict timed meetings.

To prevent starvation:
1. Sort upcoming candidates by `(local_date, 1 if isinstance(schedule, AllDaySchedule) else 0, sort_dt, source, item_id)` where `local_date = sort_dt.astimezone(route_tz).date()`. Within the same local calendar day, timed meetings always appear before all-day/date-only items; across days, chronological order is preserved.
2. In `waltz/kernel/briefing.py`, compute `upcoming_seen_keys` from the **post-slice** `[:_DAILY_BRIEF_MAX_UPCOMING]` entries rather than all pre-slice candidates so any non-calendar all-day tasks evicted by the cap still fall back into `active_inbox_items`.

### Integration Details

1. **`waltz/kernel/briefing.py`**
   - Replace `_extract_brief_upcoming_sort_time()` with `extract_item_schedule()` + `resolve_upcoming_sort_time()`.
   - Update `_collect_cached_fallback_upcoming()` to accept `route_timezone: str | None` and `route_tz: ZoneInfo | timezone`, pass `route_timezone=route_timezone` to `self._store.build_reference_context(...)`, and evaluate cached entries with `extract_item_schedule()` + `resolve_upcoming_sort_time()`.
   - Emit `"all_day": True` in `_compact_brief_upcoming_item()` whenever `isinstance(schedule, AllDaySchedule)` (not only when `metadata["all_day"]` was pre-populated), and preserve `raw.get("all_day") is True` in `_sanitize_brief_upcoming_entry()` (which `waltz/kernel/payload.py` also calls during synthesis/retry).
   - Apply same-day timed-before-all-day sorting and post-slice `upcoming_seen_keys`.
2. **`waltz/kernel/store/inbox.py`**
   - Add optional `route_timezone: str | None = None` parameter to `build_reference_context()` (defaulting to `UTC` for backward compatibility), evaluate upcoming items with `extract_item_schedule()` + `resolve_upcoming_sort_time()`, and sort with the same-day timed-before-all-day key.
   - Update `_compact_reference_item()` to include `end`, `location` (capped at 120 chars), and `"all_day": True` whenever `isinstance(schedule, AllDaySchedule)`.
   - Update `upsert_and_diff_events()` historical absorption guard: skip historical absorption when `item.metadata.get("all_day") is True`, and parse `metadata["timestamp"]` with `parse_aware_utc_iso()` instead of `parse_utc_timestamp()` so date-only `YYYY-MM-DD` strings are never stamped as UTC midnight.
3. **`waltz/kernel/wake_stages.py`**
   - Pass `route_timezone=route.timezone` when calling `self._store.build_reference_context(...)`.
   - Pass `route.timezone` (or `route_tz`) into `_resolve_vanished_items()` and use `extract_item_schedule(stored.metadata)` so `AllDaySchedule` items only expire after `end_utc <= started_dt` in `route_tz`.
   - Use `extract_remind_before_target(item.metadata)` in `_evaluate_due_reminders()`, and guard `_persist_triage_remind_before()` so `remind_before` offsets are only persisted and traced for items where `extract_remind_before_target(matched.metadata) is not None`.
4. **`waltz/hermes_adapter/filter_port.py` and `waltz/hermes_adapter/tool_schemas.py`**
   - Add a one-line note to the `remind_before` prompt/schema description stating that `remind_before` applies only to timed timestamps (not date-only / `all_day` items).

---

## 7. Design Decision: Why Not `all_day_reminder_time` (`#79`)

Issue `#79` proposed adding a route-level `all_day_reminder_time` setting (default `09:00`) so date-only Apple Reminders could enter the `remind_before` path.

We rejected that approach for three reasons:

1. **Distorted lead-time semantics**: A date-only item has no due time. Anchoring it to `09:00` causes a `remind_before: ["1h"]` rule to fire at `08:00` with `minutes_until_start: 60`, which misrepresents the item.
2. **Redundant configuration surface**: Adding a global route setting for one source's all-day behavior creates special-case divergence between all-day calendar events and all-day tasks/reminders.
3. **Overlap with existing primitives**: Daily Brief already delivers morning summaries of today's items, and `auto_actions` with `waltz_followup` already handles explicit specific-time reminders when an operator wants one.

---

## 8. Verification Plan

When implementing this design, add or update unit tests covering:

- **`waltz/kernel/schedule.py`**:
  - Timed ISO-8601 (`Z` and numeric offsets), naive datetime rejection, strict `YYYY-MM-DD`, multi-day exclusive `end_date` (for both `YYYY-MM-DD` and `all_day: true` midnight ISO strings), invalid trailing-garbage rejection, empty `start: ""` falling through to `due_at`.
  - Timezone boundary tests across UTC+ (`Asia/Tokyo`), UTC, and UTC- (`America/Los_Angeles`) including DST transitions.
  - `extract_remind_before_target()` returning `None` for all-day items (even when `timestamp` is present) while preserving timed `start`/`due_at`/`timestamp` fallback.
- **Kernel integration**:
  - Daily Brief `upcoming` (both live and `_collect_cached_fallback_upcoming()` stale fallback) includes date-only reminders, Linear issues, Notion rows, Google Tasks, custom sources, and calendar events with `all_day: true`.
  - Same-day timed meetings sort ahead of same-day all-day items under `max_upcoming` caps, and evicted non-calendar all-day items fall back to `active_inbox_items`.
  - `build_reference_context(..., route_timezone=...)` includes all-day items with derived `all_day: true` and `location`.
  - `upsert_and_diff_events()` does not historically absorb newly created all-day `phone_reminders`/`phone_calendar` items after `00:00Z`.
  - `_resolve_vanished_items()` detects mid-day and UTC-negative previous-evening cancellations of all-day calendar events while still expiring elapsed timed events.
  - `_persist_triage_remind_before()` and `_evaluate_due_reminders()` ignore all-day items and still persist/fire timed items.
- **Source adapters**:
  - `GoogleTasksSource`: `YYYY-MM-DDT00:00:00.000Z` normalized to `due_at: "YYYY-MM-DD"` + `all_day: true` without timezone shift (update existing `tests/waltz/sources/test_googletasks.py` expectation).
  - `PhoneRemindersSource`: `due_at` prefers `due_date` over `due` when `all_day=True`, preserves `due`/`due_date`/`timestamp` and `snapshot_hash`.
  - `PhoneCalendarSource`, `GoogleCalendarSource`, `LinearSource`, `NotionSource`: `all_day: true` emitted on date-only items; `snapshot_hash` stability preserved.
- **Static checks**:
  - `ruff check .`, `ruff format --check .`, `mypy --strict`, `tests/waltz/kernel/test_import_graph.py`, and `pytest -rs`.
