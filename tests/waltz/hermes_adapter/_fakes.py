"""Offline unit tests for waltz.hermes_adapter and root plugin entrypoint."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from waltz.kernel.models import InboxItem, compute_snapshot_hash


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now_utc(self) -> datetime:
        return self.current

    def advance(self, **kwargs: Any) -> None:
        self.current = self.current + timedelta(**kwargs)


@dataclass
class StubLLMResponse:
    parsed: dict[str, Any] | None = None
    text: str = ""


class StubLLM:
    def __init__(
        self,
        response: StubLLMResponse | None = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.response = response or StubLLMResponse(
            parsed={
                "should_notify": True,
                "urgency": "normal",
                "reason": "context_switch",
                "brief_hint": "Important update",
            }
        )
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def complete_structured(
        self,
        *,
        instructions: str,
        input: Sequence[dict[str, Any]],
        json_schema: dict[str, Any] | None = None,
        json_mode: bool = False,
        schema_name: str | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        purpose: str | None = None,
    ) -> StubLLMResponse:
        self.calls.append(
            {
                "instructions": instructions,
                "input": list(input),
                "json_schema": json_schema,
                "json_mode": json_mode,
                "schema_name": schema_name,
                "max_tokens": max_tokens,
                "timeout": timeout,
                "purpose": purpose,
            }
        )
        if self.error is not None:
            raise self.error
        return self.response


@dataclass
class StubPluginState:
    data_dir: Path


class StubPluginContext:
    def __init__(
        self,
        data_dir: Path,
        *,
        config: dict[str, Any] | None = None,
        llm: StubLLM | None = None,
        allow_gateway_injection: bool = True,
        inject_error: Exception | None = None,
        session_cwd_value: str | Path | None = None,
    ) -> None:
        self.state = StubPluginState(data_dir=data_dir)
        self._config = dict(config or {})
        self.llm = llm or StubLLM()
        self.allow_gateway_injection = allow_gateway_injection
        self.inject_error = inject_error
        self.session_cwd_value = session_cwd_value
        self.tools: dict[str, dict[str, Any]] = {}
        self.skills: dict[str, dict[str, Any]] = {}
        self.unload_callbacks: list[Callable[[], None]] = []
        self.injected_messages: list[dict[str, Any]] = []
        self.spawned_tasks: list[asyncio.Task[Any]] = []

    def session_cwd(self) -> str | Path | None:
        return self.session_cwd_value

    def get_config(self, key: str, default: Any = None) -> Any:
        return self._config.get(key, default)

    def on_unload(self, callback: Callable[[], None]) -> None:
        self.unload_callbacks.append(callback)

    def spawn_task(self, coro: Any, *, name: str | None = None) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro, name=name)
        self.spawned_tasks.append(task)
        return task

    def register_tool(
        self,
        name: str,
        toolset: str,
        schema: dict[str, Any],
        handler: Callable[..., str],
        *,
        description: str = "",
        emoji: str = "",
    ) -> None:
        self.tools[name] = {
            "name": name,
            "toolset": toolset,
            "schema": schema,
            "handler": handler,
            "description": description,
            "emoji": emoji,
        }

    def register_skill(
        self,
        name: str,
        path: Path,
        description: str = "",
        frontmatter: Mapping[str, Any] | None = None,
    ) -> None:
        self.skills[name] = {
            "name": name,
            "path": Path(path),
            "description": description,
            "frontmatter": frontmatter,
        }

    def inject_message(
        self,
        content: str,
        role: str = "user",
        *,
        session_key: str | None = None,
        origin: Mapping[str, Any] | None = None,
    ) -> bool:
        self.injected_messages.append(
            {
                "content": content,
                "role": role,
                "session_key": session_key,
                "origin": origin,
            }
        )
        if self.inject_error is not None:
            raise self.inject_error
        return self.allow_gateway_injection

    def trigger_unload(self) -> None:
        for cb in list(self.unload_callbacks):
            cb()


class FakeSource:
    def __init__(self, name: str, items: list[InboxItem] | None = None) -> None:
        self.name = name
        self.items: list[InboxItem] = list(items or [])

    def poll(self) -> tuple[list[InboxItem], str | None]:
        return list(self.items), None


def _make_item(source: str, item_id: str, title: str) -> InboxItem:
    return InboxItem(
        source=source,
        item_id=item_id,
        kind="event",
        snapshot_hash=compute_snapshot_hash({"id": item_id, "title": title}),
        metadata={"title": title},
    )
