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
from waltz.sources.connector_port import (
    ConnectorPort,
    enforce_readonly_allowlist,
    extract_connector_error,
    is_not_found_connector_error,
    normalize_connector_tool_name,
)

DEFAULT_GMAIL_QUERY = "in:inbox is:unread"
GMAIL_FETCH_EMAILS_TOOL = normalize_connector_tool_name("gmail", "FETCH_EMAILS")
GMAIL_FETCH_MESSAGE_TOOL = normalize_connector_tool_name("gmail", "FETCH_MESSAGE_BY_MESSAGE_ID")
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
    if not isinstance(response, dict):
        return None
    candidates: list[Any] = []
    inner = response.get("response")
    if isinstance(inner, dict):
        inner_data = inner.get("data")
        if isinstance(inner_data, dict):
            if isinstance(inner_data.get("message"), dict):
                candidates.append(inner_data["message"])
            candidates.append(inner_data)
    top_data = response.get("data")
    if isinstance(top_data, dict):
        if isinstance(top_data.get("message"), dict):
            candidates.append(top_data["message"])
        candidates.append(top_data)
    if isinstance(response.get("message"), dict):
        candidates.append(response["message"])
    candidates.append(response)
    for candidate in candidates:
        if (
            isinstance(candidate, dict)
            and str(candidate.get("messageId") or candidate.get("id") or "").strip()
        ):
            return candidate
    return None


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
        max_pages: int = 5,
        max_total_items: int = 50,
        track_vanished: bool = False,
        max_refetch_per_poll: int = DEFAULT_MAX_REFETCH_PER_POLL,
        name: str = "gmail",
    ) -> None:
        self.name = name
        self._connector = connector
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._user_id = user_id
        self._max_results = max_results
        self._max_pages = max(1, int(max_pages))
        self._max_total_items = max(1, int(max_total_items))
        self._query = query
        self._extra_params: dict[str, Any] = dict(extra_params) if extra_params else {}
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
        snippet = _extract_snippet(raw)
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
        denied = enforce_readonly_allowlist(GMAIL_FETCH_EMAILS_TOOL)
        if denied is not None:
            return [], extract_connector_error(denied)

        now_utc = self._clock.now_utc().astimezone(UTC)
        effective_cap = max(self._max_results, self._max_total_items)
        base_arguments: dict[str, Any] = {
            "user_id": self._user_id,
            "max_results": self._max_results,
        }
        if self._query:
            base_arguments["query"] = self._query
        if self._extra_params:
            base_arguments.update(self._extra_params)

        inbox_items: list[InboxItem] = []
        seen_ids: set[str] = set()
        seen_tokens: set[str] = set()
        page_token = ""

        for page_index in range(self._max_pages):
            arguments = dict(base_arguments)
            if page_token:
                arguments["page_token"] = page_token
            call_id = (
                f"{self.name}-fetch-emails-{int(now_utc.timestamp())}"
                if page_index == 0
                else f"{self.name}-fetch-emails-{int(now_utc.timestamp())}-p{page_index + 1}"
            )

            try:
                response = self._connector.call_readonly(
                    GMAIL_FETCH_EMAILS_TOOL,
                    arguments,
                    call_id,
                )
            except Exception as exc:
                err_msg = f"{type(exc).__name__}: {exc}"
                if page_index > 0:
                    self.last_poll_truncated = True
                    return inbox_items, err_msg
                return [], err_msg

            error = extract_connector_error(response)
            if error is not None:
                if page_index > 0:
                    self.last_poll_truncated = True
                    return inbox_items, error
                return [], error

            data = response.get("response", {}).get("data", {})
            raw_messages = data.get("messages", []) if isinstance(data, dict) else []
            if not isinstance(raw_messages, list):
                err_msg = "INVALID_RESPONSE: messages is not a list"
                if page_index > 0:
                    self.last_poll_truncated = True
                    return inbox_items, err_msg
                return [], err_msg

            for raw in raw_messages:
                if not isinstance(raw, dict):
                    continue
                message_id = str(raw.get("messageId") or raw.get("id") or "").strip()
                if not message_id or message_id in seen_ids:
                    continue
                if len(inbox_items) >= effective_cap:
                    self.last_poll_truncated = True
                    break

                seen_ids.add(message_id)
                item = self._normalize_raw_message(raw)
                if item is not None:
                    inbox_items.append(item)

            if self.last_poll_truncated:
                break

            raw_next_token = (
                (data.get("nextPageToken") or data.get("next_page_token"))
                if isinstance(data, dict)
                else None
            )
            next_token = raw_next_token.strip() if isinstance(raw_next_token, str) else ""
            if not next_token or next_token in seen_tokens:
                break
            if len(inbox_items) >= effective_cap or page_index + 1 >= self._max_pages:
                self.last_poll_truncated = True
                break

            seen_tokens.add(next_token)
            page_token = next_token

        return inbox_items, None

    def refetch_items(self, item_ids: list[str]) -> RefetchResult:
        """Refetch vanished Gmail message IDs with format='metadata' under the read-only allowlist."""
        cleaned_ids: list[str] = []
        seen: set[str] = set()
        for raw_id in item_ids:
            if not isinstance(raw_id, str):
                continue
            item_id = raw_id.strip()
            if item_id and item_id not in seen:
                seen.add(item_id)
                cleaned_ids.append(item_id)
        if not cleaned_ids:
            return RefetchResult()

        denied = enforce_readonly_allowlist(GMAIL_FETCH_MESSAGE_TOOL)
        if denied is not None:
            return RefetchResult(
                failed_ids=list(cleaned_ids),
                error=extract_connector_error(denied),
            )

        now_ts = int(self._clock.now_utc().astimezone(UTC).timestamp())
        items: list[InboxItem] = []
        deleted_ids: list[str] = []
        failed_ids: list[str] = []
        last_error: str | None = None

        for idx, item_id in enumerate(cleaned_ids):
            call_id = f"{self.name}-fetch-message-{now_ts}-{idx}"
            try:
                response = self._connector.call_readonly(
                    GMAIL_FETCH_MESSAGE_TOOL,
                    {
                        "user_id": self._user_id,
                        "message_id": item_id,
                        "format": "metadata",
                    },
                    call_id,
                )
            except Exception as exc:
                if is_not_found_connector_error(exc):
                    deleted_ids.append(item_id)
                else:
                    failed_ids.append(item_id)
                    last_error = f"{type(exc).__name__}: {exc}"
                continue

            error = extract_connector_error(response)
            if error is not None:
                if is_not_found_connector_error(response):
                    deleted_ids.append(item_id)
                else:
                    failed_ids.append(item_id)
                    last_error = error
                continue

            raw_msg = _extract_single_message(response)
            item = self._normalize_raw_message(raw_msg) if raw_msg is not None else None
            if item is None:
                failed_ids.append(item_id)
                last_error = "INVALID_RESPONSE: missing message payload"
                continue
            items.append(item)

        return RefetchResult(
            items=items,
            deleted_ids=deleted_ids,
            failed_ids=failed_ids,
            error=last_error,
        )
