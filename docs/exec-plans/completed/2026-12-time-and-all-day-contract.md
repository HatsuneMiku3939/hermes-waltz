# Unify Time Semantics and All-Day Item Handling

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

Maintain this document in accordance with `.agents/PLANS.md` from the repository root.

## Purpose / Big Picture

Hermes Waltz currently ingests scheduled items from eight Inbox source types (`gmail`, `googlecalendar`, `phone_calendar`, `phone_reminders`, `googletasks`, `linear`, `notion`, and generic custom sources), yet each source encodes schedule dates differently and separate kernel code paths parse timestamps with conflicting rules. Today, only date-only calendar events (`kind == "calendar_event"` with a `YYYY-MM-DD` `start`) appear in Daily Brief `upcoming`, while date-only Apple Reminders, Linear issues, Notion rows, and Google Tasks are dropped from Daily Brief `upcoming`, stale cached fallback entries, and triage reference context. In addition, newly created all-day `phone_reminders` and `phone_calendar` items can be silently dropped by historical absorption after `00:00Z`, all-day calendar cancellations can be missed as prematurely elapsed in `_resolve_vanished_items()`, and Google Tasks returns `YYYY-MM-DDT00:00:00.000Z` for date-only tasks which the kernel misinterprets as a timed UTC midnight deadline.

After this plan is complete, operators and contributors will have one clear time metadata contract across all sources and one pure-Python kernel schedule module (`waltz/kernel/schedule.py`). Every date-only or `all_day` item from any source will appear accurately in Daily Brief `upcoming` (both live and stale fallback) and in triage `reference_context` under the route's configured timezone without starving timed meetings, historical absorption and vanished-item expiry will handle date-only items accurately, and `remind_before` lead-time triggers will stay strictly timed-only without introducing a fake `09:00` anchor or a new route setting. A contributor can verify the behavior end-to-end by running offline unit and integration tests, strict type checks (`mypy --strict`), lint/format checks (`ruff`), and the kernel import-graph guardrail (`tests/waltz/kernel/test_import_graph.py`).

## Progress

- [x] (2026-12-21 06:26Z) M1: Authored `docs/design/008-time-and-all-day-contract.md`, renamed `docs/design/007-built-in-connectors-expansion.md` to `docs/design/007-built-in-connectors.md`, updated `docs/design/README.md`, cross-referenced `008` in `docs/design/007-built-in-connectors.md` and `docs/prd/004-built-in-connectors.md`, and authored this ExecPlan at `docs/exec-plans/active/time-and-all-day-contract.md`.
- [x] (2026-12-21 07:48Z) M2: Implemented `waltz/kernel/schedule.py` and migrated `waltz/kernel/ingestion.py`, `waltz/kernel/briefing.py`, `waltz/kernel/store/inbox.py`, `waltz/kernel/store/schema.py`, `waltz/kernel/wake_stages.py`, `waltz/hermes_adapter/filter_port.py`, and `waltz/hermes_adapter/tool_schemas.py`, with unit and kernel integration tests in `tests/waltz/kernel/test_schedule.py`.
- [x] (2026-12-21 07:56Z) M3: Normalized source metadata in `waltz/sources/googletasks.py`, `waltz/sources/phone.py`, `waltz/sources/googlecalendar.py`, `waltz/sources/linear.py`, and `waltz/sources/notion.py`, added end-to-end source-to-kernel tests in `tests/waltz/sources/test_time_normalization.py`, and archived this ExecPlan to `docs/exec-plans/completed/2026-12-time-and-all-day-contract.md`.

## Surprises & Discoveries

- Observation: Google Tasks API does not store due times; it returns the user's selected calendar date with a literal `T00:00:00.000Z` suffix rather than a localized midnight converted to UTC.
  Evidence: Converting `2026-12-21T00:00:00.000Z` into a UTC-negative route timezone such as `America/Los_Angeles` shifts the date back to `2026-12-20`. Therefore `GoogleTasksSource` must extract the calendar date directly without timezone conversion and emit `all_day: True`, leaving timezone windowing solely to the kernel.

- Observation: `upsert_and_diff_events()` in `waltz/kernel/store/inbox.py` (lines 414-422) calls `parse_utc_timestamp(metadata["timestamp"])`, which in Python 3.11+ parses `YYYY-MM-DD` as `00:00:00+00:00`.
  Evidence: Any newly created all-day `phone_reminders` or `phone_calendar` item on a route seeded after `00:00Z` satisfies `item_ts < effective_seeded_at` and is silently absorbed as `historical_absorbed`. Fixing this requires skipping historical absorption when `all_day is True` and parsing `timestamp` with `parse_aware_utc_iso()`.

- Observation: `_resolve_vanished_items()` in `waltz/kernel/wake_stages.py` (lines 344-352) calls `parse_utc_timestamp(raw_start)` and skips vanished refetch whenever `start_utc <= started_dt`.
  Evidence: For an all-day calendar event (`start: "2026-12-21"`), `start_utc` becomes `2026-12-21T00:00:00Z`, causing mid-day (and UTC-negative previous-evening) cancellations to be silently ignored. All-day events must expire only after `end_utc <= started_dt` in `route_tz`.

- Observation: Sorting all-day items at local `00:00` strictly by timestamp can starve timed meetings under `max_upcoming` caps (`10` in `build_reference_context`, `15` in Daily Brief), and `briefing.py` currently builds `upcoming_seen_keys` before slicing to `[:15]`.
  Evidence: Direct inspection of `waltz/kernel/briefing.py` lines 296, 310-313, 601-604 and `waltz/kernel/store/inbox.py` lines 234, 317-318.

## Decision Log

- Decision: Reject adding a route-level `all_day_reminder_time` setting (`#79`) and keep `remind_before` strictly timed-only (enforced in both `_persist_triage_remind_before()` and `_evaluate_due_reminders()`, and documented in triage prompts).
  Rationale: Anchoring a date-only item to a synthetic `09:00` timestamp makes lead-time rules like `remind_before: ["1h"]` fire at `08:00` with misleading `minutes_until_start: 60` metadata and duplicates Daily Brief plus operator `auto_actions` scheduling `waltz_followup`.
  Date/Author: 2026-12-21 / maintainer decision (recorded on GitHub issue `#79`).

- Decision: Reserve `duration` (ISO-8601 duration string such as `PT30M`) as the fourth time semantic category in the design contract without implementing parsing or UI yet.
  Rationale: Capturing the key name and format now keeps future `start + duration` or estimated-effort task support aligned with the time model without adding unused code (YAGNI).
  Date/Author: 2026-12-20 / maintainer decision.

- Decision: Preserve backward-compatible fields (`timestamp = start` on `PhoneCalendarSource`, `due`/`due_date`/`timestamp` alongside new `due_at` on `PhoneRemindersSource`, and `timestamp` fallback for timed items in `extract_remind_before_target()`) and keep existing `snapshot_hash` inputs unchanged where possible.
  Rationale: Preserving existing metadata keys and hash inputs prevents regressions in downstream custom consumers, tests, and stored SQLite `inbox_events` rows while unifying kernel scheduling.
  Date/Author: 2026-12-21 / maintainer decision.

- Decision: Sort same-day `TimedSchedule` items ahead of same-day `AllDaySchedule` items in `upcoming` lists, and compute `upcoming_seen_keys` in `briefing.py` from the post-slice `[:_DAILY_BRIEF_MAX_UPCOMING]` entries.
  Rationale: Prevents sprint-end bursts of date-only tasks from evicting today's timed meetings out of `reference_context` or Daily Brief, and lets capped non-calendar tasks fall back to `active_inbox_items`.
  Date/Author: 2026-12-21 / maintainer decision after design review.

- Decision: Extract `GoogleTasksSource` due dates directly without applying `route.timezone` inside the adapter, and prefer `due_date` over `due` in `PhoneRemindersSource` when `all_day` is `True`.
  Rationale: Avoids one-day date shifts in UTC-negative zones (Google Tasks) and UTC-positive zones (Apple Reminders carrying both UTC-converted `due` and `due_date`).
  Date/Author: 2026-12-21 / maintainer decision.

## Outcomes & Retrospective

All three milestones (M1 docs PR #178, M2 kernel schedule unification PR #179, and M3 source normalization + end-to-end verification) are complete and verified against offline Python tests, strict mypy, ruff, import-graph guardrails, and desktop checks. Codebase-verified design review before M2 caught two latent production bugs (`upsert_and_diff_events()` historical absorption of date-only items after `00:00Z` and `_resolve_vanished_items()` premature expiry of all-day calendar events) as well as same-day `max_upcoming` starvation. Configurable upcoming caps were split cleanly into follow-up issue #177. This ExecPlan is archived at `docs/exec-plans/completed/2026-12-time-and-all-day-contract.md`.

## Context and Orientation

Hermes Waltz is a standalone plugin for Hermes Agent organized into four layers:

1. `waltz/kernel/` is pure Python and SQLite with zero imports from `hermes_cli`, `gateway`, `fastapi`, or `waltz/sources/`. Key files for this plan are:
   - `waltz/kernel/ingestion.py`: Currently defines `_parse_aware_utc_iso`, `_parse_date_only_iso`, `_resolve_route_timezone`, `_extract_future_event_time`, and `_extract_scheduled_time`.
   - `waltz/kernel/briefing.py`: Builds Daily Brief context. Defines `_extract_brief_upcoming_sort_time`, `_compact_brief_upcoming_item`, `_sanitize_brief_upcoming_entry`, and `_BriefingStageMixin._collect_cached_fallback_upcoming()`.
   - `waltz/kernel/store/schema.py`: Defines `parse_utc_timestamp` and `_parse_aware_utc_timestamp`.
   - `waltz/kernel/store/inbox.py`: SQLite inbox store. Defines `_compact_reference_item`, `build_reference_context`, and `upsert_and_diff_events` (including the `historical_absorbed` guard at lines 414-422).
   - `waltz/kernel/wake_stages.py`: Runs wake pipeline stages, including `_resolve_vanished_items` (window expiry at lines 344-352), `_evaluate_due_reminders` (`remind_before` evaluation), `_persist_triage_remind_before`, and calling `self._store.build_reference_context(...)` during triage.
   - `waltz/kernel/engine.py`: Re-exports `_extract_future_event_time` from `ingestion.py` for existing callers and tests (no direct changes needed in `engine.py`).
   - `tests/waltz/kernel/test_import_graph.py`: Verifies `test_waltz_runtime_import_graph_is_acyclic`, while `.github/workflows/ci.yml` runs the inline AST check enforcing zero `hermes_cli`/`gateway` imports in `waltz/kernel/`.
2. `waltz/hermes_adapter/` binds the kernel to Hermes. `filter_port.py` and `tool_schemas.py` define the triage prompt and schema descriptions for `remind_before`, and `tools.py` registers `waltz_followup` for operator follow-up timers.
3. `waltz/sources/` holds read-only Inbox source adapters:
   - `waltz/sources/googlecalendar.py` (`GoogleCalendarSource`): Emits `start` and `end` (ISO datetime or `YYYY-MM-DD`).
   - `waltz/sources/phone.py` (`PhoneRemindersSource`, `PhoneCalendarSource`): `PhoneRemindersSource` currently emits `due`, `due_date`, `all_day`, and `timestamp` without `due_at`. `PhoneCalendarSource` emits `start`, `end`, and `timestamp = start` without `all_day`.
   - `waltz/sources/googletasks.py` (`GoogleTasksSource`): Emits `due_at = due` (raw Google Tasks `YYYY-MM-DDT00:00:00.000Z`) and `timestamp = updated`.
   - `waltz/sources/linear.py` (`LinearSource`): Emits `due_at = due_date` (`YYYY-MM-DD`) and `timestamp = updated_at`.
   - `waltz/sources/notion.py` (`NotionSource`): Emits `due_at` (`YYYY-MM-DD` or ISO datetime) and `timestamp = last_edited_time`.
   - `waltz/sources/gmail.py` and `waltz/sources/item_mapping.py`: Already conform to the contract and need no schema changes.

Key terms used in this plan:

- `TimedSchedule`: A scheduled item with a concrete timezone-aware UTC instant (`at_utc`) and optional UTC end (`end_utc`).
- `AllDaySchedule`: A date-only scheduled item with an inclusive `start_date` and exclusive `end_date` (single-day items use `end_date = start_date + 1 day`), interpreted in `route.timezone`.
- `remind_before`: Per-item list of lead-time offsets in minutes (for example `["1h", "30m"]`) persisted on `inbox_events.remind_before_json` by triage so `wake_stages.py` can wake the route before a timed event or deadline.
- `reference_context`: Read-only cross-source summary returned by `WaltzStore.build_reference_context()` and supplied to triage and Daily Brief stale fallback.
- `snapshot_hash`: Deterministic hash computed by `compute_snapshot_hash(stable_fields)` in `waltz/kernel/models.py`. Keeping hash input shapes stable prevents existing stored items from triggering spurious `changed` wakes on upgrade.

## Plan of Work

Work proceeds in three milestones. Each milestone maps to one reviewable PR merged to `master` before starting the next.

### Milestone 1: Design Documentation and Execution Plan

Author `docs/design/008-time-and-all-day-contract.md` specifying the four-category time model (`timestamp`, `start`/`end`, `due_at`, reserved `duration`), value formats, `all_day` rules, per-source normalization, `waltz/kernel/schedule.py` interfaces, consumer policies, and the `#79` decision record. Rename `docs/design/007-built-in-connectors-expansion.md` to `docs/design/007-built-in-connectors.md` so future built-in connectors can extend `007` directly, update `docs/design/README.md`, cross-reference Design 008 in `docs/design/007-built-in-connectors.md` and `docs/prd/004-built-in-connectors.md`, and author this ExecPlan at `docs/exec-plans/active/time-and-all-day-contract.md`. No runtime code changes in M1.

### Milestone 2: Unified Kernel Schedule Module and Consumer Integration

Create `waltz/kernel/schedule.py` using only Python standard library modules (`collections.abc`, `dataclasses`, `datetime`, `typing`, `zoneinfo`) with strict type annotations (`mypy --strict`). Define `TimedSchedule`, `AllDaySchedule`, `ItemSchedule`, `parse_aware_utc_iso`, `parse_date_only_iso`, `parse_all_day_date`, `resolve_route_timezone`, `extract_item_schedule`, `resolve_upcoming_sort_time`, and `extract_remind_before_target`.

In `parse_all_day_date(value)`:
Accept a strict `YYYY-MM-DD` string via `parse_date_only_iso(value)`. Otherwise validate the full stripped string via `datetime.fromisoformat(text).date()` (rejecting trailing garbage, empty strings, and non-string inputs).

In `extract_item_schedule(metadata)`:
Find the first non-empty string across `("start", "due_at")` without filtering on `item.kind`, so an empty `start: ""` falls through to `due_at`. When `metadata.get("all_day") is True`, parse `start_date = parse_all_day_date(raw_primary)` (returning `None` if invalid/empty); if the primary key was `"start"`, also check `end_date = parse_all_day_date(metadata.get("end"))` and use it if `end_date > start_date`, otherwise `start_date + timedelta(days=1)`, returning `AllDaySchedule`. When `all_day` is not `True`, try `parse_aware_utc_iso(raw_primary)` (plus optional `end_utc = parse_aware_utc_iso(metadata.get("end"))` when primary key was `"start"`) to return `TimedSchedule`, else try `parse_date_only_iso(raw_primary)` (with exclusive `end_date` from `end` when primary key was `"start"` and `> start_date`, else `start_date + timedelta(days=1)`) to return `AllDaySchedule`.

In `resolve_upcoming_sort_time(schedule, *, route_tz, now_utc, window_start, window_end)`:
For `TimedSchedule`, return `schedule.at_utc` when `window_start <= schedule.at_utc <= window_end`, else `None`. For `AllDaySchedule`, compute `start_utc = datetime(schedule.start_date.year, schedule.start_date.month, schedule.start_date.day, tzinfo=route_tz).astimezone(UTC)` and `end_utc = datetime(schedule.end_date.year, schedule.end_date.month, schedule.end_date.day, tzinfo=route_tz).astimezone(UTC)`, returning `start_utc` when `start_utc <= window_end and end_utc > now_utc`, else `None`.

In `extract_remind_before_target(metadata)`:
Return `None` immediately when `metadata.get("all_day") is True`. Otherwise call `extract_item_schedule(metadata)`; return `schedule.at_utc` for `TimedSchedule`, and return `None` for `AllDaySchedule` so date-only items never fall through to `timestamp`. Only when `extract_item_schedule(metadata)` returns `None`, fall back to `parse_aware_utc_iso(metadata.get("timestamp"))` for backward compatibility.

Update kernel and adapter consumers:
In `waltz/kernel/ingestion.py`, delete the now-unused local helpers (`_parse_aware_utc_iso`, `_parse_date_only_iso`, `_resolve_route_timezone`, `_extract_scheduled_time`) and keep `_extract_future_event_time(item)` delegating to `extract_remind_before_target(item.metadata)` so `engine.py` and existing tests keep working untouched.
In `waltz/kernel/store/schema.py`, remove unused `_parse_aware_utc_timestamp`.
In `waltz/kernel/briefing.py`, replace `_extract_brief_upcoming_sort_time()` with `extract_item_schedule()` + `resolve_upcoming_sort_time()`, update `_collect_cached_fallback_upcoming()` to accept `route_timezone` and `route_tz`, pass `route_timezone=route_timezone` to `self._store.build_reference_context(...)`, and evaluate cached entries via `schedule.py`. Emit `"all_day": True` in `_compact_brief_upcoming_item()` whenever `isinstance(schedule, AllDaySchedule)` and preserve `raw.get("all_day") is True` in `_sanitize_brief_upcoming_entry()`. Sort upcoming candidates by `(sort_dt.astimezone(route_tz).date(), 1 if isinstance(schedule, AllDaySchedule) else 0, sort_dt, source, item_id)` and compute `upcoming_seen_keys` from the post-slice `[:_DAILY_BRIEF_MAX_UPCOMING]` entries so capped non-calendar all-day items fall back to `active_inbox_items`.
In `waltz/kernel/store/inbox.py`, add optional `route_timezone: str | None = None` to `build_reference_context()`, evaluate upcoming items with `extract_item_schedule()` + `resolve_upcoming_sort_time()`, sort with the same-day timed-before-all-day key, and include `end`, `location` (capped at 120 chars), and derived `"all_day": True` in `_compact_reference_item()`. In `upsert_and_diff_events()`, skip historical absorption when `item.metadata.get("all_day") is True` and parse `metadata["timestamp"]` with `parse_aware_utc_iso()` instead of `parse_utc_timestamp()`.
In `waltz/kernel/wake_stages.py`, pass `route_timezone=route.timezone` when calling `self._store.build_reference_context(...)`, pass `route.timezone` into `_resolve_vanished_items()` so `AllDaySchedule` items expire only when `end_utc <= started_dt` in `route_tz`, use `extract_remind_before_target(item.metadata)` in `_evaluate_due_reminders()`, and guard `_persist_triage_remind_before()` so `remind_before` offsets are persisted and traced only when `extract_remind_before_target(matched.metadata) is not None`.
In `waltz/hermes_adapter/filter_port.py` and `waltz/hermes_adapter/tool_schemas.py`, add a brief note stating `remind_before` applies only to timed timestamps (not date-only / `all_day` items).

Add dedicated unit tests in `tests/waltz/kernel/test_schedule.py` and extend kernel tests for Daily Brief live/stale fallback, same-day timed-before-all-day sorting, `build_reference_context()`, `upsert_and_diff_events()` historical absorption, `_resolve_vanished_items()`, and `_persist_triage_remind_before()` / `_evaluate_due_reminders()`.

### Milestone 3: Source Normalization and End-to-End Verification

Normalize metadata across the source adapters (reusing `parse_date_only_iso` and `parse_all_day_date` from `waltz.kernel.schedule`) while preserving `snapshot_hash` stability and backward-compatible keys:
In `waltz/sources/googletasks.py`, normalize non-empty `due` via `parse_all_day_date(due)` to `YYYY-MM-DD` without converting timezones, emit `metadata["due_at"] = normalized_date`, and set `metadata["all_day"] = True` when present. Keep `stable_fields["due"]` based on the raw `due` string so existing stored Google Tasks do not re-trigger `changed` on upgrade.
In `waltz/sources/phone.py`, update `PhoneRemindersSource` to emit `metadata["due_at"] = (due_date or due) if all_day else (due or due_date)` alongside existing `due`, `due_date`, `timestamp`, and `all_day`, keeping existing `snapshot_hash` inputs unchanged. Update `PhoneCalendarSource` to detect `all_day` from `bool(raw.get("all_day"))` or `parse_date_only_iso(start) is not None`, emit `metadata["all_day"] = True` when all-day, and keep `timestamp = start` and existing `snapshot_hash` inputs unchanged.
In `waltz/sources/googlecalendar.py`, emit `metadata["all_day"] = True` when `parse_date_only_iso(start) is not None`, keeping `stable_fields` unchanged.
In `waltz/sources/linear.py` and `waltz/sources/notion.py`, emit `metadata["all_day"] = True` when `parse_date_only_iso(due_at) is not None`, keeping `stable_fields` unchanged.

Add or update unit tests in `tests/waltz/sources/test_googletasks.py` (updating the existing `due_at` expectation), `tests/waltz/sources/test_phone.py`, `tests/waltz/sources/test_googlecalendar.py`, `tests/waltz/sources/test_linear.py`, and `tests/waltz/sources/test_notion.py`, plus end-to-end kernel tests demonstrating that date-only items from `PhoneRemindersSource`, `GoogleTasksSource`, `LinearSource`, and `NotionSource` appear in Daily Brief `upcoming` and triage `reference_context` under `route.timezone` while being skipped by `remind_before`. Move this ExecPlan to `docs/exec-plans/completed/2026-12-time-and-all-day-contract.md` once M3 is verified.

## Concrete Steps

All commands run from the repository root (or the dedicated git worktree for each milestone PR). In a fresh worktree without `.venv`, bootstrap Python 3.12 with dev dependencies first:

    uv venv --python 3.12 .venv
    uv pip install --python .venv/bin/python --group dev

For M1 (documentation verification):

    git status -sb
    git diff --stat

For M2 and M3 (full lint, format, strict typing, import-graph guardrail, and test suite):

    PATH="$PWD/.venv/bin:$PATH" make check PYTHON="$PWD/.venv/bin/python" RUFF="$PWD/.venv/bin/ruff" MYPY="$PWD/.venv/bin/mypy"
    .venv/bin/python -m pytest -rs

Expected outcome: `ruff check`, `ruff format --check`, and `mypy` pass with zero errors, and `pytest -rs` reports all tests passing (including `tests/waltz/kernel/test_import_graph.py`) with no unexpected skips.

## Validation and Acceptance

- **M1**: `docs/design/008-time-and-all-day-contract.md`, `docs/design/007-built-in-connectors.md`, `docs/design/README.md`, `docs/prd/004-built-in-connectors.md`, and `docs/exec-plans/active/time-and-all-day-contract.md` exist with valid relative links and zero references to `007-built-in-connectors-expansion.md` outside historical `docs/exec-plans/completed/`.
- **M2**: Running `.venv/bin/python -m pytest -rs tests/waltz/kernel/` passes, including new tests in `tests/waltz/kernel/test_schedule.py` that fail before M2 and pass after:
  - A date-only `reminder` (`due_at: "2026-12-21"`, `all_day: True`) and a custom date-only item without `all_day` both appear in Daily Brief `upcoming` (live and `_collect_cached_fallback_upcoming()` stale fallback) and in `build_reference_context(..., route_timezone="Asia/Tokyo")["upcoming_items"]` with `all_day: True`.
  - When 15+ date-only tasks and 2 timed meetings share today's local date, the timed meetings sort ahead of the all-day tasks and are not evicted; evicted non-calendar tasks appear in `active_inbox_items`.
  - A newly created all-day reminder on a route seeded after `00:00Z` is not absorbed as `historical_absorbed`.
  - Deleting today's all-day calendar event mid-day (or tomorrow's in `America/Los_Angeles` after `16:00 PST`) triggers vanished refetch instead of being skipped as elapsed.
  - `_persist_triage_remind_before()` drops `remind_before` on all-day items and `_evaluate_due_reminders()` never triggers them, while timed items still persist and fire.
  - `tests/waltz/kernel/test_import_graph.py` passes with zero circular imports.
- **M3**: Running `.venv/bin/python -m pytest -rs` passes with zero regressions, and new tests prove:
  - `GoogleTasksSource` normalizes `2026-12-21T00:00:00.000Z` to `due_at: "2026-12-21"` and `all_day: True`, and remains `2026-12-21` when evaluated under `America/Los_Angeles`.
  - `PhoneRemindersSource` prefers `due_date` over `due` when `all_day=True`, preserves `due`/`due_date`/`timestamp`, and surfaces in Daily Brief `upcoming` and triage `reference_context`.
  - Existing `snapshot_hash` values for unchanged Google Tasks, Phone Reminders, Phone Calendar, Google Calendar, Linear, and Notion payloads remain identical before and after M3.

## Idempotence and Recovery

All changes are additive and backward-compatible with existing SQLite `waltz.db` files. No database migrations are required, and keeping `snapshot_hash` inputs stable avoids spurious wake bursts after deployment. Any milestone PR can be reverted cleanly with `git revert` without data loss.

## Artifacts and Notes

Reference documents and related issue:
- `docs/design/008-time-and-all-day-contract.md`
- `docs/design/007-built-in-connectors.md`
- `docs/prd/004-built-in-connectors.md`
- GitHub Issue `#79`

## Interfaces and Dependencies

In `waltz/kernel/schedule.py` (pure Python stdlib only: `collections.abc`, `dataclasses`, `datetime`, `typing`, `zoneinfo`):

    @dataclass(frozen=True)
    class TimedSchedule:
        at_utc: datetime
        end_utc: datetime | None = None

    @dataclass(frozen=True)
    class AllDaySchedule:
        start_date: date
        end_date: date

    ItemSchedule = TimedSchedule | AllDaySchedule

    def parse_aware_utc_iso(value: Any) -> datetime | None: ...
    def parse_date_only_iso(value: Any) -> date | None: ...
    def parse_all_day_date(value: Any) -> date | None: ...
    def resolve_route_timezone(timezone_name: str | None) -> ZoneInfo | timezone: ...
    def extract_item_schedule(metadata: Mapping[str, Any] | None) -> ItemSchedule | None: ...
    def resolve_upcoming_sort_time(
        schedule: ItemSchedule,
        *,
        route_tz: ZoneInfo | timezone,
        now_utc: datetime,
        window_start: datetime,
        window_end: datetime,
    ) -> datetime | None: ...
    def extract_remind_before_target(metadata: Mapping[str, Any] | None) -> datetime | None: ...

In `waltz/kernel/store/inbox.py`:

    def build_reference_context(
        self,
        route_id: str,
        *,
        changed_items: list[InboxItem],
        now_utc: datetime,
        lookahead_hours: int = 12,
        max_upcoming: int = 10,
        max_related: int = 5,
        max_timers: int = 5,
        sources: set[str] | None = None,
        route_timezone: str | None = None,
    ) -> dict[str, Any]: ...

---

*Revision note (2026-12-21)*: Incorporated codebase-verified review findings into M2/M3: added `upsert_and_diff_events()` historical absorption guard and `_resolve_vanished_items()` all-day expiry fix; fixed symbol names (`waltz_followup`, `_collect_cached_fallback_upcoming`, `tests/waltz/kernel/test_import_graph.py`); added derived `all_day: True` compaction, `parse_all_day_date()` validation, `PhoneRemindersSource` `due_date` precedence when `all_day=True`, `_persist_triage_remind_before()` + triage prompt timed-only guard, same-day timed-before-all-day `max_upcoming` ordering, dead private helper removal, and `007`/`prd/004` cross-references.
