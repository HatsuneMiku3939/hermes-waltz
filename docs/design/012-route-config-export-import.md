# 012 — Route Configuration Export & Import (UI-Only JSON Backup/Restore)

> **Status**: Implemented (v0.19.0)  
> **Related PRD**: [`docs/prd/002-settings-ui.md`](../prd/002-settings-ui.md)  
> **Related Designs**: [`001-architecture.md`](001-architecture.md), [`004-readonly-tool-polling.md`](004-readonly-tool-polling.md), [`006-security-model.md`](006-security-model.md), [`007-built-in-connectors.md`](007-built-in-connectors.md)

## 1. Context & Goal

Route settings (`triage_instructions`, `triage_rules`, `auto_actions`, `brief_instructions`, `source_configs`, `custom_sources`, `quiet_hours`, `triage_context_detail`, `triage_model`, `triage_provider`, etc.) currently exist only inside `waltz.db`. Operators need a safe, portable way to back up a route's configuration before major edits, restore after accidental changes or DB resets, or migrate settings to another host/profile—without copying channel bindings, tracked events, or runtime state.

### Scope Boundaries

- **JSON-only portable format** with an explicit `schema_version` (`1`).
- **Webapp / Dashboard UI-only surface** backed by Dashboard API endpoints (`GET /routes/{route_id}/export`, `POST /routes/{route_id}/import/preview`, `POST /routes/{route_id}/import`). No chat tool is exposed for export or import, keeping large backup JSON out of LLM context and eliminating any prompt-injection write path from `full` triage or chat sessions.
- **No brand-new route creation on import**: Import targets an existing bound route so `SessionAuthority` (`waltz_bind` from a live chat session) remains intact.

---

## 2. Export Format (`schema_version: 1`)

### Included Fields (Portable Configuration)

Matches all 15 canonical keys in `default_route_settings()` / `normalize_route_settings()` (`waltz/kernel/models.py`):

```json
{
  "schema_version": 1,
  "exported_at": "2027-01-02T03:00:00+00:00",
  "source_route_id": "personal",
  "config": {
    "sources": ["googlecalendar", "gmail"],
    "poll_interval_sec": 600,
    "daily_brief_time": "08:00",
    "timezone": "Asia/Tokyo",
    "settings": {
      "daily_brief_enabled": true,
      "brief_instructions": "...",
      "triage_enabled": true,
      "triage_mode": "full",
      "triage_model": "",
      "triage_provider": "",
      "triage_timeout_sec": 300,
      "triage_context_detail": "medium",
      "workspace_dir": "/path/to/workspace",
      "triage_instructions": "...",
      "triage_rules": [],
      "auto_actions": [],
      "quiet_hours": { "enabled": true, "start": "23:00", "end": "07:00" },
      "source_configs": {},
      "custom_sources": []
    }
  }
}
```

- `source_route_id` is informational metadata only; importing into a different target `route_id` is allowed (emitting an informational `SOURCE_ROUTE_ID_DIFFERENT` warning).
- Export normalizes `settings` through `normalize_route_settings()` so legacy aliases or missing defaults are emitted cleanly.

### Explicitly Excluded Fields (Runtime State & Bindings)

Never exported, and rejected with HTTP `400` (`ValueError`) if present in an import payload:

- Channel binding: `session_key`, `rebound_at`
- Runtime watermarks & counters: `seeded_at`, `last_daily_brief_date`, `pending_manual_wake`, `consecutive_delivery_failures`, `expired_outbox_since_last_delivery`, `last_delivery_ok_at`, `last_delivery_error_at`, `last_delivery_error`, `last_health_alert_fingerprint`, `last_health_alert_at`
- Operational tables: `inbox_events`, `timers`, `outbox`, `runs`, `triage_results`, `source_state`
- Secrets/credentials: Waltz stores no tokens or credentials in `routes`; export never reads `.env` or Hermes secret stores.

---

## 3. Validation, Environment Mismatch & Merge Semantics

### 3.1 Strict Validation Parity

Both `/import/preview` (dry-run) and `/import` (apply) run the exact same pipeline:

1. **Raw body & envelope check**:
   - FastAPI router rejects raw request bodies exceeding `512 KiB` before JSON parsing (HTTP `413` / `400`), and `prepare_route_import()` enforces the same `MAX_CONFIG_BACKUP_BYTES = 512 * 1024` bound on serialized payload size for direct service calls.
   - Reject non-object JSON, unsupported `schema_version` (only integer `1` accepted), missing `config`, or any unknown key in the top-level envelope (`{schema_version, exported_at, source_route_id, config}`), in `config` (`{sources, poll_interval_sec, daily_brief_time, timezone, settings}`), or in `config.settings` (exact allowlist of the 15 canonical `default_route_settings()` keys). Unknown or runtime keys are always rejected with `ValueError` (HTTP `400`) so typos never silently drop configuration.
2. **Environment-dependent field resolution** (Section 3.2).
3. **Canonical `apply_route_update()` validation**: Pass the resolved `config` payload through `apply_route_update(existing, resolved_payload, available_types, merge_source_configs=False)` so every invariant enforced by `PUT /routes/{route_id}` and `waltz_configure` applies identically:
   - Read-only `tool_policy` verb/core-tool guards on all `custom_sources`
   - Built-in connector schema & allowlist validation
   - `workspace_dir`, `triage_model`, and `triage_provider` CLI-safe string validation (no leading `-`, newlines, or control characters)
   - Rule counts/lengths (`triage_rules`, `auto_actions`), IANA `timezone`, `HH:MM` schedules, `triage_context_detail`
4. **Dry-run vs. apply**:
   - `/import/preview` never writes to SQLite.
   - `/import` writes via `store.upsert_route(updated, now_iso)` while preserving `session_key`, `seeded_at`, `last_daily_brief_date`, delivery/health alert state, and all runtime tables (`inbox_events`, `timers`, `outbox`, `runs`, `triage_results`, `source_state`).

### 3.2 Environment-Dependent Field Policy (`workspace_dir` & `connector_alias`)

Backups restored onto another machine or profile frequently differ in two environment-bound fields:

1. **`settings.workspace_dir`**:
   - **Default (`apply_workspace_dir=False`)**: If the current route already has a `workspace_dir` and the backup has a different `workspace_dir`, keep the target route's existing `workspace_dir` and emit a `WORKSPACE_DIR_MISMATCH` warning. If the effective `workspace_dir` does not exist on the local filesystem, also emit `WORKSPACE_DIR_MISSING`.
   - **Explicit override (`apply_workspace_dir=True`)**: Apply the backup's `workspace_dir` (still subject to CLI-safe validation; emit `WORKSPACE_DIR_MISSING` if the directory does not currently exist on disk).
2. **Built-in `source_configs.<source>.connector_alias`**:
   - Recall [Design 007](007-built-in-connectors.md) and `check_hosted_connector_bindings()` (`waltz/sources/validation/source_configs.py`): once any built-in hosted connector has a pinned `connector_alias` in `existing.settings["source_configs"]` (even if that source is currently disabled in `sources`), `apply_route_update()` forbids changing or clearing that pinned alias on the same route to prevent cross-account `inbox_events` contamination.
   - **Preservation rule**: Iterate over every built-in hosted connector that has a pinned `connector_alias` on `existing` (including legacy `extra_params.connector_alias` via `extract_connector_alias()`). Even if that source key is omitted from the backup's `source_configs`, preserve the existing pinned `connector_alias` in the resolved `source_configs` and strip any conflicting legacy `extra_params.connector_alias` from the backup entry before calling `apply_route_update()`, emitting `CONNECTOR_ALIAS_PRESERVED` whenever the backup's alias differed or was absent.
   - **Adoption on unpinned sources**: For sources that are currently unpinned on `existing`, adopt the backup's `connector_alias` (if present) and emit an informational `CONNECTOR_ALIAS_ADOPTED` warning so the operator verifies the alias exists in this profile.
   - **No silent alias swap**: Import never bypasses the pinned-alias invariant from Design 007. To switch accounts, the operator creates or re-seeds a fresh route.

---

## 4. Layer Placement, Diff Preview & Dashboard API Contract

### Validation-Layer Module (`waltz/sources/validation/backup.py`)

Because export/import operates on `RouteConfig` plus source-validation invariants (`apply_route_update`, `HOSTED_CONNECTOR_SOURCES`, `extract_connector_alias`) and never touches SQLite (`WaltzStore`), placing this module at **`waltz/sources/validation/backup.py`** preserves the strict kernel boundary (`waltz/kernel/` has zero imports from `waltz.sources`, `waltz.hermes_adapter`, `hermes_cli`, or `gateway`) without awkward callback indirection. Its sole runtime caller (`dashboard/plugin_api.py`) already imports from `waltz.sources.validation`.

Define in `waltz/sources/validation/backup.py`:

- `export_route_config(route: RouteConfig, *, exported_at: str) -> dict[str, Any]`
- `prepare_route_import(existing: RouteConfig, bundle: dict[str, Any], available_types: tuple[str, ...], *, apply_workspace_dir: bool = False, path_exists: Callable[[str], bool] | None = None) -> ImportPreviewResult`
  - Returns:
    - `updated: RouteConfig` (validated candidate)
    - `has_changes: bool`
    - `diff: dict[str, Any]` — compact structured summary:
      - `changed_fields`: list of top-level keys (`sources`, `poll_interval_sec`, `daily_brief_time`, `timezone`, plus changed `settings.*` keys)
      - `sources`: `{added: [...], removed: [...]}`
      - `triage_rules`: `{added: [...], removed: [...], modified: [...], unchanged_count: int}` (keyed by rule `id` with `title`)
      - `auto_actions`: `{added: [...], removed: [...], modified: [...], unchanged_count: int}`
      - `custom_sources`: `{added: [...], removed: [...], modified: [...]}` (keyed by `name`)
      - `scalar_changes`: `{field: {"before": ..., "after": ...}}` (long instruction texts summarized with char counts + changed flag to keep preview readable)
    - `warnings: tuple[dict[str, str], ...]` — `{code, field, message}` (`WORKSPACE_DIR_MISMATCH`, `WORKSPACE_DIR_MISSING`, `CONNECTOR_ALIAS_PRESERVED`, `CONNECTOR_ALIAS_ADOPTED`, `SOURCE_ROUTE_ID_DIFFERENT`)

### Dashboard API Endpoints (`dashboard/plugin_api.py`)

| Method & Path | Purpose | Error Semantics |
| --- | --- | --- |
| `GET /routes/{route_id}/export` | Return `schema_version: 1` JSON bundle for `route_id`. | `404` if unknown route. |
| `POST /routes/{route_id}/import/preview` | Validate `{bundle, apply_workspace_dir?}` and return `{ok, has_changes, diff, warnings}`. Zero DB writes. | `404` unknown route; `413`/`400` oversized, invalid schema, or validation error. |
| `POST /routes/{route_id}/import` | Re-validate `{bundle, apply_workspace_dir?}` and persist updated config via `upsert_route`. Returns `{ok, route, diff, warnings}`. | `404` unknown route; `413`/`400` oversized, invalid schema, or validation error. |

---

## 5. Desktop / Webapp UI Flow (`desktop/src/`)

- **Header actions**: Add compact `Export JSON` and `Import JSON` buttons to the route card header (or a grouped `Backup` action menu to keep header density low).
- **Export**: Calls `GET /routes/{route_id}/export` and triggers a browser file download named `waltz-<route_id>-config-YYYYMMDD.json`.
- **Import**:
  1. Opens an inline modal/panel with a `.json` file picker (or JSON paste area).
  2. Immediately calls `POST /routes/{route_id}/import/preview` and renders:
     - Validation errors inline (disabling Apply), or
     - Structured diff summary (added/removed sources, rule counts/titles, changed scalar fields) + warning banners for `workspace_dir` / `connector_alias` mismatches (with an unchecked-by-default checkbox `Overwrite local workspace_dir with backup value` when `WORKSPACE_DIR_MISMATCH` occurs).
  3. Clicking **Apply Backup** calls `POST /routes/{route_id}/import`, refreshes the route card state from the response, and clears any unsaved draft dirty flag.

---

## 6. Security & Isolation Summary

| Boundary | Control Type | Enforcement |
| --- | --- | --- |
| **No chat / Full Triage write surface** | **Hard Control** | Export and import are exposed exclusively on Dashboard API / Webapp UI; zero chat tools are registered for config backup/restore. |
| **Read-only polling preservation** | **Hard Control** | All imported `custom_sources` and `source_configs` pass `apply_route_update()` and `tool_policy` validation before persistence. |
| **Session & runtime state integrity** | **Hard Control** | `session_key`, `seeded_at`, delivery/health alert state, and all runtime tables are never overwritten by import. |
| **Pinned `connector_alias` integrity** | **Hard Control** | Existing pinned aliases (including on disabled sources) are preserved; cross-account alias swaps remain blocked. |
| **Payload size & strict schema bounds** | **Hard Control** | Raw body `512 KiB` cap, strict `schema_version == 1` check, and exact key allowlist reject oversized or malformed imports. |

---

## 7. Planned Verification & Acceptance Criteria

- **L1 Validation (`tests/waltz/sources/test_config_backup.py`)**: Round-trip export/import equality (including `triage_model`/`triage_provider`), runtime/binding exclusion, unknown-key & `schema_version` rejection, `tool_policy` write-verb rejection on imported `custom_sources`, `workspace_dir` preserve vs. override + missing-path warning, pinned `connector_alias` preservation (including disabled sources and legacy `extra_params.connector_alias` cleanup), and diff accuracy.
- **L1 Dashboard API (`tests/dashboard/test_plugin_api.py`)**: `/export`, `/import/preview` (zero DB mutation), `/import` (persists settings while preserving `session_key`, `seeded_at`, `inbox_events`, `timers`, `runs`, `outbox`), `512 KiB` size rejection, and `400`/`404` handling.
- **L1 Desktop UI (`desktop/tests/**/*.test.mjs`)**: Export download payload formatting, import preview diff & warning rendering, and apply flow state refresh.
