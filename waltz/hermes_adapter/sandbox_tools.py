"""Read-only Triage Sandbox tool handlers (`waltz_list_inbox`, `waltz_preview_triage`)."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any

from waltz.hermes_adapter.context_guard import resolve_bound_session_key
from waltz.hermes_adapter.profile_scope import bind_profile_scope
from waltz.hermes_adapter.tools_common import error_json, json_dumps
from waltz.kernel.explain import explain_item
from waltz.kernel.formatting import extract_item_title
from waltz.kernel.lifecycle import extract_item_lifecycle
from waltz.kernel.models import InboxItem, RouteConfig
from waltz.kernel.ports import Clock
from waltz.kernel.sandbox import (
    ALLOWED_DRAFT_SETTINGS_KEYS,
    MAX_LIST_INBOX_LIMIT,
    MAX_PREVIEW_ITEMS,
    MAX_QUERY_CHARS,
    ItemPreviewResult,
    build_synthetic_item,
    preview_triage,
    resolve_run_replay_items,
    wrap_untrusted_text,
)
from waltz.kernel.store import WaltzStore
from waltz.sources.validation import apply_route_update

if TYPE_CHECKING:
    from waltz.sources.registry import SourceRegistry


def _serialize_preview_results(preview_results: list[ItemPreviewResult]) -> list[dict[str, Any]]:
    """Serialize deterministic sandbox preview results with untrusted title wrapping."""
    serialized: list[dict[str, Any]] = []
    for entry in preview_results:
        raw_title = extract_item_title(entry.item)
        diff_dict: dict[str, Any] | None = None
        if entry.diff is not None:
            diff_dict = {
                "triage_context_changed": entry.diff.triage_context_changed,
                "wake_payload_changed": entry.diff.wake_payload_changed,
                "added_triage_rules": entry.diff.added_triage_rules,
                "removed_triage_rules": entry.diff.removed_triage_rules,
                "added_auto_actions": entry.diff.added_auto_actions,
                "removed_auto_actions": entry.diff.removed_auto_actions,
            }
        serialized.append(
            {
                "item": {
                    "source": entry.item.source,
                    "item_id": entry.item.item_id,
                    "kind": entry.item.kind,
                    "title": wrap_untrusted_text(raw_title) if raw_title else "",
                },
                "triage_context": entry.preview.triage_context,
                "matched_triage_rules": entry.preview.matched_triage_rules,
                "matched_auto_actions": entry.preview.matched_auto_actions,
                "wake_payload_preview": entry.preview.wake_payload_preview,
                "diff": diff_dict,
            }
        )
    return serialized


class SandboxToolsMixin:
    """Mixin implementing read-only inbox lookup and zero-LLM triage sandbox preview tools."""

    store: WaltzStore
    clock: Clock

    if TYPE_CHECKING:
        registry: SourceRegistry

    def _profile_scope_cm(self) -> Any:
        owner_home = getattr(self, "_owner_home", None)
        if isinstance(owner_home, Path):
            return bind_profile_scope(owner_home)
        return nullcontext()

    def _resolve_route_for_read(self, raw_route_id: Any) -> tuple[RouteConfig | None, str | None]:
        """Resolve an explicit route_id or infer the single route bound to the calling session."""
        if raw_route_id is not None and not isinstance(raw_route_id, str):
            return None, error_json("INVALID_ARGUMENT", "'route_id' must be a string.")
        explicit = raw_route_id.strip() if isinstance(raw_route_id, str) else ""
        if explicit:
            route = self.store.get_route(explicit)
            if route is None:
                return None, error_json(
                    "UNKNOWN_ROUTE",
                    f"Route '{explicit}' is not bound. Run waltz_bind first.",
                )
            return route, None

        caller_session_key = resolve_bound_session_key()
        if not caller_session_key:
            return None, error_json(
                "SESSION_KEY_REQUIRED",
                "Could not determine calling session key; pass 'route_id' explicitly.",
            )
        matching = [
            route for route in self.store.list_routes() if route.session_key == caller_session_key
        ]
        if not matching:
            return None, error_json(
                "UNKNOWN_ROUTE",
                "No Waltz route is bound to the current session; pass 'route_id' explicitly.",
            )
        if len(matching) > 1:
            ids = ", ".join(sorted(r.route_id for r in matching))
            return None, error_json(
                "AMBIGUOUS_ROUTE",
                f"Multiple routes ({ids}) share the current session; pass 'route_id' explicitly.",
            )
        return matching[0], None

    @staticmethod
    def _extract_item_timestamp(metadata: dict[str, Any]) -> str:
        for key in ("timestamp", "start", "due_at", "updated"):
            val = metadata.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return ""

    @staticmethod
    def _prepare_draft_settings_for_preview(
        raw_draft: Any,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Validate draft_settings allowlist and assign deterministic preview-only rule IDs."""
        if raw_draft is None:
            return None, None
        if not isinstance(raw_draft, dict):
            return None, error_json("INVALID_ARGUMENT", "'draft_settings' must be an object.")
        if not raw_draft:
            return None, None

        disallowed = sorted(set(raw_draft.keys()) - ALLOWED_DRAFT_SETTINGS_KEYS)
        if disallowed:
            allowed = ", ".join(sorted(ALLOWED_DRAFT_SETTINGS_KEYS))
            return None, error_json(
                "INVALID_ARGUMENT",
                f"Unsupported draft_settings key(s): {', '.join(disallowed)}. "
                f"Allowed keys: {allowed}.",
            )

        prepared: dict[str, Any] = {}
        for key, value in raw_draft.items():
            if key in ("triage_rules", "auto_actions") and isinstance(value, list):
                prefix = "draft-rule" if key == "triage_rules" else "draft-action"
                normalized_list: list[Any] = []
                for idx, entry in enumerate(value, start=1):
                    if isinstance(entry, dict):
                        copied = dict(entry)
                        raw_id = copied.get("id")
                        if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()):
                            copied["id"] = f"{prefix}-{idx}"
                        normalized_list.append(copied)
                    else:
                        normalized_list.append(entry)
                prepared[key] = normalized_list
            else:
                prepared[key] = value
        return prepared, None

    def _resolve_stored_preview_items(
        self,
        route_id: str,
        raw_item_ids: Any,
    ) -> tuple[list[InboxItem], str | None]:
        """Validate and load stored inbox items referenced by `item_ids`."""
        if not isinstance(raw_item_ids, list):
            return [], error_json("INVALID_ARGUMENT", "'item_ids' must be a list.")
        resolved: list[InboxItem] = []
        missing_keys: list[str] = []
        for idx, entry in enumerate(raw_item_ids):
            if not isinstance(entry, dict):
                return [], error_json(
                    "INVALID_ARGUMENT",
                    f"item_ids[{idx}] must be an object with 'source' and 'item_id'.",
                )
            src = entry.get("source")
            iid = entry.get("item_id")
            if (
                not isinstance(src, str)
                or not src.strip()
                or not isinstance(iid, str)
                or not iid.strip()
            ):
                return [], error_json(
                    "INVALID_ARGUMENT",
                    f"item_ids[{idx}] requires non-empty string 'source' and 'item_id'.",
                )
            found = self.store.get_inbox_event(route_id, src.strip(), iid.strip())
            if found is None:
                missing_keys.append(f"{src.strip()}:{iid.strip()}")
            else:
                resolved.append(found)
        if missing_keys:
            return [], error_json(
                "NOT_FOUND",
                f"Stored inbox item(s) not found: {', '.join(missing_keys)}.",
                missing_items=missing_keys,
            )
        return resolved, None

    def _resolve_preview_items(
        self,
        route_id: str,
        args: dict[str, Any],
    ) -> tuple[list[InboxItem], str | None]:
        """Resolve preview items across item_ids, historical run_id replay, and synthetic_items."""
        resolved_items: list[InboxItem] = []

        raw_item_ids = args.get("item_ids")
        if raw_item_ids is not None:
            stored_items, err = self._resolve_stored_preview_items(route_id, raw_item_ids)
            if err is not None:
                return [], err
            resolved_items.extend(stored_items)

        raw_run_id = args.get("run_id")
        if raw_run_id is not None:
            if isinstance(raw_run_id, bool) or not isinstance(raw_run_id, int) or raw_run_id < 1:
                return [], error_json("INVALID_ARGUMENT", "'run_id' must be a positive integer.")
            try:
                resolved_items.extend(resolve_run_replay_items(self.store, route_id, raw_run_id))
            except KeyError as exc:
                return [], error_json("NOT_FOUND", str(exc))

        raw_synthetic = args.get("synthetic_items")
        if raw_synthetic is not None:
            if not isinstance(raw_synthetic, list):
                return [], error_json("INVALID_ARGUMENT", "'synthetic_items' must be a list.")
            for idx, raw_item in enumerate(raw_synthetic, start=1):
                try:
                    resolved_items.append(build_synthetic_item(raw_item, idx))
                except ValueError as exc:
                    return [], error_json("INVALID_ARGUMENT", str(exc))

        if not resolved_items:
            return [], error_json(
                "INVALID_ARGUMENT",
                "No previewable items resolved; provide at least one item via "
                "'item_ids', 'run_id', or 'synthetic_items'.",
            )
        if len(resolved_items) > MAX_PREVIEW_ITEMS:
            return [], error_json(
                "INVALID_ARGUMENT",
                f"Too many items ({len(resolved_items)}); maximum is {MAX_PREVIEW_ITEMS}.",
            )
        return resolved_items, None

    def handle_list_inbox(self, args: dict[str, Any], **kwargs: Any) -> str:
        """Tool handler for waltz_list_inbox (read-only lookup and Unicode search)."""
        del kwargs
        with self._profile_scope_cm():
            route, err = self._resolve_route_for_read(args.get("route_id"))
            if err is not None or route is None:
                return err or error_json("UNKNOWN_ROUTE", "Route not found.")

            raw_source = args.get("source")
            if raw_source is not None and not isinstance(raw_source, str):
                return error_json("INVALID_ARGUMENT", "'source' must be a string.")
            source_filter = raw_source.strip() if isinstance(raw_source, str) else ""

            raw_query = args.get("query")
            if raw_query is not None and not isinstance(raw_query, str):
                return error_json("INVALID_ARGUMENT", "'query' must be a string.")
            query_str = raw_query.strip() if isinstance(raw_query, str) else ""
            if len(query_str) > MAX_QUERY_CHARS:
                return error_json(
                    "INVALID_ARGUMENT",
                    f"'query' must be at most {MAX_QUERY_CHARS} characters.",
                )

            raw_limit = args.get("limit", 20)
            if (
                isinstance(raw_limit, bool)
                or not isinstance(raw_limit, int)
                or raw_limit < 1
                or raw_limit > MAX_LIST_INBOX_LIMIT
            ):
                return error_json(
                    "INVALID_ARGUMENT",
                    f"'limit' must be an integer between 1 and {MAX_LIST_INBOX_LIMIT}.",
                )

            raw_include_runs = args.get("include_runs", False)
            if not isinstance(raw_include_runs, bool):
                return error_json("INVALID_ARGUMENT", "'include_runs' must be a boolean.")

            rows = self.store.list_recent_inbox_events(
                route.route_id,
                source=source_filter or None,
                query=query_str or None,
                limit=raw_limit,
            )
            items_out: list[dict[str, Any]] = []
            for row in rows:
                metadata = row["metadata"] if isinstance(row.get("metadata"), dict) else {}
                row_item = InboxItem(
                    source=str(row["source"]),
                    item_id=str(row["item_id"]),
                    snapshot_hash=str(row.get("snapshot_hash", "")),
                    kind=str(row["kind"]),
                    metadata=metadata,
                )
                raw_title = extract_item_title(row_item)
                raw_snippet = str(metadata.get("snippet", "") or "")
                raw_status = str(metadata.get("status", "") or "")
                items_out.append(
                    {
                        "source": row["source"],
                        "item_id": row["item_id"],
                        "kind": row["kind"],
                        "title": wrap_untrusted_text(raw_title) if raw_title else "",
                        "timestamp": self._extract_item_timestamp(metadata),
                        "snippet": wrap_untrusted_text(raw_snippet) if raw_snippet else "",
                        "status": wrap_untrusted_text(raw_status) if raw_status else "",
                        "lifecycle": extract_item_lifecycle(metadata),
                        "last_seen_at": row["last_seen_at"],
                        "in_latest_poll": row["in_latest_poll"],
                    }
                )

            recent_runs: list[dict[str, Any]] = []
            if raw_include_runs:
                runs, _total = self.store.list_runs(route.route_id, limit=10)
                for run in runs:
                    recent_runs.append(
                        {
                            "run_id": run["id"],
                            "started_at": run["started_at"],
                            "trigger": run.get("trigger", ""),
                            "decision": run["decision"],
                            "changed_count": run.get("changed_events", 0),
                        }
                    )

            return json_dumps(
                {
                    "ok": True,
                    "route_id": route.route_id,
                    "items": items_out,
                    "recent_runs": recent_runs,
                }
            )

    def handle_preview_triage(self, args: dict[str, Any], **kwargs: Any) -> str:
        """Tool handler for waltz_preview_triage (deterministic, zero-LLM preview)."""
        del kwargs
        with self._profile_scope_cm():
            route, err = self._resolve_route_for_read(args.get("route_id"))
            if err is not None or route is None:
                return err or error_json("UNKNOWN_ROUTE", "Route not found.")

            resolved_items, items_err = self._resolve_preview_items(route.route_id, args)
            if items_err is not None:
                return items_err

            prepared_draft, draft_err = self._prepare_draft_settings_for_preview(
                args.get("draft_settings")
            )
            if draft_err is not None:
                return draft_err

            draft_route: RouteConfig | None = None
            if prepared_draft is not None:
                try:
                    draft_route = apply_route_update(
                        route,
                        prepared_draft,
                        self.registry.available_types(),
                        merge_source_configs=True,
                    )
                except ValueError as exc:
                    return error_json("INVALID_ARGUMENT", str(exc))

            preview_results = preview_triage(
                self.store,
                route,
                resolved_items,
                now_utc=self.clock.now_utc(),
                draft_route=draft_route,
            )
            return json_dumps(
                {
                    "ok": True,
                    "route_id": route.route_id,
                    "has_draft": draft_route is not None,
                    "results": _serialize_preview_results(preview_results),
                }
            )

    def handle_explain_item(self, args: dict[str, Any], **kwargs: Any) -> str:
        """Tool handler for waltz_explain_item (read-only chronological 'Why' replay)."""
        del kwargs
        with self._profile_scope_cm():
            route, err = self._resolve_route_for_read(args.get("route_id"))
            if err is not None or route is None:
                return err or error_json("UNKNOWN_ROUTE", "Route not found.")

            raw_item_id = args.get("item_id")
            if raw_item_id is not None and not isinstance(raw_item_id, str):
                return error_json("INVALID_ARGUMENT", "'item_id' must be a string.")
            item_id = raw_item_id.strip() if isinstance(raw_item_id, str) else ""

            raw_source = args.get("source")
            if raw_source is not None and not isinstance(raw_source, str):
                return error_json("INVALID_ARGUMENT", "'source' must be a string.")
            source = raw_source.strip() if isinstance(raw_source, str) else ""

            raw_query = args.get("query")
            if raw_query is not None and not isinstance(raw_query, str):
                return error_json("INVALID_ARGUMENT", "'query' must be a string.")
            query = raw_query.strip() if isinstance(raw_query, str) else ""
            if len(query) > MAX_QUERY_CHARS:
                return error_json(
                    "INVALID_ARGUMENT",
                    f"'query' must be at most {MAX_QUERY_CHARS} characters.",
                )

            if not item_id and not query:
                return error_json(
                    "INVALID_ARGUMENT",
                    "Provide at least one of 'item_id' or 'query'.",
                )

            result = explain_item(
                self.store,
                route.route_id,
                item_id=item_id or None,
                source=source or None,
                query=query or None,
            )
            return json_dumps({"ok": True, **result})
