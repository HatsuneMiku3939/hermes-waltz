"""Read-only Gmail Inbox source adapter."""

from __future__ import annotations

from datetime import UTC
from typing import Any

from waltz.kernel.models import InboxItem, compute_snapshot_hash
from waltz.kernel.ports import Clock, SystemClock
from waltz.sources.connector_port import (
    ConnectorPort,
    enforce_readonly_allowlist,
    extract_connector_error,
    normalize_connector_tool_name,
)

DEFAULT_GMAIL_QUERY = "in:inbox is:unread"
GMAIL_FETCH_EMAILS_TOOL = normalize_connector_tool_name("gmail", "FETCH_EMAILS")
MAX_SNIPPET_LENGTH = 200


def _extract_snippet(raw: dict[str, Any]) -> str:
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

    return text[:MAX_SNIPPET_LENGTH]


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
        name: str = "gmail",
    ) -> None:
        self.name = name
        self._connector = connector
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._user_id = user_id
        self._max_results = max_results
        self._query = query
        self._extra_params: dict[str, Any] = dict(extra_params) if extra_params else {}

    def poll(self) -> tuple[list[InboxItem], str | None]:
        """Poll recent email messages and normalize into stable-hash InboxItems."""
        denied = enforce_readonly_allowlist(GMAIL_FETCH_EMAILS_TOOL)
        if denied is not None:
            return [], extract_connector_error(denied)

        now_utc = self._clock.now_utc().astimezone(UTC)
        arguments: dict[str, Any] = {
            "user_id": self._user_id,
            "max_results": self._max_results,
        }
        if self._query:
            arguments["query"] = self._query
        if self._extra_params:
            arguments.update(self._extra_params)
        call_id = f"{self.name}-fetch-emails-{int(now_utc.timestamp())}"

        try:
            response = self._connector.call_readonly(
                GMAIL_FETCH_EMAILS_TOOL,
                arguments,
                call_id,
            )
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"

        error = extract_connector_error(response)
        if error is not None:
            return [], error

        data = response.get("response", {}).get("data", {})
        raw_messages = data.get("messages", []) if isinstance(data, dict) else []
        if not isinstance(raw_messages, list):
            return [], "INVALID_RESPONSE: messages is not a list"

        inbox_items: list[InboxItem] = []
        for raw in raw_messages:
            if not isinstance(raw, dict):
                continue
            message_id = str(raw.get("messageId") or raw.get("id") or "").strip()
            if not message_id:
                continue

            thread_id = str(raw.get("threadId") or "")
            raw_labels = raw.get("labelIds") or []
            labels = (
                sorted(str(label) for label in raw_labels) if isinstance(raw_labels, list) else []
            )
            timestamp = str(raw.get("messageTimestamp") or "")
            subject = str(raw.get("subject") or "")
            sender = str(raw.get("sender") or "")
            snippet = _extract_snippet(raw)
            unread = "UNREAD" in labels

            stable_fields = {
                "id": message_id,
                "threadId": thread_id,
                "labels": labels,
                "timestamp": timestamp,
            }
            snapshot_hash = compute_snapshot_hash(stable_fields)
            inbox_items.append(
                InboxItem(
                    source=self.name,
                    item_id=message_id,
                    kind="email_message",
                    snapshot_hash=snapshot_hash,
                    metadata={
                        "unread": unread,
                        "labels": labels,
                        "subject": subject,
                        "sender": sender,
                        "timestamp": timestamp,
                        "snippet": snippet,
                    },
                )
            )

        return inbox_items, None
