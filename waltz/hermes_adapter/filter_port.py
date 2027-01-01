"""Two-mode triage classifier (`light` via ctx.llm + Hermes memory, `full` via `hermes chat -q`)."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from waltz.hermes_adapter.profile_scope import (
    bind_profile_scope,
    build_subprocess_env,
    resolve_cli_profile_args,
    resolve_hermes_home,
)
from waltz.hermes_adapter.redaction import (
    sanitize_error_detail as _sanitize_error_detail,
)
from waltz.hermes_adapter.triage_prompts import (
    FULL_TRIAGE_PREAMBLE,
    TRIAGE_INSTRUCTIONS,
    TRIAGE_JSON_SCHEMA,
    build_full_triage_prompt,
    build_light_triage_prompt,
    load_hermes_memory_context,
)
from waltz.kernel.models import (
    DEFAULT_TRIAGE_MODE,
    InboxItem,
    TriageDecision,
    normalize_remind_before_map,
)
from waltz.kernel.store import WaltzStore, format_utc_timestamp

logger = logging.getLogger(__name__)

_FULL_TRIAGE_PREAMBLE = FULL_TRIAGE_PREAMBLE
_VALID_LIGHT_URGENCIES = frozenset({"high", "normal", "low"})
_VALID_FULL_URGENCIES = frozenset({"high", "medium", "normal", "low"})
_SESSION_CLEANUP_TIMEOUT_SEC = 15.0
WALTZ_FULL_TRIAGE_ACTIVE_ENV = "WALTZ_FULL_TRIAGE_ACTIVE"
# Standard inference provider API keys that may be injected via process env
# (e.g. systemd Environment=, Docker -e, op run) rather than .env.
# build_subprocess_env forwards these strictly for a verified launch/process home.
_FULL_TRIAGE_LAUNCH_CREDENTIAL_NAMES: tuple[str, ...] = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "XAI_API_KEY",
    "GROQ_API_KEY",
    "MISTRAL_API_KEY",
    "DEEPSEEK_API_KEY",
    "HERMES_MODEL_API_KEY",
    "NOUS_API_KEY",
    "ZAI_API_KEY",
    "MOONSHOT_API_KEY",
    "KIMI_API_KEY",
    "TOGETHER_API_KEY",
    "FIREWORKS_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "COHERE_API_KEY",
    "PERPLEXITY_API_KEY",
    "CEREBRAS_API_KEY",
)
_SESSION_ID_LINE_RE = re.compile(r"(?im)^\s*session_id:\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*$")
_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def _extract_session_id(stderr: str | bytes | None) -> str | None:
    """Extract the last valid `session_id: <id>` line from `hermes chat -Q` stderr."""
    if isinstance(stderr, bytes):
        text = stderr.decode("utf-8", errors="replace")
    elif isinstance(stderr, str):
        text = stderr
    else:
        return None
    if not text:
        return None
    matches = _SESSION_ID_LINE_RE.findall(text)
    if not matches:
        return None
    return matches[-1].strip() or None


def _extract_final_json_object(stdout: str) -> dict[str, Any] | None:
    """Extract the final valid JSON object from CLI stdout (raw, fenced, or with prefix lines)."""
    if not isinstance(stdout, str):
        return None
    stripped = stdout.strip()
    if not stripped:
        return None

    try:
        direct = json.loads(stripped)
        if isinstance(direct, dict):
            return direct
    except json.JSONDecodeError:
        pass

    fenced_blocks = _FENCED_JSON_RE.findall(stripped)
    for block in reversed(fenced_blocks):
        candidate = block.strip()
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed

    decoder = json.JSONDecoder()
    last_obj: dict[str, Any] | None = None
    idx = 0
    length = len(stripped)
    while idx < length:
        brace_pos = stripped.find("{", idx)
        if brace_pos == -1:
            break
        try:
            obj, end_pos = decoder.raw_decode(stripped, brace_pos)
        except json.JSONDecodeError:
            idx = brace_pos + 1
            continue
        if isinstance(obj, dict):
            last_obj = obj
        idx = max(end_pos, brace_pos + 1)

    return last_obj


@dataclass(frozen=True)
class _FullTriageInvocation:
    """Prepared command, isolated envs, and timeout for one full-mode triage subprocess."""

    cmd: list[str]
    cwd: str | None
    child_env: dict[str, str]
    triage_env: dict[str, str]
    profile_args: tuple[str, ...]
    effective_timeout: float


class HermesTriageFilter:
    """FilterPort supporting `light` (ctx.llm + Hermes memory) and `full` (`hermes chat -q`)."""

    def __init__(
        self,
        llm: Any = None,
        *,
        timeout: float = 30.0,
        max_tokens: int | None = None,
        hermes_home: Path | str | None = None,
        hermes_bin: str = "hermes",
        full_timeout_sec: float = 300.0,
        subprocess_runner: Callable[..., Any] | None = None,
        store: WaltzStore | None = None,
    ) -> None:
        self._llm = llm
        self._timeout = timeout
        self._max_tokens = max_tokens
        self._hermes_home: Path | None = Path(hermes_home) if hermes_home is not None else None
        self._hermes_bin = hermes_bin
        self._full_timeout_sec = full_timeout_sec
        self._subprocess_runner = subprocess_runner or subprocess.run
        self._store = store

    def triage(
        self,
        route_id: str,
        items: list[InboxItem],
        context_summary: str,
        *,
        triage_instructions: str = "",
        triage_mode: str = DEFAULT_TRIAGE_MODE,
        workspace_dir: str = "",
        triage_timeout_sec: int | float | None = None,
        model: str = "",
        provider: str = "",
    ) -> TriageDecision:
        """Classify changed Inbox items; raise RuntimeError on LLM, subprocess, or schema errors."""
        if not items:
            return TriageDecision(
                should_notify=False,
                urgency="low",
                reason="no_items",
                brief_hint="",
                selected_item_ids=(),
            )

        mode = (triage_mode or DEFAULT_TRIAGE_MODE).strip().lower()
        triage_token = f"{route_id}:{uuid.uuid4().hex[:16]}"
        trimmed_model = (model or "").strip()
        trimmed_provider = (provider or "").strip()
        owner_home = resolve_hermes_home(self._hermes_home)
        with bind_profile_scope(owner_home):
            if mode == "full":
                decision = self._triage_full(
                    route_id,
                    items,
                    context_summary,
                    owner_home=owner_home,
                    triage_token=triage_token,
                    triage_instructions=triage_instructions,
                    workspace_dir=workspace_dir,
                    triage_timeout_sec=triage_timeout_sec,
                    model=trimmed_model,
                    provider=trimmed_provider,
                )
            else:
                decision = self._triage_light(
                    route_id,
                    items,
                    context_summary,
                    owner_home=owner_home,
                    triage_token=triage_token,
                    triage_instructions=triage_instructions,
                    triage_timeout_sec=triage_timeout_sec,
                    model=trimmed_model,
                    provider=trimmed_provider,
                )

            if self._store is not None:
                stored = self._store.get_triage_result(triage_token)
                if stored is None:
                    raise RuntimeError(
                        f"triage decision missing from SQLite ledger for token {triage_token}"
                    )
                return stored
            return decision

    def _resolve_light_max_tokens(self, item_count: int) -> int:
        """Compute per-call Light-mode max_tokens, honoring any explicit integer override."""
        if self._max_tokens is not None:
            return self._max_tokens
        return min(2048, max(1024, 1024 + 64 * max(0, item_count - 1)))

    def _triage_light(
        self,
        route_id: str,
        items: list[InboxItem],
        context_summary: str,
        *,
        owner_home: Path | None = None,
        triage_token: str,
        triage_instructions: str = "",
        triage_timeout_sec: int | float | None = None,
        model: str = "",
        provider: str = "",
    ) -> TriageDecision:
        if self._llm is None:
            logger.warning("HermesTriageFilter light mode has no LLM client for route %s", route_id)
            raise RuntimeError("light mode has no LLM client")

        resolved_home = (
            owner_home if owner_home is not None else resolve_hermes_home(self._hermes_home)
        )
        memory_context = load_hermes_memory_context(resolved_home)
        user_content = self._build_prompt(
            route_id,
            items,
            context_summary,
            triage_instructions=triage_instructions,
            memory_context=memory_context,
        )
        llm_kwargs: dict[str, Any] = {
            "instructions": TRIAGE_INSTRUCTIONS,
            "input": [{"type": "text", "text": user_content}],
            "json_schema": TRIAGE_JSON_SCHEMA,
            "schema_name": "waltz_triage",
            "max_tokens": self._resolve_light_max_tokens(len(items)),
            "timeout": (
                float(triage_timeout_sec) if triage_timeout_sec is not None else self._timeout
            ),
            "purpose": "waltz_triage",
        }
        trimmed_model = (model or "").strip()
        trimmed_provider = (provider or "").strip()
        if trimmed_model:
            llm_kwargs["model"] = trimmed_model
        if trimmed_provider:
            llm_kwargs["provider"] = trimmed_provider
        try:
            response = self._llm.complete_structured(**llm_kwargs)
        except Exception as exc:
            detail = _sanitize_error_detail(f"LLM call failed ({type(exc).__name__}): {exc}")
            logger.warning("HermesTriageFilter LLM call failed for route %s: %s", route_id, detail)
            raise RuntimeError(detail) from exc

        data = self._extract_dict(response)
        if data is None:
            raw_text = getattr(response, "text", None)
            detail = _sanitize_error_detail(
                f"unparseable LLM output: {raw_text}"
                if isinstance(raw_text, str) and raw_text.strip()
                else "unparseable LLM output"
            )
            logger.warning("HermesTriageFilter received unparseable output for route %s", route_id)
            raise RuntimeError(detail)

        decision = self._validate_decision(data)
        if decision is None:
            detail = _sanitize_error_detail(
                f"invalid triage JSON schema: keys={sorted(data.keys())}"
            )
            logger.warning("HermesTriageFilter received invalid schema for route %s", route_id)
            raise RuntimeError(detail)

        if self._store is not None:
            now_iso = format_utc_timestamp(datetime.now(UTC))
            self._store.save_triage_result(triage_token, route_id, "light", decision, now_iso)
        return decision

    def _prepare_full_triage_invocation(
        self,
        prompt: str,
        *,
        owner_home: Path | None,
        workspace_dir: str,
        triage_timeout_sec: int | float | None,
        model: str,
        provider: str,
    ) -> _FullTriageInvocation:
        """Build command, clean cleanup env, and active-marked chat env for full-mode triage."""
        resolved_home = (
            owner_home if owner_home is not None else resolve_hermes_home(self._hermes_home)
        )
        child_env = build_subprocess_env(
            resolved_home,
            launch_credential_names=_FULL_TRIAGE_LAUNCH_CREDENTIAL_NAMES,
        )
        profile_args = tuple(resolve_cli_profile_args(resolved_home))
        effective_timeout = (
            float(triage_timeout_sec) if triage_timeout_sec is not None else self._full_timeout_sec
        )
        trimmed_workspace = (workspace_dir or "").strip()
        trimmed_model = (model or "").strip()
        trimmed_provider = (provider or "").strip()
        cmd = [self._hermes_bin, *profile_args, "chat", "--oneshot", "-Q"]
        if trimmed_workspace:
            cmd.extend(["--in", trimmed_workspace])
        if trimmed_model:
            cmd.extend(["--model", trimmed_model])
        if trimmed_provider:
            cmd.extend(["--provider", trimmed_provider])
        cmd.extend(["-q", prompt])
        cwd = trimmed_workspace if trimmed_workspace and Path(trimmed_workspace).is_dir() else None
        triage_env = dict(child_env)
        triage_env[WALTZ_FULL_TRIAGE_ACTIVE_ENV] = "1"
        return _FullTriageInvocation(
            cmd=cmd,
            cwd=cwd,
            child_env=child_env,
            triage_env=triage_env,
            profile_args=profile_args,
            effective_timeout=effective_timeout,
        )

    def _run_full_subprocess(
        self,
        route_id: str,
        cmd: list[str],
        *,
        cwd: str | None,
        triage_env: dict[str, str],
        effective_timeout: float,
        stderr_holder: list[str | bytes | None],
    ) -> Any:
        """Execute `hermes chat --oneshot -Q`, capturing stderr even on timeout or nonzero exit."""
        try:
            proc = self._subprocess_runner(
                cmd,
                capture_output=True,
                text=True,
                timeout=effective_timeout,
                check=False,
                cwd=cwd,
                env=triage_env,
            )
        except subprocess.TimeoutExpired as exc:
            stderr_holder[0] = getattr(exc, "stderr", None)
            detail = _sanitize_error_detail(f"hermes chat timed out after {effective_timeout}s")
            logger.warning(
                "HermesTriageFilter full mode timed out for route %s after %ss: %s",
                route_id,
                effective_timeout,
                exc,
            )
            raise RuntimeError(detail) from exc
        except Exception as exc:
            detail = _sanitize_error_detail(
                f"full mode subprocess failed ({type(exc).__name__}): {exc}"
            )
            logger.warning(
                "HermesTriageFilter full mode subprocess failed for route %s: %s",
                route_id,
                detail,
            )
            raise RuntimeError(detail) from exc

        captured_stderr = getattr(proc, "stderr", None)
        stderr_holder[0] = captured_stderr
        returncode = getattr(proc, "returncode", None)
        if returncode != 0:
            prefix = f"hermes chat exited with code {returncode}"
            raw_output = str(captured_stderr or "")
            if not raw_output.strip():
                raw_output = str(getattr(proc, "stdout", "") or "")
            detail_budget = max(20, 300 - len(prefix) - 2)
            stderr = _sanitize_error_detail(
                raw_output,
                max_chars=detail_budget,
                keep_tail=True,
            )
            detail = f"{prefix}: {stderr}" if stderr else prefix
            logger.warning(
                "HermesTriageFilter full mode exited with code %s for route %s: %s",
                returncode,
                route_id,
                stderr,
            )
            raise RuntimeError(detail)
        return proc

    def _resolve_full_triage_decision(
        self,
        route_id: str,
        triage_token: str,
        stdout: str,
    ) -> TriageDecision:
        """Resolve a full-mode decision from the SQLite ledger or fallback JSON stdout."""
        if self._store is not None:
            recorded = self._store.get_triage_result(triage_token)
            if recorded is not None:
                return recorded

        data = _extract_final_json_object(stdout)
        if data is None:
            detail = _sanitize_error_detail(
                f"unparseable full mode output: {stdout}"
                if stdout.strip()
                else "empty full mode output"
            )
            logger.warning(
                "HermesTriageFilter full mode received unparseable output for route %s",
                route_id,
            )
            raise RuntimeError(detail)

        decision = self._validate_full_decision(data)
        if decision is None:
            detail = _sanitize_error_detail(
                f"invalid full mode JSON schema: keys={sorted(data.keys())}"
            )
            logger.warning(
                "HermesTriageFilter full mode received invalid schema for route %s",
                route_id,
            )
            raise RuntimeError(detail)

        if self._store is not None:
            now_iso = format_utc_timestamp(datetime.now(UTC))
            self._store.save_triage_result(triage_token, route_id, "full", decision, now_iso)
        return decision

    def _triage_full(
        self,
        route_id: str,
        items: list[InboxItem],
        context_summary: str,
        *,
        owner_home: Path | None = None,
        triage_token: str,
        triage_instructions: str = "",
        workspace_dir: str = "",
        triage_timeout_sec: int | float | None = None,
        model: str = "",
        provider: str = "",
    ) -> TriageDecision:
        prompt = self._build_full_prompt(
            route_id,
            items,
            context_summary,
            triage_token=triage_token,
            triage_instructions=triage_instructions,
        )
        invocation = self._prepare_full_triage_invocation(
            prompt,
            owner_home=owner_home,
            workspace_dir=workspace_dir,
            triage_timeout_sec=triage_timeout_sec,
            model=model,
            provider=provider,
        )
        stderr_holder: list[str | bytes | None] = [None]
        chat_succeeded = False
        try:
            proc = self._run_full_subprocess(
                route_id,
                invocation.cmd,
                cwd=invocation.cwd,
                triage_env=invocation.triage_env,
                effective_timeout=invocation.effective_timeout,
                stderr_holder=stderr_holder,
            )
            chat_succeeded = True
            stdout = str(getattr(proc, "stdout", "") or "")
            return self._resolve_full_triage_decision(route_id, triage_token, stdout)
        finally:
            self._cleanup_ephemeral_session(
                route_id,
                stderr_holder[0],
                child_env=invocation.child_env,
                profile_args=invocation.profile_args,
                warn_if_missing_session_id=chat_succeeded,
            )

    def _cleanup_ephemeral_session(
        self,
        route_id: str,
        stderr: str | bytes | None,
        *,
        child_env: Mapping[str, str] | None = None,
        profile_args: Sequence[str] = (),
        warn_if_missing_session_id: bool = False,
    ) -> None:
        """Best-effort delete of the ephemeral `hermes chat --oneshot -Q` session."""
        session_id = _extract_session_id(stderr)
        if session_id is None:
            if warn_if_missing_session_id:
                logger.warning(
                    "HermesTriageFilter full mode completed for route %s without a parseable "
                    "`session_id:` line on stderr; ephemeral session cleanup skipped",
                    route_id,
                )
            return
        if child_env is None:
            owner_home = resolve_hermes_home(self._hermes_home)
            effective_env = build_subprocess_env(
                owner_home,
                launch_credential_names=_FULL_TRIAGE_LAUNCH_CREDENTIAL_NAMES,
            )
            effective_profile_args = (
                tuple(profile_args) if profile_args else tuple(resolve_cli_profile_args(owner_home))
            )
        else:
            effective_env = dict(child_env)
            effective_profile_args = tuple(profile_args)
        try:
            proc = self._subprocess_runner(
                [
                    self._hermes_bin,
                    *effective_profile_args,
                    "sessions",
                    "delete",
                    "--yes",
                    session_id,
                ],
                capture_output=True,
                text=True,
                timeout=_SESSION_CLEANUP_TIMEOUT_SEC,
                check=False,
                env=effective_env,
            )
        except Exception as exc:
            detail = _sanitize_error_detail(
                f"ephemeral session delete failed ({type(exc).__name__}): {exc}"
            )
            logger.warning(
                "HermesTriageFilter failed to delete ephemeral session %s for route %s: %s",
                session_id,
                route_id,
                detail,
            )
            return

        returncode = getattr(proc, "returncode", None)
        if returncode != 0:
            err_detail = _sanitize_error_detail(
                str(getattr(proc, "stderr", "") or ""),
                keep_tail=True,
            )
            if err_detail:
                logger.warning(
                    "HermesTriageFilter ephemeral session delete exited with code %s "
                    "for session %s (route %s): %s",
                    returncode,
                    session_id,
                    route_id,
                    err_detail,
                )
            else:
                logger.warning(
                    "HermesTriageFilter ephemeral session delete exited with code %s "
                    "for session %s (route %s)",
                    returncode,
                    session_id,
                    route_id,
                )

    @staticmethod
    def _build_prompt(
        route_id: str,
        items: list[InboxItem],
        context_summary: str,
        *,
        triage_instructions: str = "",
        memory_context: str = "",
    ) -> str:
        return build_light_triage_prompt(
            route_id,
            items,
            context_summary,
            triage_instructions=triage_instructions,
            memory_context=memory_context,
        )

    @staticmethod
    def _build_full_prompt(
        route_id: str,
        items: list[InboxItem],
        context_summary: str,
        *,
        triage_token: str = "",
        triage_instructions: str = "",
    ) -> str:
        return build_full_triage_prompt(
            route_id,
            items,
            context_summary,
            triage_token=triage_token,
            triage_instructions=triage_instructions,
        )

    @staticmethod
    def _extract_dict(response: Any) -> dict[str, Any] | None:
        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, dict):
            return parsed
        text = getattr(response, "text", None)
        if isinstance(text, str) and text.strip():
            try:
                loaded = json.loads(text)
            except json.JSONDecodeError:
                return None
            if isinstance(loaded, dict):
                return loaded
        return None

    @staticmethod
    def _validate_decision(data: dict[str, Any]) -> TriageDecision | None:
        should_notify = data.get("should_notify")
        urgency = data.get("urgency")
        reason = data.get("reason")
        brief_hint = data.get("brief_hint")

        if not isinstance(should_notify, bool):
            return None
        if not isinstance(urgency, str) or urgency not in _VALID_LIGHT_URGENCIES:
            return None
        if not isinstance(reason, str) or not isinstance(brief_hint, str):
            return None

        return TriageDecision(
            should_notify=should_notify,
            urgency=urgency,
            reason=reason,
            brief_hint=brief_hint,
            remind_before=normalize_remind_before_map(data.get("remind_before")),
        )

    @staticmethod
    def _validate_full_decision(data: dict[str, Any]) -> TriageDecision | None:
        raw_notify = data["notify"] if "notify" in data else data.get("should_notify")
        urgency = data.get("urgency")
        reason = data.get("reason")
        raw_selected = data.get("selected_item_ids", [])
        brief_hint = data.get("brief_hint", "")

        if not isinstance(raw_notify, bool):
            return None
        if not isinstance(urgency, str) or urgency not in _VALID_FULL_URGENCIES:
            return None
        if not isinstance(reason, str):
            return None
        if not isinstance(brief_hint, str):
            return None
        if not isinstance(raw_selected, list) or not all(
            isinstance(item_id, str) for item_id in raw_selected
        ):
            return None

        return TriageDecision(
            should_notify=raw_notify,
            urgency=urgency,
            reason=reason,
            brief_hint=brief_hint,
            selected_item_ids=tuple(raw_selected),
            remind_before=normalize_remind_before_map(data.get("remind_before")),
        )
