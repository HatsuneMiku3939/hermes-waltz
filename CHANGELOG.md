# Changelog

All notable changes to **Hermes Waltz** are documented in this file.

## [0.19.1] — 2027-01-02

### Fixed
- **Why Timeline Consecutive `unchanged` Collapse & Click Affordance (`#239`):** Collapsed consecutive identical `ingest(status="unchanged")` events in `waltz/kernel/explain.py` into a single summary entry (`collapsed: true`, `count`, `first_run_id`/`last_run_id`, `first_timestamp`/`last_timestamp`; opt-out via `collapse_unchanged=False`), reducing chat context bloat and long scroll on long-lived tracked items. Added explicit `Why ▸` / `Why ▾` click affordances on fetched items in `RunInspectorPanel`, compact `unchanged × N polls` range rendering in `ItemExplainDrawer`, and bounded `max-height: 420px` scrolling on `.hw-explain-timeline`.

## [0.19.0] — 2027-01-02

### Added
- **Zero-LLM Deterministic Health Check (`waltz_health`) (`#234`):** Added pure kernel route health diagnostics (`waltz/kernel/health.py`) covering 6 concrete failure invariants (`SCHEDULER_STALLED`, `WORKSPACE_DIR_MISSING`, `DELIVERY_UNREACHABLE`, `OUTBOX_BACKLOG`, `TRIAGE_ERROR_LOOP`, and `SOURCE_CONSECUTIVE_ERRORS`) with zero LLM or external calls. Exposed full checks via the read-only `waltz_health` chat tool and `GET /routes/{route_id}/health`, embedded compact `health` summaries in `waltz_status` and `GET /overview`, added a clickable Webapp route header health pill and diagnostics drawer, and enabled pointer-only one-shot transition alerting (`last_health_alert_fingerprint`) with `quiet_hours` deferral and bounded delivery-failure escalation.
- **Item-Level "Why" Replay (`waltz_explain_item`) (`#235`):** Added read-only chronological item replay (`waltz/kernel/explain.py`) combining stored `inbox_events`, `runs`, `outbox` (`outbox_id`, legacy `digest_hash`, and `outbox_retry`), and linked `timers` with `<untrusted_external_excerpt>` wrapping and zero DB mutations. Enriched `runs.trace_json` with additive `matched_triage_rules`, priority-ordered `MAX_TRACE_ITEMS`, and optional `item_status` (`vanished`/`deleted`). Exposed via `waltz_explain_item`, query-parameter Dashboard endpoint `GET /routes/{route_id}/items/explain?source=...&item_id=...`, and clickable item replay (`ItemExplainDrawer`) in the Webapp Run Trace Inspector.
- **UI-Only Route Configuration Export & Import (`#236`):** Added versioned JSON (`schema_version: 1`, `512 KiB` body cap) route backup and restore (`waltz/sources/validation/backup.py`) exclusively via the Webapp UI (`Export JSON` / `Import JSON`, `RouteBackupModal`) and Dashboard API (`/export`, `/import/preview`, `/import`) with zero chat tool surface. Enforces strict 15-key `default_route_settings()` allowlists, `apply_route_update()` and read-only `tool_policy` validation parity, pre-apply structured diff previews, and environment-mismatch protection (`workspace_dir` preserved by default with opt-in override; pinned `connector_alias` preserved per Design 007) while leaving `session_key` and all runtime tables intact.

### Changed
- **Documentation, Operator Skill, AC Map & Showcase (`#231`, `#233`, `#237`):** Updated `README.md` (11 registered tools, animated Discord demo GIF, and new UI diagnostics/backup highlights), `skills/hermes-waltz/SKILL.md`, `docs/testing/acceptance-criteria.md`, PRDs (`002`, `003`), and technical designs (`011` Section 7, `012`, `013`).
- **Kernel Import-Graph Guardrail & CI Maintenance (`#229`, `#234`):** Hardened `tests/waltz/kernel/test_import_graph.py` to enforce all four forbidden import prefixes (`waltz.sources`, `waltz.hermes_adapter`, `hermes_cli`, `gateway`) across `waltz/kernel/**/*.py`, and upgraded GitHub Actions workflows to Node 24-native major versions.

## [0.18.0] — 2027-01-02

### Added
- **Configurable Triage Context Detail Presets (`#227`, closes `#197`):** Added a 3-tier `triage_context_detail` route setting (`low`, `medium` [default], `high`) and `default_triage_context_detail` manifest default, exposed via `waltz_configure`, `waltz_preview_triage`, Dashboard API, and the Desktop/Webapp UI (`ScheduleDeliverySection`). Presets scale snippet length (`200` / `400` / `800` chars across all built-in and generic Inbox sources, Daily Brief, and Stage 4 payloads), `<reference_context>` budget and counts (`1500` / `3000` / `6000` chars), and pre-authorized auto-action summaries together, with live in-memory source adapter rebuilds on preset changes and no `snapshot_hash` churn.

### Changed
- **Profile-Scoped Memory Limits & Light Triage `max_tokens` Scaling (`#227`):** Updated `load_hermes_memory_context()` to read the active profile's `memory.user_profile_enabled`, `memory.user_char_limit`, `memory.memory_enabled`, and `memory.memory_char_limit` via the public `hermes_cli.config.load_config_readonly()` API (with standalone YAML fallback and redacted error logging). Scaled Light-mode triage `max_tokens` proportionally to changed item count (`1024`–`2048`) to prevent truncated JSON decisions on multi-item batches or non-ASCII summaries.
- **Hosted Connector Backend & Desktop UI Cleanup (`#225`, `#226`):** Consolidated hosted connector alias merging and registry option extraction, decomposed Desktop route settings validation with a shared `HostedConnectorFooter` component, and added a Python-side cross-layer parity guardrail for hosted connector lists.

### Fixed
- **Priority-Packed `<reference_context>` JSON Integrity (`#227`):** Replaced raw tail string-slicing of `<reference_context>` with priority item-level packing (`upcoming_items` -> `related_items` -> `pending_timers`) measured against tag-escaped JSON length, plus participant length capping and oversized-item fallback so the block is always valid JSON or empty.
- **Per-Source Snippet Cap & Bind Validation Hardening (`#227`):** Rejected per-source `source_configs.<source>.max_snippet_length` overrides, ensured route presets always take precedence in `SourceRegistry.build()`, and validated explicit `triage_context_detail` arguments in `handle_bind()`.

## [0.17.0] — 2026-12-31

### Added
- **First-Class `connector_alias` Across All Built-In Hosted Connectors (`#220`–`#223`):** Promoted `connector_alias` to a top-level option across all five built-in hosted connectors (`gmail`, `googlecalendar`, `googletasks`, `linear`, and `notion`) via `waltz_bind`, `waltz_configure`, and dedicated Desktop/Webapp UI fields (rendered read-only once pinned to a route). Waltz trims and persists `connector_alias` across restarts and partial rebinds, forwards it on list polls, `LinearSource` `GET_CURRENT_USER` lookups, and single-item refetches without leaking list-only `extra_params`, and blocks changing or clearing a pinned alias on the same route. Routes previously configured with `extra_params.connector_alias` migrate cleanly on validation, restore, and Webapp saves.

### Fixed
- **Google Connector Alias Preservation (`#219`, thanks `@RolandRMG`):** Preserved explicit Google connector aliases across route restores, partial rebinds, and vanished-item refetches, trimmed surrounding whitespace, and rejected invalid or duplicate account-bound specs before seeding.
- **Security Hardening (`#218`):** Resolved CodeQL ReDoS and GitHub Actions workflow permission alerts.

## [0.16.0] — 2026-12-30

### Added
- **Built-In Connectors (`googletasks`, `linear`, `notion`) (`#165`–`#168`):** Added read-only built-in sources for Google Tasks, Linear, and Notion, expanded `READONLY_CONNECTOR_ALLOWLIST` to 11 tools, and exposed per-source configuration panels and validators in the Dashboard API and Webapp UI.
- **Read-Only Plain MCP & Plugin Tool Polling (`#75`, `#119`–`#123`):** Added `McpToolPort` (`ctx.call_mcp`), `PluginToolPort` (`ctx.dispatch_tool`), verb and core-tool policy guards (`waltz/sources/tool_policy.py`), and `custom_sources` support for `mcp` and `plugin` source types. Migrated built-in phone sources (`phone_reminders`, `phone_calendar`, `#74`) onto `PluginToolPort`.
- **Triage Sandbox (`waltz_list_inbox`, `waltz_preview_triage`) (`#198`–`#200`, `#216`):** Added two read-only, zero-LLM tools to search stored `inbox_events` / recent runs and preview per-item triage context, matched rules, wake payloads, and unsaved `draft_settings` diffs without mutating SQLite or waking channels, along with operator skill workflows and showcase examples.
- **Multi-Profile Isolation (`#101`–`#110`):** Added context-local `bind_profile_scope`, canonical storage ownership verification under `<owner_home>/plugin-data`, allowlisted subprocess env with `-p <profile>` pinning, and profile-scoped Dashboard API resolution for multiplexed Hermes Gateways.
- **Unreachable Channel Warnings & Lossless Route Re-Binding (`#99`, `#145`–`#147`):** Added per-route delivery health tracking (`delivery_health`), unreachable-channel warning banners in the Webapp UI, lossless `waltz_bind(must_exist=true)` re-binding that preserves settings, rules, baseline, and timers, and fail-closed `ctx.in_delegated_child()` guards.
- **Unified Time/All-Day & Item Lifecycle Contracts (`#178`–`#182`, `#184`):** Standardized timed vs. date-only/`all_day` handling across ingestion, triage, `remind_before`, and daily briefs, and added unified item lifecycle normalization (`lifecycle_map`) to filter completed and archived items consistently.
- **Follow-Up Item Snapshots & Hermes Pause (ESTOP) Support (`#124`, `#194`):** Added optional `source` + `item_id` metadata snapshots with `changed_since_scheduled` hints on `waltz_followup` timers, and made background scheduler ticks honor Hermes gateway pause/ESTOP state.
- **Fake-LLM E2E Suite & CI Compatibility Gate (`#183`, `#186`–`#189`, `#193`):** Standardized `compat/` on deterministic Fake-LLM E2E scenarios and enabled the `compat-e2e` CI matrix (`v1.0.8`, `v1.1.0`).
- **Security Model, Showcase Site & Release Process (`#90`, `#192`, `#195`, `#203`):** Added `docs/design/006-security-model.md`, the GitHub Pages static showcase (`site/`), refreshed `README.md` and `DEVELOPMENT.md`, and added `docs/runbooks/release.md` and `.agents/skills/release/SKILL.md`.

### Changed
- **Modularized Kernel, Adapter, Sources & Desktop UI (`#126`–`#133`, `#148`–`#154`, `#164`, `#170`–`#176`, `#204`–`#215`):** Split monolithic modules into focused domain packages, decomposed `WaltzKernel` mixins into explicit collaborators (`OutboxDeliverer` and stage functions), modularized `desktop/src/` with a zero-build bundler, drift check, and Node tests, and enforced `mypy --strict` in CI (`#135`–`#138`).
- **Public Hermes API Adoption (`#139`, `#140`, `#142`):** Migrated session lookup to `gateway.session_context.get_session_env` and DB path resolution to `plugins.plugin_storage.plugin_data_dir`.
- **Removed Legacy Weather Source (`#114`):** Retired the unused weather source adapter.

### Fixed
- **Security Hard Controls (`#201`):** Enforced CLI-safe validation on `workspace_dir` (rejecting leading `-`, newlines, and ASCII control characters) and injected `WALTZ_FULL_TRIAGE_ACTIVE=1` into `full` triage subprocesses so `waltz_configure` and `waltz_bind` fail closed with `FULL_TRIAGE_FORBIDDEN`.
- **Error Diagnostics, Performance Bounds & Tool Count Docs (`#117`, `#202`, `#207`):** Preserved trailing error details on `full` triage subprocess failures, bounded `reference_context` and `waltz_preview_triage` work, and aligned documentation tool counts to 9 tools.

## [0.15.0] — 2026-12-17

### Added
- **First-Class Vanished-Item Detection & Bounded Batch Refetch (PR `#86`, PR `#87`):** Added additive `in_latest_poll` tracking on `inbox_events`, `RefetchResult` and `max_refetch_per_poll` cap constants (`default 10`, range `1`–`50`) in `waltz/kernel/models.py`, generalized vanished-item detection in `WaltzKernel`, and bounded `refetch_items()` hooks on `GoogleCalendarSource` (`connectors__googlecalendar__EVENTS_GET`, `track_vanished` default `true`) and `GmailSource` (`connectors__gmail__FETCH_MESSAGE_BY_MESSAGE_ID` with `format="metadata"`, `track_vanished` default `false`). Confirmed `404`/`410`/`NOT_FOUND` responses emit `status: "deleted"`, while burst overflows (`len(vanished) > max_refetch_per_poll`) and transient `429`/`5xx` failures fall back once to `status: "vanished"` without API storms or re-triage loops.
- **Webapp Settings UI Controls & Operator Documentation:** Added `track_vanished` checkboxes and `max_refetch_per_poll` (`1`–`50`) numeric inputs to the `googlecalendar` and `gmail` configuration cards in `desktop/plugin.js` (keeping Custom Connectors excluded), added Dashboard API round-trip/validation tests, and documented vanished-item refetch behavior and defaults in `skills/hermes-waltz/SKILL.md`.

## [0.14.0] — 2026-12-17

### Added
- **Two-Step Wake Delivery & `waltz_get_wake_payload` Tool (PR `#83`, PR `#84`):** Added `WaltzStore.get_outbox_by_id()`, `WaltzKernel.render_outbox_payload()`, and the read-only, idempotent `waltz_get_wake_payload(outbox_id, route_id?)` tool with fail-closed `bound_session_key()` ownership verification (inherited automatically by `delegate_task` children) and dynamic re-synthesis against the current `RouteConfig.settings`.

### Changed
- **Compact Two-Line Wake Pointer Trigger:** Replaced inline multi-kilobyte `ctx.inject_message` wake payloads with a two-line `[hermes-waltz]` pointer trigger referencing `outbox_id` and instructing `delegate_task` -> `waltz_get_wake_payload(outbox_id=...)` (with direct-call fallback), keeping Webapp and mobile chat transcripts clean while isolating multi-step Auto-Actions in subagents. Updated `skills/hermes-waltz/SKILL.md`, `plugin.yaml` (`provides_tools`), and release metadata.

## [0.13.1] — 2026-12-17

### Fixed
- **Ephemeral Full Triage Session Cleanup:** Extract the `session_id: <id>` line printed to `stderr` by `hermes chat --oneshot -Q` in `HermesTriageFilter._triage_full()` and run best-effort `hermes sessions delete --yes <session_id>` in a `finally:` block (across success, error, and timeout paths) so ephemeral Full Triage runs do not clutter mobile/REST session lists while preserving Hermes one-shot runtime optimizations.

## [0.13.0] — 2026-12-16

### Added
- **Multi-Route Parallel Execution Isolation (`#67`):** Execute due wakes across multiple routes concurrently via a bounded `ThreadPoolExecutor` (`max_concurrent_routes` in `plugin.yaml`, default `4`, clamped `1..16`, inline when single-route) with per-route exception isolation and preserved per-route single-flight locking, preventing a slow Full Triage run (default `300s`, configurable up to `1800s`) from blocking sibling routes.
- **SQLite History Retention / Pruning & 24h/7d Summary Statistics (`#68`):** Added `WaltzStore.prune_history()` (`retention_days` in `plugin.yaml`, default `30`, `0` disables) with hourly throttled pruning of aged `runs`, `triage_results`, and terminal (`sent`/`expired`) `outbox` rows while strictly preserving active state, plus `WaltzStore.route_summary_stats()` (`24h`/`7d` rollups) exposed in `route_status()`, `/overview`, and a compact stats strip in `desktop/plugin.js`.
- **Triage Provider & Model Dropdowns (`#66`):** Replaced free-text Triage Provider / Model inputs in `desktop/plugin.js` with native `.hw-select` dropdowns populated dynamically from Gateway JSON-RPC `model.options` (with `Default` and saved-value fallback options).

## [0.12.0] — 2026-12-16

### Added
- **Auto-Actions Triage Awareness & `selected_item_ids` Scoping (`#57`):** Pass compact, bounded, source-scoped summaries of enabled `auto_actions` into Light/Full triage context so matching items are not silently skipped, and scope `_synthesize_payload()` `changed_events:` and Auto-Actions source filtering to `triage_decision.selected_item_ids` (with safe fallback when empty/unmatched and identical scoping across Durable Outbox retries). *Limitations:* Auto-Actions remain wake-coupled (`daily_brief` excluded; no separate Action-only Wake).
- **Per-Route Triage Model & Provider Overrides (`#59`):** Added optional `triage_model` and `triage_provider` route settings across `models.py`, strict validation (rejecting control characters and leading `-` flags), `waltz_configure`, Dashboard API, `desktop/plugin.js` Triage UI, and `trace["triage"]`, forwarding overrides to both Light (`ctx.llm.complete_structured`) and Full (`hermes chat --oneshot -Q --model/--provider`) triage.

### Fixed
- **Full Triage & Auto-Actions Permission & Safety Alignment (`#58`):** Reconciled the stale `"in read-only mode"` `triage_mode="full"` schema description in `plugin.py` with `filter_port.py`, hardened `_FULL_TRIAGE_PREAMBLE` (no `--yolo`, explicit prohibition of `waltz_configure` / rule mutation during Full Triage, idempotent housekeeping and prompt `waltz_record_triage` guidance), escaped `</reference_context>` alongside `</untrusted_external_excerpt>`, and aligned `SKILL.md`, PRD `003`, and architecture docs.

## [0.11.0] — 2026-12-16

### Added
- **Ingestion Completeness & Per-Source State (`#48`):** Added bounded `nextPageToken`/`next_page_token` pagination (`max_pages=5`, `max_total_items=50`) with duplicate-token guards and `last_poll_truncated` tracking in `GmailSource` and `GoogleCalendarSource`, vanished future `calendar_event` detection without `showDeleted=True`, and per-`(route_id, source)` SQLite `source_state` health/seed tracking exposed in `route_status()`. *Limitations:* responses exceeding the pagination cap are truncated (`last_poll_truncated=True`), and vanished-event detection is skipped when a poll errors or is truncated and applies only to future `calendar_event` items within `lookahead_hours`.
- **Source-Agnostic Cross-Source Context Enrichment (`#49`):** Populated normalized `thread_id`, `participants`, `organizer`, and bounded `attendees` (up to 15) metadata without altering `stable_fields` or `snapshot_hash`; added optional `thread_field`, `participants_field`, and `due_field` mappings to `GenericConnectorSource` and custom source validation; and added zero-API-call SQLite `build_reference_context()` to inject bounded, tag-escaped `<reference_context>` into post-Quiet-Gate Light/Full triage. *Limitations:* correlation relies on locally persisted SQLite items and configured metadata fields, and `<reference_context>` is capped at 2,000 characters and omitted when `changed_items` is empty.
- **Dedicated Daily Brief Context (`#50`):** Added `_build_daily_brief_context()` and unified brief-mode handling across `daily_brief` and `force_brief=True` to include upcoming events (48h window, including `YYYY-MM-DD` all-day events and excluding `removed`/`cancelled`), active inbox items (up to 15), pending follow-up timers, coverage notes, and per-source health (`not_polled`, degraded/error, stale fallback) as bounded JSON inside `<untrusted_external_excerpt>` markers, persisted in Durable Outbox payloads while keeping `auto_actions` excluded. *Limitations:* cached SQLite fallback is used only for failed/degraded sources (marked stale) rather than issuing extra external calls, and `auto_actions` remain excluded on `daily_brief`.

## [0.10.0] — 2026-12-16

### Added
- **Durable SQLite Outbox & Delivery Recovery (`#40`):** Persist `pending` outbox entries with structured wake inputs before calling `deliver()`, retry failed deliveries independently of source polling with bounded exponential backoff and TTL expiry, drain via `trigger="outbox_retry"`, and re-synthesize payloads against current `RouteConfig.settings` so disabled/revoked Auto Actions are never re-injected. Expose `pending_outbox_count` in `route_status()`.
- **Monotonic Event Revisions (`#41`):** Track `revision`, `processed_revision`, and `notified_revision` on `inbox_events` with idempotent legacy backfill and revision-aware digest hashing so `A -> B -> A` state reverts deliver cleanly without entering an infinite triage loop.
- **Unique Rule ID Validation & Traceability (`#42`):** Reject duplicate `id` values in `auto_actions` and `triage_rules`, add deterministic `compute_rule_content_hash()`, and record each injected Auto Action's `id` and content hash in wake payloads and `trace["delivery"]["injected_auto_actions"]`.

## [0.9.0] — 2026-12-15

### Added
- **Source-Scoped `Triage Rules` (`triage_rules`):** Up to 100 toggleable per-route rules (up to 3,000 chars each, optional `sources` filter) alongside the common `triage_instructions`, injected only when matching sources are present in `changed_items`.
- Nested collapsible **Triage Rules** section inside **Triage** in `desktop/plugin.js` with `Sources` checkbox chips, `All sources` indicator, and collapsed summary counts.

## [0.8.1] — 2026-12-15

### Changed
- Raised `MAX_AUTO_ACTIONS` from `20` to `100` across kernel, validation, `waltz_configure`, Webapp UI, docs, and tests.
- Added optional per-rule `sources` filter to **Auto-Actions** (`[]` = all sources) with compact `Sources` checkbox chips in `desktop/plugin.js`.

## [0.8.0] — 2026-12-15

### Added
- **Per-Route `Auto-Actions` (`auto_actions`):** Multiple toggleable rules (`title`, `enabled`, `instruction` up to 3,000 chars) injected as `Pre-authorized Auto-Actions` on non-`daily_brief` wakes while strictly respecting `<untrusted_external_excerpt>` safety and bound-session Hermes approvals.
- Collapsible **Auto-Actions** section in `desktop/plugin.js` and `auto_actions` support in `waltz_configure`.

## [0.7.1] — 2026-12-15

### Changed
- Refactored `desktop/plugin.js` route cards into 6 collapsible toggle sections (+ nested **Custom Connectors** inside **Inbox Sources**) with live collapsed status summary badges and always-visible header actions (**Wake Now**, **Save Settings** with unsaved indicator, **Expand All / Collapse All**, two-step **Delete**).

## [0.7.0] — 2026-12-15

### Added
- **Triage-Driven Per-Item `remind_before`:** Source-agnostic lead-time reminders (e.g., `["1h", "30m"]`, `["15m"]`) set during `light` or `full` triage, deterministically promoted as `remind_due` (`remind_before_triggered`) on future polls with at-most-once firing, retry on failure, and automatic reset when event timestamps change.
- **Human-Friendly Follow-Up `delay`:** `waltz_followup`, Dashboard API, and Webapp Active Follow-Up Timers form now accept `"1h30m"`, `"45m"`, `"2d"`, etc. alongside `delay_minutes` and `due_at`.
- Run Trace Inspector display for `Remind Before` and `remind_due` badges.

## [0.6.4] — 2026-12-15

### Changed
- Expanded `plugin.yaml` `config_schema` with global defaults (`default_daily_brief_enabled`, `default_daily_brief_time`, `default_triage_mode`, `default_triage_timeout_sec`, `hermes_bin`), wired into `WaltzPluginRuntime` and `HermesTriageFilter`.
- Added public catalog metadata (`author`, `license`, `homepage`) and root MIT `LICENSE`; transitioned repository to public.

## [0.6.3] — 2026-12-15

### Added
- Configurable per-route `triage_timeout_sec` (`10`–`1800` seconds, default `300`) across kernel, validation, `HermesTriageFilter`, `waltz_configure`, and Webapp UI.

## [0.6.2] — 2026-12-15

### Changed
- Raised `MAX_INSTRUCTIONS_LEN` for `brief_instructions` and `triage_instructions` from `2,000` to `10,000` characters.

## [0.6.1] — 2026-12-15

### Added
- Independent `daily_brief_enabled` toggle and `brief_instructions` (with pre-populated default).
- Replaced `custom_instructions` with pre-populated `triage_instructions` and split Webapp UI into separate **Daily Brief** and **Triage** sections.

## [0.6.0] — 2026-12-15

### Added
- Unified SQLite `triage_results` ledger for both `light` and `full` triage modes, backed by the schema-enforced `waltz_record_triage` tool (6th registered tool).

## [0.5.0] – [0.5.3] — 2026-12-14 – 2026-12-15

### Added
- Two-mode triage (`light` via `ctx.llm` + compact Hermes memory; `full` via workspace-scoped `hermes chat --oneshot -Q --in <workspace_dir>`), capturing `workspace_dir` on `waltz_bind`.
- Delegated execution approval model to the bound channel's Hermes approval state and consolidated bundled documentation into a single `skills/hermes-waltz/SKILL.md`.
- Fail-closed `TRIAGE_ERROR` handling with automatic retry on transient triage failures.

## [0.4.0] – [0.4.1] — 2026-12-14

### Added
- `GoogleCalendarSource` default `singleEvents: true` / `orderBy: "startTime"`, per-source `extra_params` JSON overrides, generic read-only **Custom Connectors**, `waltz_configure` chat tool, and `Fetched` column in Recent Wake Runs.

## [0.3.0] – [0.3.1] — 2026-12-14

### Added
- Native zero-build Hermes Webapp / Desktop sidebar plugin (`desktop/plugin.js`), rich per-route `settings_json` migration, paginated wake runs (`GET /routes/{route_id}/runs`), and clickable inline **Run Trace Inspector** (`runs.trace_json`).

## [0.2.0] — 2026-12-14

### Added
- Dashboard Settings backend (`dashboard/plugin_api.py`), classic dashboard UI (`dashboard/dist/index.js`), `config_schema` in `plugin.yaml`, and `WaltzStore.delete_route` / `cancel_timer`.

## [0.1.0] – [0.1.1] — 2026-12-14

### Added
- Initial pure-Python + SQLite WAL `WaltzKernel`, `GoogleCalendarSource`, `GmailSource` (`in:inbox is:unread` default + `seeded_at` sliding-window guard), `HermesDeliveryAdapter` (`ctx.inject_message`), `waltz-scheduler` daemon thread fallback, and core tools (`waltz_bind`, `waltz_status`, `waltz_followup`, `waltz_wake_now`).
