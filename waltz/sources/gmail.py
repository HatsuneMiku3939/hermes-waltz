"""Read-only Gmail Inbox source adapter."""

from __future__ import annotations

from datetime import UTC
from typing import Any

from waltz.kernel.models import (
    DEFAULT_MAX_REFETCH_PER_POLL,
    InboxItem,
    RefetchResult,
    compute_snapshot_hash,
)
from waltz.kernel.ports import Clock, SystemClock
from waltz.sources.connector_helpers import (
    poll_paginated_connector,
    refetch_connector_items,
    resolve_connector_alias,
    unwrap_single_item_envelope,
)
from waltz.sources.connector_port import (
    ConnectorPort,
    normalize_connector_tool_name,
)
from waltz.sources.item_mapping import MAX_SNIPPET_LENGTH as MAX_SNIPPET_LENGTH

DEFAULT_GMAIL_QUERY = "in:inbox is:unread"
GMAIL_FETCH_EMAILS_TOOL = normalize_connector_tool_name("gmail", "FETCH_EMAILS")
GMAIL_FETCH_MESSAGE_TOOL = normalize_connector_tool_name("gmail", "FETCH_MESSAGE_BY_MESSAGE_ID")


def _extract_snippet(raw: dict[str, Any], *, max_length: int = MAX_SNIPPET_LENGTH) -> str:
    """Extract and truncate a compact email snippet from preview or snippet fields."""
    preview = raw.get("preview")
    text = ""
    if isinstance(preview, dict):
        text = str(preview.get("body") or preview.get("snippet") or "")
    elif isinstance(preview, str):
        text = preview

    if not text:
        snippet = raw.get("snippet")
        if isinstance(snippet, str):
            text = snippet

    return text[: max(0, int(max_length))]


def _extract_header(raw: dict[str, Any], header_name: str) -> str:
    """Extract a header value from Gmail payload.headers when top-level fields are absent."""
    payload = raw.get("payload")
    if not isinstance(payload, dict):
        return ""
    headers = payload.get("headers")
    if not isinstance(headers, list):
        return ""
    target = header_name.lower()
    for entry in headers:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if isinstance(name, str) and name.strip().lower() == target:
            value = entry.get("value")
            return str(value) if value is not None else ""
    return ""


def _extract_single_message(response: Any) -> dict[str, Any] | None:
    """Extract a single message dict from hosted connector single-item response envelopes."""
    return unwrap_single_item_envelope(
        response,
        envelope_key="message",
        id_keys=("messageId", "id"),
    )


class GmailSource:
    """Read-only Gmail source backed by a ConnectorPort."""

    def __init__(
        self,
        connector: ConnectorPort,
        clock: Clock | None = None,
        user_id: str = "me",
        max_results: int = 10,
        query: str | None = DEFAULT_GMAIL_QUERY,
        extra_params: dict[str, Any] | None = None,
        *,
        connector_alias: str | None = None,
        max_pages: int = 5,
        max_total_items: int = 50,
        track_vanished: bool = False,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
        max_snippet_length: int = MAX_SNIPPET_LENGTH,
        name: str = "gmail",
    ) -> None:
        self.name = name
        self._connector = connector
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._user_id = user_id
        self._max_results = max_results
        self._max_pages = max(1, int(max_pages))
        self._max_total_items = max(1, int(max_total_items))
        self._max_snippet_length = max(0, int(max_snippet_length))
        self._query = query
        self._connector_alias, self._extra_params = resolve_connector_alias(
            connector_alias, extra_params
        )
        self.track_vanished: bool = bool(track_vanished)
        self.max_refetch_per_poll: int = max(1, int(max_refetch_per_poll))
        self.last_poll_truncated: bool = False

    def _normalize_raw_message(self, raw: dict[str, Any]) -> InboxItem | None:
        """Normalize a raw Gmail message dict into an InboxItem."""
        message_id = str(raw.get("messageId") or raw.get("id") or "").strip()
        if not message_id:
            return None
        thread_id = str(raw.get("threadId") or "")
        raw_labels = raw.get("labelIds") or []
        labels = sorted(str(label) for label in raw_labels) if isinstance(raw_labels, list) else []
        timestamp = str(raw.get("messageTimestamp") or raw.get("internalDate") or "")
        subject = str(raw.get("subject") or "") or _extract_header(raw, "Subject")
        sender = str(raw.get("sender") or "") or _extract_header(raw, "From")
        snippet = _extract_snippet(raw, max_length=self._max_snippet_length)
        unread = "UNREAD" in labels
        participants = [sender.strip()] if sender.strip() else []

        stable_fields = {
            "id": message_id,
            "threadId": thread_id,
            "labels": labels,
            "timestamp": timestamp,
        }
        snapshot_hash = compute_snapshot_hash(stable_fields)
        return InboxItem(
            source=self.name,
            item_id=message_id,
            kind="email_message",
            snapshot_hash=snapshot_hash,
            metadata={
                "unread": unread,
                "labels": labels,
                "subject": subject,
                "sender": sender,
                "thread_id": thread_id,
                "participants": participants,
                "timestamp": timestamp,
                "snippet": snippet,
            },
        )

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll recent email messages across bounded pages into stable-hash InboxItems."""
        self.last_poll_truncated = False
        now_ts = int(self._clock.now_utc().astimezone(UTC).timestamp())
        base_arguments: dict[str, Any] = {
            "user_id": self._user_id,
            "max_results": self._max_results,
        }
        if self._query:
            base_arguments["query"] = self._query
        if self._extra_params:
            base_arguments.update(self._extra_params)
        if self._connector_alias is not None:
            base_arguments["connector_alias"] = self._connector_alias

        items, err, truncated = poll_paginated_connector(
            connector=self._connector,
            tool=GMAIL_FETCH_EMAILS_TOOL,
            base_arguments=base_arguments,
            call_id_prefix=f"{self.name}-fetch-emails",
            page_token_param="page_token",
            items_key="messages",
            extract_raw_id=lambda raw: str(raw.get("messageId") or raw.get("id") or "").strip(),
            normalize_raw=self._normalize_raw_message,
            max_pages=self._max_pages,
            effective_cap=max(self._max_results, self._max_total_items),
            now_ts=now_ts,
        )
        self.last_poll_truncated = truncated
        return items, err

    def refetch_items(self, item_ids: list[str]) -> RefetchResult:
        """Refetch vanished Gmail message IDs with format='metadata' under the read-only allowlist."""
        now_ts = int(self._clock.now_utc().astimezone(UTC).timestamp())
        return refetch_connector_items(
            connector=self._connector,
            tool=GMAIL_FETCH_MESSAGE_TOOL,
            connector_alias=self._connector_alias,
            item_ids=item_ids,
            call_id_prefix=f"{self.name}-fetch-message",
            build_arguments=lambda item_id: {
                "user_id": self._user_id,
                "message_id": item_id,
                "format": "metadata",
            },
            extract_single=_extract_single_message,
            normalize_raw=self._normalize_raw_message,
            missing_payload_error="INVALID_RESPONSE: missing message payload",
            now_ts=now_ts,
        )
