"""Unit tests for waltz.hermes_adapter.profile_scope."""

from __future__ import annotations

import asyncio
import builtins
import contextlib
import contextvars
import os
import sys
import tempfile
import threading
import types
import unittest
from collections.abc import Iterator, Mapping, MutableMapping
from pathlib import Path
from typing import Any
from unittest import mock

from waltz.hermes_adapter import (
    bind_profile_scope,
    build_subprocess_env,
    resolve_cli_profile_args,
    resolve_hermes_home,
)
from waltz.hermes_adapter.profile_scope import _is_process_home


def _real_hermes_available() -> bool:
    try:
        import agent.runtime_scope  # noqa: F401
        import agent.secret_scope  # noqa: F401
        import hermes_cli.secret_snapshot  # noqa: F401
        import hermes_constants  # noqa: F401
        import hermes_yaml  # noqa: F401
        import tui_gateway.launch_profile_policy  # noqa: F401
    except ImportError:
        return False
    return True


class FakeHermesRuntime:
    """Faithful in-memory harness mimicking Hermes home, secret_scope, and launch policy."""

    def __init__(
        self,
        *,
        process_home: Path,
        profile_secrets: dict[Path, dict[str, str]],
        launch_only_env: dict[str, str] | None = None,
        process_multiplex: bool = False,
        default_root: Path | None = None,
    ) -> None:
        self.process_home = Path(process_home)
        self.default_root = Path(default_root) if default_root is not None else self.process_home
        self.profile_secrets: dict[str, dict[str, str]] = {
            self._key(home): dict(values) for home, values in profile_secrets.items()
        }
        self.launch_only_env: dict[str, str] = dict(launch_only_env or {})
        self.process_multiplex = process_multiplex

        self._home_override: contextvars.ContextVar[str | None] = contextvars.ContextVar(
            "fake_hermes_home_override", default=None
        )
        self._runtime_scope_agent: contextvars.ContextVar[str | None] = contextvars.ContextVar(
            "fake_runtime_scope_agent", default=None
        )
        self._multiplex_ctx: contextvars.ContextVar[bool] = contextvars.ContextVar(
            "fake_multiplex_ctx", default=False
        )
        self._secret_scope: contextvars.ContextVar[Mapping[str, str] | None] = (
            contextvars.ContextVar("fake_secret_scope", default=None)
        )
        self._secret_scope_home: contextvars.ContextVar[str | None] = contextvars.ContextVar(
            "fake_secret_scope_home", default=None
        )
        self._launch_body_resolver: contextvars.ContextVar[Any] = contextvars.ContextVar(
            "fake_launch_body_resolver", default=None
        )

        self.events: list[str] = []
        self.build_calls: list[Path] = []
        self.owner_scope_calls: list[Path] = []
        self.launch_body_enters: int = 0
        self.legacy_switches: list[str] = []
        self.apply_env_observed_homes: list[Path] = []

        self.fail_build_secret_scope: Exception | None = None
        self.fail_owner_secret_scope: Exception | None = None
        self.bad_scope_return: Any = None
        self.tamper_subprocess_hermes_home: str | None = None
        self.tamper_subprocess_home: str | None = None
        self.tamper_subprocess_real_home: str | None = None
        self.tamper_subprocess_tmpdir: str | None = None

    @staticmethod
    def _key(path: Path | str) -> str:
        return os.path.normcase(str(Path(path).expanduser().resolve(strict=False)))

    def get_routing_process_hermes_home(self) -> Path:
        return self.process_home

    def get_default_hermes_root(self) -> Path:
        return self.default_root

    def profile_layout_root(self, env_path: Path) -> Path:
        candidate = Path(os.path.normpath(str(env_path))) if ".." in env_path.parts else env_path
        return candidate.parent.parent if candidate.parent.name == "profiles" else env_path

    def hermes_home_key(self, path: str | Path | None = None) -> str:
        candidate = Path(path) if path is not None else self.get_hermes_home()
        return self._key(candidate)

    def get_hermes_home(self) -> Path:
        override = self._home_override.get()
        if override:
            return Path(override)
        return self.process_home

    def current_runtime_scope_agent(self) -> str | None:
        return self._runtime_scope_agent.get()

    def _legacy_switch(
        self,
        target_home: Path | str | None,
        *,
        secrets: Mapping[str, str] | None = None,
    ) -> tuple[str, tuple[Any, ...]] | None:
        """Model Hermes's agent.runtime_scope.legacy_switch when a runtime scope is open."""
        current_agent = self._runtime_scope_agent.get()
        if current_agent is None:
            return None
        target = Path(target_home) if target_home is not None else self.process_home
        if self._key(current_agent) == self._key(target):
            return None
        self.legacy_switches.append(str(target))
        self.events.append(f"legacy_switch:{target}")
        is_proc = self._key(target) == self._key(self.process_home)
        bound_secrets = (
            secrets
            if secrets is not None
            else (
                self.owner_secret_scope(target)
                if is_proc
                else self.build_profile_secret_scope(target)
            )
        )
        stamp = None if is_proc else str(target)
        t_agent = self._runtime_scope_agent.set(str(target))
        t_home = self._home_override.set(str(target))
        t_scope = self._secret_scope.set(bound_secrets)
        t_scope_home = self._secret_scope_home.set(stamp)
        return ("legacy_switch", (t_agent, t_home, t_scope, t_scope_home))

    def _reset_legacy_switch(self, tokens: tuple[Any, ...]) -> None:
        t_agent, t_home, t_scope, t_scope_home = tokens
        self._secret_scope_home.reset(t_scope_home)
        self._secret_scope.reset(t_scope)
        self._home_override.reset(t_home)
        self._runtime_scope_agent.reset(t_agent)

    @contextlib.contextmanager
    def runtime_scope(
        self,
        home: Path | str,
        *,
        secrets: Mapping[str, str] | None = None,
        stamp_home: bool | None = None,
    ) -> Iterator[None]:
        """Simulate an already-open Hermes agent.runtime_scope.bind_profile_scope block."""
        target = Path(home)
        is_proc = self._key(target) == self._key(self.process_home)
        resolved_secrets = (
            secrets
            if secrets is not None
            else (
                self.owner_secret_scope(target)
                if is_proc
                else self.build_profile_secret_scope(target)
            )
        )
        resolved_stamp = (not is_proc) if stamp_home is None else stamp_home
        t_agent = self._runtime_scope_agent.set(str(target))
        t_home = self._home_override.set(str(target))
        t_scope = self._secret_scope.set(resolved_secrets)
        t_scope_home = self._secret_scope_home.set(str(target) if resolved_stamp else None)
        try:
            yield
        finally:
            self._secret_scope_home.reset(t_scope_home)
            self._secret_scope.reset(t_scope)
            self._home_override.reset(t_home)
            self._runtime_scope_agent.reset(t_agent)

    def set_hermes_home_override(self, path: str | Path | None) -> Any:
        self.events.append(f"set_home:{path}")
        switched = self._legacy_switch(path)
        if switched is not None:
            return switched
        return ("home_only", self._home_override.set(None if path is None else str(path)))

    def reset_hermes_home_override(self, token: Any) -> None:
        self.events.append("reset_home")
        kind, inner = token
        if kind == "legacy_switch":
            self._reset_legacy_switch(inner)
        else:
            self._home_override.reset(inner)

    def is_multiplex_active(self) -> bool:
        return bool(self.process_multiplex or self._multiplex_ctx.get())

    def set_multiplex_context(self, active: bool) -> contextvars.Token[bool]:
        self.events.append(f"set_multiplex:{active}")
        return self._multiplex_ctx.set(bool(active))

    def reset_multiplex_context(self, token: contextvars.Token[bool]) -> None:
        self.events.append("reset_multiplex")
        self._multiplex_ctx.reset(token)

    def current_secret_scope(self) -> Mapping[str, str] | None:
        return self._secret_scope.get()

    def current_secret_scope_home(self) -> str | None:
        return self._secret_scope_home.get()

    def set_secret_scope(
        self,
        secrets: Mapping[str, str] | None,
        *,
        profile_home: str | None = None,
    ) -> Any:
        self.events.append(f"set_secret_scope:{profile_home}")
        if self._runtime_scope_agent.get() is not None:
            if secrets is None:
                raise RuntimeError("ScopeSwitchRefused: cannot clear secrets in bound scope")
            switched = self._legacy_switch(
                profile_home or str(self.process_home),
                secrets=secrets,
            )
            if switched is not None:
                return switched
        t_scope = self._secret_scope.set(secrets)
        t_home = self._secret_scope_home.set(str(profile_home) if profile_home else None)
        return ("secret_only", (t_scope, t_home))

    def reset_secret_scope(self, token: Any) -> None:
        self.events.append("reset_secret_scope")
        kind, inner = token
        if kind == "legacy_switch":
            self._reset_legacy_switch(inner)
        else:
            t_scope, t_home = inner
            self._secret_scope_home.reset(t_home)
            self._secret_scope.reset(t_scope)

    def build_profile_secret_scope(self, hermes_home: Path) -> dict[str, str]:
        self.build_calls.append(Path(hermes_home))
        if self.fail_build_secret_scope is not None:
            raise self.fail_build_secret_scope
        if self.bad_scope_return is not None:
            return self.bad_scope_return
        return dict(self.profile_secrets.get(self._key(hermes_home), {}))

    def owner_secret_scope(self, home: str | Path) -> dict[str, str]:
        self.owner_scope_calls.append(Path(home))
        if self.fail_owner_secret_scope is not None:
            raise self.fail_owner_secret_scope
        if self.bad_scope_return is not None:
            return self.bad_scope_return
        key = self._key(home)
        if key == self._key(self.process_home):
            merged = dict(self.launch_only_env)
            merged.update(self.profile_secrets.get(key, {}))
            return merged
        return dict(self.profile_secrets.get(key, {}))

    @contextlib.contextmanager
    def launch_body(self) -> Iterator[None]:
        self.launch_body_enters += 1
        self.events.append("enter_launch_body")
        token = self._launch_body_resolver.set(lambda: self.owner_secret_scope(self.process_home))
        try:
            yield
        finally:
            self.events.append("exit_launch_body")
            self._launch_body_resolver.reset(token)

    def serves_routed_profile(self) -> bool:
        if self.is_multiplex_active():
            return True
        scope = self._secret_scope.get()
        scope_home = self._secret_scope_home.get()
        if (
            scope is not None
            and scope_home
            and self._key(scope_home) != self._key(self.process_home)
        ):
            return True
        override = self._home_override.get()
        return bool(override and self._key(override) != self._key(self.process_home))

    def get_secret(self, name: str, default: str | None = None) -> str | None:
        scope = self._secret_scope.get()
        if scope is not None:
            val = scope.get(name)
            if val is not None:
                return val
            if self.serves_routed_profile():
                return default
            return self.launch_only_env.get(name, os.environ.get(name, default))
        if self.is_multiplex_active():
            resolver = self._launch_body_resolver.get()
            if resolver is not None:
                return resolver().get(name, default)
            raise RuntimeError(f"UnscopedSecretError: {name}")
        return self.launch_only_env.get(name, os.environ.get(name, default))

    def apply_subprocess_home_env(self, env: MutableMapping[str, str]) -> None:
        self.apply_env_observed_homes.append(self.get_hermes_home())
        target = Path(env["HERMES_HOME"])
        scratch_path = target / "cache" / "scratch"
        scratch_path.mkdir(parents=True, exist_ok=True)
        scratch = str(scratch_path)
        # Mirror real hermes_constants.get_real_home: prefers env over os.environ.
        real_home = (
            env.get("HERMES_REAL_HOME")
            or env.get("HOME")
            or os.environ.get("HERMES_REAL_HOME")
            or os.environ.get("HOME")
            or str(self.default_root.parent)
        )
        isolated_home = target / "home"
        default_child_home = str(isolated_home) if isolated_home.is_dir() else real_home
        env["HERMES_REAL_HOME"] = (
            self.tamper_subprocess_real_home
            if self.tamper_subprocess_real_home is not None
            else real_home
        )
        env["HOME"] = (
            self.tamper_subprocess_home
            if self.tamper_subprocess_home is not None
            else default_child_home
        )
        effective_scratch = (
            self.tamper_subprocess_tmpdir if self.tamper_subprocess_tmpdir is not None else scratch
        )
        env["TMPDIR"] = effective_scratch
        env["TMP"] = effective_scratch
        env["TEMP"] = effective_scratch
        env["HERMES_SCRATCH_DIR"] = effective_scratch
        if self.tamper_subprocess_hermes_home is not None:
            env["HERMES_HOME"] = self.tamper_subprocess_hermes_home

    def profile_name_for_home(self, path: str | Path | None) -> str | None:
        if path is None or not str(path).strip():
            return None
        candidate = Path(path).expanduser().resolve(strict=False)
        root = self.default_root.expanduser().resolve(strict=False)
        if candidate == root:
            return "default"
        if candidate.parent == root / "profiles" and not candidate.name.startswith("."):
            return candidate.name
        return None

    def build_modules(self, *, include_launch_policy: bool = True) -> dict[str, Any]:
        hc = types.ModuleType("hermes_constants")
        hc.get_hermes_home = self.get_hermes_home  # type: ignore[attr-defined]
        hc.get_routing_process_hermes_home = self.get_routing_process_hermes_home  # type: ignore[attr-defined]
        hc.get_default_hermes_root = self.get_default_hermes_root  # type: ignore[attr-defined]
        hc.profile_layout_root = self.profile_layout_root  # type: ignore[attr-defined]
        hc.hermes_home_key = self.hermes_home_key  # type: ignore[attr-defined]
        hc.set_hermes_home_override = self.set_hermes_home_override  # type: ignore[attr-defined]
        hc.reset_hermes_home_override = self.reset_hermes_home_override  # type: ignore[attr-defined]
        hc.apply_subprocess_home_env = self.apply_subprocess_home_env  # type: ignore[attr-defined]
        hc.profile_name_for_home = self.profile_name_for_home  # type: ignore[attr-defined]

        agent_pkg = types.ModuleType("agent")
        ss = types.ModuleType("agent.secret_scope")
        ss.is_multiplex_active = self.is_multiplex_active  # type: ignore[attr-defined]
        ss.set_multiplex_context = self.set_multiplex_context  # type: ignore[attr-defined]
        ss.reset_multiplex_context = self.reset_multiplex_context  # type: ignore[attr-defined]
        ss.current_secret_scope = self.current_secret_scope  # type: ignore[attr-defined]
        ss.current_secret_scope_home = self.current_secret_scope_home  # type: ignore[attr-defined]
        ss.set_secret_scope = self.set_secret_scope  # type: ignore[attr-defined]
        ss.reset_secret_scope = self.reset_secret_scope  # type: ignore[attr-defined]
        ss.build_profile_secret_scope = self.build_profile_secret_scope  # type: ignore[attr-defined]
        ss.get_secret = self.get_secret  # type: ignore[attr-defined]
        agent_pkg.secret_scope = ss  # type: ignore[attr-defined]

        modules: dict[str, Any] = {
            "hermes_constants": hc,
            "agent": agent_pkg,
            "agent.secret_scope": ss,
        }
        if include_launch_policy:
            tg_pkg = types.ModuleType("tui_gateway")
            lpp = types.ModuleType("tui_gateway.launch_profile_policy")
            lpp.launch_body = self.launch_body  # type: ignore[attr-defined]
            lpp.owner_secret_scope = self.owner_secret_scope  # type: ignore[attr-defined]
            tg_pkg.launch_profile_policy = lpp  # type: ignore[attr-defined]
            modules["tui_gateway"] = tg_pkg
            modules["tui_gateway.launch_profile_policy"] = lpp
        else:
            modules["tui_gateway"] = None
            modules["tui_gateway.launch_profile_policy"] = None
        return modules


class ProfileScopeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home_a = self.root / ".hermes"
        self.home_b = self.home_a / "profiles" / "work"
        self.home_custom = self.root / "standalone-custom"
        self.home_a.mkdir(parents=True)
        self.home_b.mkdir(parents=True)
        self.home_custom.mkdir(parents=True)

        self.runtime = FakeHermesRuntime(
            process_home=self.home_a,
            default_root=self.home_a,
            profile_secrets={
                self.home_a: {"SHARED_TOKEN": "token-a", "A_FILE_SECRET": "a-file"},
                self.home_b: {"SHARED_TOKEN": "token-b", "B_ONLY_SECRET": "b-only"},
            },
            launch_only_env={
                "LAUNCH_ONLY_SENTINEL": "launch-a-env",
                "LAUNCH_ONLY_TOKEN": "launch-a-token",
                "HERMES_MODEL_API_KEY": "hermes-model-key",
                "OPENAI_API_KEY": "openai-key",
            },
            process_multiplex=False,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    @contextlib.contextmanager
    def _patched_hermes(
        self,
        runtime: FakeHermesRuntime | None = None,
        *,
        include_launch_policy: bool = True,
    ) -> Iterator[FakeHermesRuntime]:
        rt = runtime or self.runtime
        with mock.patch.dict(
            sys.modules, rt.build_modules(include_launch_policy=include_launch_policy)
        ):
            yield rt

    def test_resolve_hermes_home_prefers_explicit_then_hermes_then_standalone_fallback(
        self,
    ) -> None:
        with self._patched_hermes() as rt:
            self.assertEqual(resolve_hermes_home(self.home_b), self.home_b)
            self.assertEqual(resolve_hermes_home(str(self.home_b)), self.home_b)
            self.assertEqual(resolve_hermes_home("   "), self.home_a)
            self.assertEqual(resolve_hermes_home(None), self.home_a)

            token = rt.set_hermes_home_override(str(self.home_b))
            try:
                self.assertEqual(resolve_hermes_home(), self.home_b)
            finally:
                rt.reset_hermes_home_override(token)

        # Standalone mode without Hermes falls back to HERMES_HOME then ~/.hermes.
        with (
            mock.patch.dict(sys.modules, {"hermes_constants": None}),
            mock.patch.dict(os.environ, {"HERMES_HOME": str(self.home_custom)}, clear=False),
        ):
            self.assertEqual(resolve_hermes_home(), self.home_custom)

        with (
            mock.patch.dict(sys.modules, {"hermes_constants": None}),
            mock.patch.dict(os.environ, {"HERMES_HOME": ""}, clear=False),
        ):
            self.assertEqual(resolve_hermes_home(), Path.home() / ".hermes")

    def test_resolve_hermes_home_never_swallows_installed_resolver_errors(self) -> None:
        broken_hc = types.ModuleType("hermes_constants")

        def _boom() -> Path:
            raise RuntimeError("resolver boom")

        broken_hc.get_hermes_home = _boom  # type: ignore[attr-defined]
        with (
            mock.patch.dict(sys.modules, {"hermes_constants": broken_hc}),
            mock.patch.dict(os.environ, {"HERMES_HOME": str(self.home_a)}, clear=False),
            self.assertRaisesRegex(RuntimeError, "resolver boom"),
        ):
            resolve_hermes_home()

        # Even an ImportError raised inside get_hermes_home() must not fall back.
        def _import_boom() -> Path:
            raise ImportError("internal import failure")

        broken_hc.get_hermes_home = _import_boom  # type: ignore[attr-defined]
        with (
            mock.patch.dict(sys.modules, {"hermes_constants": broken_hc}),
            self.assertRaisesRegex(ImportError, "internal import failure"),
        ):
            resolve_hermes_home()

    def test_nested_foreign_launch_foreign(self) -> None:
        """B -> A -> B verifies both home and credential lookup at every depth, including exceptions."""
        for process_multiplex in (False, True):
            with self.subTest(process_multiplex=process_multiplex):
                rt = FakeHermesRuntime(
                    process_home=self.home_a,
                    default_root=self.home_a,
                    profile_secrets={
                        self.home_a: {"SHARED_TOKEN": "token-a", "A_FILE_SECRET": "a-file"},
                        self.home_b: {"SHARED_TOKEN": "token-b", "B_ONLY_SECRET": "b-only"},
                    },
                    launch_only_env={
                        "LAUNCH_ONLY_SENTINEL": "launch-a-env",
                        "LAUNCH_ONLY_TOKEN": "launch-a-token",
                        "HERMES_MODEL_API_KEY": "hermes-model-key",
                        "OPENAI_API_KEY": "openai-key",
                    },
                    process_multiplex=process_multiplex,
                )
                with self._patched_hermes(rt):
                    with bind_profile_scope(self.home_b):
                        self.assertEqual(rt.get_hermes_home(), self.home_b)
                        self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                        self.assertEqual(rt.get_secret("B_ONLY_SECRET"), "b-only")
                        self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))
                        self.assertIsNone(rt.get_secret("A_FILE_SECRET"))

                        with bind_profile_scope(self.home_a):
                            self.assertEqual(rt.get_hermes_home(), self.home_a)
                            self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-a")
                            self.assertEqual(rt.get_secret("A_FILE_SECRET"), "a-file")
                            self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")
                            self.assertIsNone(rt.get_secret("B_ONLY_SECRET"))

                        # Recovered outer B after normal exit from A.
                        self.assertEqual(rt.get_hermes_home(), self.home_b)
                        self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                        self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))

                        # Exception inside A must still recover outer B cleanly.
                        with (
                            self.assertRaisesRegex(ValueError, "inner A failure"),
                            bind_profile_scope(self.home_a),
                        ):
                            self.assertEqual(rt.get_hermes_home(), self.home_a)
                            self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")
                            raise ValueError("inner A failure")

                        self.assertEqual(rt.get_hermes_home(), self.home_b)
                        self.assertEqual(rt.current_secret_scope_home(), str(self.home_b))
                        self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                        self.assertEqual(rt.get_secret("B_ONLY_SECRET"), "b-only")
                        self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))

                    self.assertEqual(rt.get_hermes_home(), self.home_a)
                    self.assertIsNone(rt.current_secret_scope())
                    self.assertIsNone(rt.current_secret_scope_home())

    def test_nested_launch_foreign_launch(self) -> None:
        """A -> B -> A verifies home and credentials at every depth."""
        with self._patched_hermes() as rt, bind_profile_scope(self.home_a):
            self.assertEqual(rt.get_hermes_home(), self.home_a)
            self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")
            self.assertEqual(rt.launch_body_enters, 1)

            with bind_profile_scope(self.home_b):
                self.assertEqual(rt.get_hermes_home(), self.home_b)
                self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))

                with bind_profile_scope(self.home_a):
                    self.assertEqual(rt.get_hermes_home(), self.home_a)
                    self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-a")
                    self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")
                    self.assertIsNone(rt.get_secret("B_ONLY_SECRET"))

                self.assertEqual(rt.get_hermes_home(), self.home_b)
                self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))

            self.assertEqual(rt.get_hermes_home(), self.home_a)
            self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")

    def test_implicit_foreign_override_with_multiplex_off(self) -> None:
        with self._patched_hermes() as rt:
            self.assertFalse(rt.is_multiplex_active())
            override_token = rt.set_hermes_home_override(str(self.home_b))
            try:
                self.assertIsNone(rt.current_secret_scope())
                with bind_profile_scope():
                    self.assertEqual(rt.get_hermes_home(), self.home_b)
                    self.assertEqual(rt.current_secret_scope_home(), str(self.home_b))
                    self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                    self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))
                    self.assertIsNone(rt.get_secret("A_FILE_SECRET"))
                self.assertIsNone(rt.current_secret_scope())
            finally:
                rt.reset_hermes_home_override(override_token)

    def test_missing_key_in_b_and_empty_scope_preserved_without_mutation(self) -> None:
        with self._patched_hermes() as rt:
            caller_empty: dict[str, str] = {}
            secret_token = rt.set_secret_scope(caller_empty, profile_home=str(self.home_b))
            try:
                with bind_profile_scope(self.home_b):
                    self.assertIs(rt.current_secret_scope(), caller_empty)
                    self.assertEqual(rt.build_calls, [])
                    self.assertIsNone(rt.get_secret("SHARED_TOKEN"))
                    self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL", "fallback"), "fallback")

                    # Switching to A must not mutate caller_empty.
                    with bind_profile_scope(self.home_a):
                        self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")
                    self.assertIs(rt.current_secret_scope(), caller_empty)
                self.assertEqual(caller_empty, {})
            finally:
                rt.reset_secret_scope(secret_token)

            # Unstamped empty mapping belongs to the process home A.
            launch_empty: dict[str, str] = {}
            launch_token = rt.set_secret_scope(launch_empty, profile_home=None)
            try:
                with bind_profile_scope(self.home_a):
                    self.assertIs(rt.current_secret_scope(), launch_empty)
                    self.assertEqual(rt.owner_scope_calls, [self.home_a])  # only from B->A above
                with bind_profile_scope(self.home_b):
                    self.assertIsNot(rt.current_secret_scope(), launch_empty)
                    self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                self.assertEqual(launch_empty, {})
            finally:
                rt.reset_secret_scope(launch_token)

    def test_fail_closed_on_failing_scope_builder_unwinds_partial_bindings(self) -> None:
        with self._patched_hermes() as rt:
            rt.fail_build_secret_scope = RuntimeError("corrupt B .env")
            body_ran = False
            with (
                self.assertRaisesRegex(RuntimeError, "corrupt B .env"),
                bind_profile_scope(self.home_b, multiplex=True),
            ):
                body_ran = True

            self.assertFalse(body_ran)
            self.assertEqual(rt.get_hermes_home(), self.home_a)
            self.assertFalse(rt.is_multiplex_active())
            self.assertIsNone(rt.current_secret_scope())
            self.assertEqual(
                rt.events,
                [
                    f"set_home:{self.home_b}",
                    "set_multiplex:True",
                    "reset_multiplex",
                    "reset_home",
                ],
            )

    def test_fail_closed_on_non_mapping_scope_builder(self) -> None:
        with self._patched_hermes() as rt:
            rt.bad_scope_return = "not-a-mapping"
            body_ran = False
            with (
                self.assertRaisesRegex(RuntimeError, "instead of a credential mapping"),
                bind_profile_scope(self.home_b),
            ):
                body_ran = True
            self.assertFalse(body_ran)
            self.assertEqual(rt.get_hermes_home(), self.home_a)
            self.assertIsNone(rt.current_secret_scope())

    def test_fail_closed_when_launch_policy_unavailable(self) -> None:
        with self._patched_hermes(include_launch_policy=False) as rt:
            # Foreign profile B does not require launch_profile_policy.
            with bind_profile_scope(self.home_b):
                self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                # Transitioning B -> A MUST fail closed rather than inherit B's mapping.
                body_ran = False
                with (
                    self.assertRaisesRegex(RuntimeError, "owner_secret_scope"),
                    bind_profile_scope(self.home_a),
                ):
                    body_ran = True
                self.assertFalse(body_ran)
                # Outer B must remain intact after failed inner A entry.
                self.assertEqual(rt.get_hermes_home(), self.home_b)
                self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")

            # Standalone A entry without launch_body also fails closed.
            with (
                self.assertRaisesRegex(RuntimeError, "launch_body"),
                bind_profile_scope(self.home_a),
            ):
                pass

    def test_fail_closed_on_missing_binding_api_or_partial_install(self) -> None:
        modules = self.runtime.build_modules()
        delattr(modules["agent.secret_scope"], "set_secret_scope")
        body_ran = False
        with (
            mock.patch.dict(sys.modules, modules),
            self.assertRaisesRegex(RuntimeError, "set_secret_scope"),
            bind_profile_scope(self.home_b),
        ):
            body_ran = True
        self.assertFalse(body_ran)
        self.assertEqual(self.runtime.events, [])

        # Partial Hermes install: hermes_constants present, agent.secret_scope missing.
        with (
            mock.patch.dict(
                sys.modules,
                {
                    "hermes_constants": modules["hermes_constants"],
                    "agent": None,
                    "agent.secret_scope": None,
                },
            ),
            self.assertRaisesRegex(RuntimeError, "agent.secret_scope"),
            bind_profile_scope(self.home_b),
        ):
            pass

        # Reverse partial install: agent.secret_scope present, hermes_constants missing.
        with (
            mock.patch.dict(
                sys.modules,
                {
                    "hermes_constants": None,
                    "agent": modules["agent"],
                    "agent.secret_scope": modules["agent.secret_scope"],
                },
            ),
            self.assertRaisesRegex(RuntimeError, "hermes_constants"),
            bind_profile_scope(self.home_b),
        ):
            pass

        # Standalone mode: BOTH absent -> yields cleanly as a no-op.
        ran = False
        with (
            mock.patch.dict(
                sys.modules,
                {"hermes_constants": None, "agent": None, "agent.secret_scope": None},
            ),
            bind_profile_scope(self.home_b),
        ):
            ran = True
        self.assertTrue(ran)

    def test_multiplex_flag_on_fresh_thread_preserves_process_policy(self) -> None:
        with self._patched_hermes() as rt:
            results: dict[str, Any] = {}

            def _worker() -> None:
                results["before"] = rt.is_multiplex_active()
                with bind_profile_scope(self.home_a, multiplex=True):
                    results["inside_mux"] = rt.is_multiplex_active()
                    results["inside_secret"] = rt.get_secret("LAUNCH_ONLY_SENTINEL")
                    results["inside_scope_home"] = rt.current_secret_scope_home()
                results["after"] = rt.is_multiplex_active()

            t = threading.Thread(target=_worker)
            t.start()
            t.join(timeout=5.0)
            self.assertFalse(t.is_alive())
            self.assertEqual(
                results,
                {
                    "before": False,
                    "inside_mux": True,
                    "inside_secret": "launch-a-env",
                    "inside_scope_home": str(self.home_a),
                    "after": False,
                },
            )

        # Active process multiplexing must never be disabled by multiplex=False.
        rt_mux = FakeHermesRuntime(
            process_home=self.home_a,
            default_root=self.home_a,
            profile_secrets={self.home_a: {"SHARED_TOKEN": "token-a"}},
            launch_only_env={
                "LAUNCH_ONLY_SENTINEL": "launch-a-env",
                "LAUNCH_ONLY_TOKEN": "launch-a-token",
                "HERMES_MODEL_API_KEY": "hermes-model-key",
                "OPENAI_API_KEY": "openai-key",
            },
            process_multiplex=True,
        )
        with self._patched_hermes(rt_mux):
            with bind_profile_scope(self.home_a, multiplex=False):
                self.assertTrue(rt_mux.is_multiplex_active())
                self.assertEqual(rt_mux.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")
            self.assertTrue(rt_mux.is_multiplex_active())
            self.assertFalse(any(ev.startswith("set_multiplex:") for ev in rt_mux.events))

    def test_overlapping_threads_barrier_isolation_and_no_environ_mutation(self) -> None:
        """[SEC-AC-004] Profile scope isolates overlapping threads without mutating os.environ."""
        with (
            self._patched_hermes() as rt,
            mock.patch.dict(
                os.environ,
                {"HERMES_HOME": str(self.home_a), "WALTZ_SENTINEL": "parent-env"},
                clear=False,
            ),
        ):
            env_before = dict(os.environ)
            barrier = threading.Barrier(2, timeout=5.0)
            observed: dict[str, dict[str, Any]] = {}
            errors: list[BaseException] = []

            def _run_owner(label: str, owner: Path) -> None:
                try:
                    with bind_profile_scope(owner, multiplex=True):
                        barrier.wait()
                        observed[label] = {
                            "home": rt.get_hermes_home(),
                            "scope_home": rt.current_secret_scope_home(),
                            "shared": rt.get_secret("SHARED_TOKEN"),
                            "launch_only": rt.get_secret("LAUNCH_ONLY_SENTINEL"),
                            "b_only": rt.get_secret("B_ONLY_SECRET"),
                            "env_during": dict(os.environ),
                        }
                        barrier.wait()
                except BaseException as exc:  # pragma: no cover - surfaced below
                    errors.append(exc)

            t_a = threading.Thread(target=_run_owner, args=("A", self.home_a))
            t_b = threading.Thread(target=_run_owner, args=("B", self.home_b))
            t_a.start()
            t_b.start()
            t_a.join(timeout=5.0)
            t_b.join(timeout=5.0)

            self.assertEqual(errors, [])
            self.assertEqual(dict(os.environ), env_before)
            self.assertEqual(observed["A"]["home"], self.home_a)
            self.assertEqual(observed["A"]["shared"], "token-a")
            self.assertEqual(observed["A"]["launch_only"], "launch-a-env")
            self.assertIsNone(observed["A"]["b_only"])
            self.assertEqual(observed["A"]["env_during"], env_before)

            self.assertEqual(observed["B"]["home"], self.home_b)
            self.assertEqual(observed["B"]["shared"], "token-b")
            self.assertIsNone(observed["B"]["launch_only"])
            self.assertEqual(observed["B"]["b_only"], "b-only")
            self.assertEqual(observed["B"]["env_during"], env_before)

    def test_overlapping_async_tasks_isolation(self) -> None:
        with self._patched_hermes() as rt:
            observed: dict[str, tuple[Path, str | None, str | None]] = {}

            async def _exercise() -> None:
                both_entered = asyncio.Event()
                entered_count = 0

                async def _task(label: str, owner: Path) -> None:
                    nonlocal entered_count
                    with bind_profile_scope(owner, multiplex=True):
                        entered_count += 1
                        if entered_count == 2:
                            both_entered.set()
                        await asyncio.wait_for(both_entered.wait(), timeout=5.0)
                        observed[label] = (
                            rt.get_hermes_home(),
                            rt.get_secret("SHARED_TOKEN"),
                            rt.get_secret("LAUNCH_ONLY_SENTINEL"),
                        )

                await asyncio.gather(_task("A", self.home_a), _task("B", self.home_b))

            asyncio.run(_exercise())
            self.assertEqual(observed["A"], (self.home_a, "token-a", "launch-a-env"))
            self.assertEqual(observed["B"], (self.home_b, "token-b", None))

    def test_symlink_canonical_home_identity(self) -> None:
        link_a = self.root / "link-to-a"
        link_b = self.root / "link-to-b"
        link_a.symlink_to(self.home_a)
        link_b.symlink_to(self.home_b)

        with self._patched_hermes() as rt:
            self.assertTrue(_is_process_home(link_a))
            self.assertFalse(_is_process_home(link_b))

            with bind_profile_scope(self.home_b):
                initial_calls = len(rt.build_calls)
                with bind_profile_scope(link_b):
                    # Canonical match reuses existing B scope without rebuilding.
                    self.assertEqual(len(rt.build_calls), initial_calls)
                    self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")

    def test_build_subprocess_env_allowlist_and_launch_credentials(self) -> None:
        ambient = {
            "PATH": "/usr/local/bin:/usr/bin",
            "LANG": "en_US.UTF-8",
            "LC_ALL": "C.UTF-8",
            "LC_CTYPE": "en_US.UTF-8",
            "TZ": "UTC",
            "TERM": "xterm-256color",
            "SSL_CERT_FILE": "/etc/ssl/cert.pem",
            "SSL_CERT_DIR": "/etc/ssl/certs",
            "HERMES_HOME": str(self.home_a),
            "HERMES_PROFILE": "work",
            "HERMES_SESSION_KEY": "sess-secret-a",
            "HERMES_GATEWAY_TOKEN": "gw-secret-a",
            "HERMES_PLUGIN_HOST": "1",
            "PYTHONPATH": "/tmp/injected",
            "PYTHONHOME": "/tmp/pyhome",
            "PYTHONSTARTUP": "/tmp/startup.py",
            "LAUNCH_ONLY_SENTINEL": "launch-a-env",
            "LAUNCH_ONLY_TOKEN": "launch-a-token",
            "HERMES_MODEL_API_KEY": "hermes-model-key",
            "OPENAI_API_KEY": "openai-key",
            "ARBITRARY_PROVIDER_SECRET": "top-secret-a",
        }
        with self._patched_hermes() as rt, mock.patch.dict(os.environ, ambient, clear=True):
            # Foreign profile B: allowlisted keys + B's HERMES_HOME + scratch/home, ZERO secrets.
            env_b = build_subprocess_env(
                self.home_b,
                launch_credential_names=(
                    "LAUNCH_ONLY_TOKEN",
                    "SHARED_TOKEN",
                    "HERMES_MODEL_API_KEY",
                    "OPENAI_API_KEY",
                ),
            )
            self.assertEqual(env_b["HERMES_HOME"], str(self.home_b))
            self.assertEqual(env_b["PATH"], "/usr/local/bin:/usr/bin")
            self.assertEqual(env_b["LANG"], "en_US.UTF-8")
            self.assertEqual(env_b["TZ"], "UTC")
            self.assertEqual(env_b["TMPDIR"], str(self.home_b / "cache" / "scratch"))
            self.assertTrue(env_b["HOME"])
            self.assertEqual(env_b["HOME"], env_b["HERMES_REAL_HOME"])
            self.assertNotEqual(Path(env_b["HOME"]).resolve(), self.home_a.resolve())
            self.assertEqual(rt.apply_env_observed_homes[-1], self.home_b)
            for forbidden in (
                "HERMES_PROFILE",
                "HERMES_SESSION_KEY",
                "HERMES_GATEWAY_TOKEN",
                "HERMES_PLUGIN_HOST",
                "PYTHONPATH",
                "PYTHONHOME",
                "PYTHONSTARTUP",
                "LAUNCH_ONLY_SENTINEL",
                "LAUNCH_ONLY_TOKEN",
                "HERMES_MODEL_API_KEY",
                "OPENAI_API_KEY",
                "ARBITRARY_PROVIDER_SECRET",
                "SHARED_TOKEN",
            ):
                self.assertNotIn(forbidden, env_b)

            # Launch profile A: forwards ONLY individually requested credential names.
            env_a = build_subprocess_env(
                self.home_a,
                launch_credential_names=(
                    "LAUNCH_ONLY_TOKEN",
                    "HERMES_MODEL_API_KEY",
                    "OPENAI_API_KEY",
                ),
            )
            self.assertEqual(env_a["HERMES_HOME"], str(self.home_a))
            self.assertEqual(env_a["LAUNCH_ONLY_TOKEN"], "launch-a-token")
            self.assertEqual(env_a["HERMES_MODEL_API_KEY"], "hermes-model-key")
            self.assertEqual(env_a["OPENAI_API_KEY"], "openai-key")
            self.assertNotIn("SHARED_TOKEN", env_a)
            self.assertNotIn("A_FILE_SECRET", env_a)
            self.assertNotIn("ARBITRARY_PROVIDER_SECRET", env_a)
            self.assertNotIn("HERMES_PROFILE", env_a)
            self.assertNotIn("PYTHONPATH", env_a)

            # Launch profile A called while nested inside B still gets A's requested credential
            # and restores B cleanly on return.
            with bind_profile_scope(self.home_b):
                env_a_from_b = build_subprocess_env(
                    self.home_a,
                    launch_credential_names=("LAUNCH_ONLY_TOKEN",),
                )
                self.assertEqual(env_a_from_b["LAUNCH_ONLY_TOKEN"], "launch-a-token")
                self.assertEqual(rt.get_hermes_home(), self.home_b)
                self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))

            # Tampered HERMES_HOME from apply_subprocess_home_env fails closed.
            rt.tamper_subprocess_hermes_home = str(self.home_a)
            with self.assertRaisesRegex(RuntimeError, "altered HERMES_HOME"):
                build_subprocess_env(self.home_b)
            rt.tamper_subprocess_hermes_home = None

            # Reserved control names cannot be forwarded as launch credentials.
            with self.assertRaises(ValueError):
                build_subprocess_env(self.home_a, launch_credential_names=("HERMES_PROFILE",))
            with self.assertRaises(ValueError):
                build_subprocess_env(self.home_a, launch_credential_names=("PYTHONPATH",))

            # An explicit empty scope stamped for A must be honored without reading os.environ.
            empty_a_token = rt.set_secret_scope({}, profile_home=str(self.home_a))
            try:
                env_a_empty = build_subprocess_env(
                    self.home_a,
                    launch_credential_names=("LAUNCH_ONLY_TOKEN",),
                )
                self.assertNotIn("LAUNCH_ONLY_TOKEN", env_a_empty)
            finally:
                rt.reset_secret_scope(empty_a_token)

            # Parent os.environ remains completely unchanged.
            self.assertEqual(dict(os.environ), ambient)

    def test_build_subprocess_env_standalone_and_windows_allowlist(self) -> None:
        win_ambient = {
            "PATH": "C:\\Windows\\System32",
            "SYSTEMROOT": "C:\\Windows",
            "COMSPEC": "C:\\Windows\\System32\\cmd.exe",
            "PATHEXT": ".COM;.EXE",
            "WINDIR": "C:\\Windows",
            "SECRET_KEY": "must-not-copy",
        }
        with (
            mock.patch.dict(
                sys.modules,
                {"hermes_constants": None, "agent": None, "agent.secret_scope": None},
            ),
            mock.patch.dict(os.environ, win_ambient, clear=True),
            mock.patch("waltz.hermes_adapter.profile_scope.os.name", "nt"),
        ):
            env = build_subprocess_env(self.home_b, launch_credential_names=("SECRET_KEY",))
            self.assertEqual(env["HERMES_HOME"], str(self.home_b))
            self.assertEqual(env["SYSTEMROOT"], "C:\\Windows")
            self.assertEqual(env["COMSPEC"], "C:\\Windows\\System32\\cmd.exe")
            self.assertEqual(env["PATHEXT"], ".COM;.EXE")
            self.assertEqual(env["WINDIR"], "C:\\Windows")
            self.assertNotIn("SECRET_KEY", env)

    def test_resolve_cli_profile_args(self) -> None:
        with self._patched_hermes():
            self.assertEqual(resolve_cli_profile_args(self.home_a), ["-p", "default"])
            self.assertEqual(resolve_cli_profile_args(self.home_b), ["-p", "work"])
            # Custom root home: layout_root == owner_home, so sticky active_profile
            # would hijack bare HERMES_HOME unless ['-p', 'default'] is passed.
            (self.home_a / "active_profile").write_text("work\n", encoding="utf-8")
            (self.home_custom / "active_profile").write_text("work\n", encoding="utf-8")
            self.assertEqual(resolve_cli_profile_args(self.home_custom), ["-p", "default"])

            # Path under <root>/profiles/<.hidden>: profile_name_for_home returns None
            # but profile_layout_root(p) != p, so Hermes CLI trusts bare HERMES_HOME.
            hidden_profile = self.home_custom / "profiles" / ".hidden"
            hidden_profile.mkdir(parents=True)
            self.assertEqual(resolve_cli_profile_args(hidden_profile), [])

        # Missing profile_name_for_home when hermes_constants IS installed must fail closed.
        hc_missing_name = types.ModuleType("hermes_constants")
        hc_missing_name.profile_layout_root = self.runtime.profile_layout_root  # type: ignore[attr-defined]
        with (
            mock.patch.dict(sys.modules, {"hermes_constants": hc_missing_name}),
            self.assertRaisesRegex(RuntimeError, "profile_name_for_home"),
        ):
            resolve_cli_profile_args(self.home_custom)

        # Missing profile_layout_root when profile_name_for_home returns None must fail closed.
        hc_missing_layout = types.ModuleType("hermes_constants")
        hc_missing_layout.profile_name_for_home = lambda _p: None  # type: ignore[attr-defined]
        with (
            mock.patch.dict(sys.modules, {"hermes_constants": hc_missing_layout}),
            self.assertRaisesRegex(RuntimeError, "profile_layout_root"),
        ):
            resolve_cli_profile_args(self.home_custom)

        # Standalone mode without Hermes returns [].
        with mock.patch.dict(sys.modules, {"hermes_constants": None}):
            self.assertEqual(resolve_cli_profile_args(self.home_a), [])
            self.assertEqual(resolve_cli_profile_args(self.home_custom), [])

        with self.assertRaises(ValueError):
            resolve_cli_profile_args("   ")

    def test_non_missing_import_errors_never_fall_back_to_standalone(self) -> None:
        """Plain ImportError and transitive ModuleNotFoundError must propagate everywhere."""
        real_import = builtins.__import__

        def _make_failing_import(target: str, exc: BaseException):
            def _failing_import(
                name: str,
                globals: Mapping[str, object] | None = None,
                locals: Mapping[str, object] | None = None,
                fromlist: tuple[str, ...] = (),
                level: int = 0,
            ) -> Any:
                if name == target:
                    raise exc
                return real_import(name, globals, locals, fromlist, level)

            return _failing_import

        hermes_errors: list[tuple[str, BaseException]] = [
            ("plain_import_error", ImportError("broken hermes_constants init")),
            (
                "import_error_matching_name",
                ImportError("cannot import symbol", name="hermes_constants"),
            ),
            (
                "transitive_module_not_found",
                ModuleNotFoundError("No module named 'yaml'", name="yaml"),
            ),
            ("nameless_module_not_found", ModuleNotFoundError("unexpected import failure")),
        ]
        for label, exc in hermes_errors:
            with (
                self.subTest(module="hermes_constants", case=label),
                mock.patch.dict(sys.modules, {}, clear=False),
                mock.patch.dict(os.environ, {"HERMES_HOME": str(self.home_a)}, clear=False),
            ):
                sys.modules.pop("hermes_constants", None)
                with mock.patch.object(
                    builtins,
                    "__import__",
                    side_effect=_make_failing_import("hermes_constants", exc),
                ):
                    with self.assertRaises(type(exc)):
                        resolve_hermes_home()

                    with self.assertRaises(type(exc)):
                        resolve_cli_profile_args(self.home_a)

                    body_ran = False
                    with (
                        self.assertRaises(type(exc)),
                        bind_profile_scope(self.home_b),
                    ):
                        body_ran = True
                    self.assertFalse(body_ran)

        secret_scope_errors: list[tuple[str, BaseException]] = [
            ("plain_import_error", ImportError("circular import in secret_scope")),
            (
                "transitive_module_not_found",
                ModuleNotFoundError("No module named 'hermes_cli'", name="hermes_cli"),
            ),
            ("nameless_module_not_found", ModuleNotFoundError("missing secret dep")),
        ]
        for label, exc in secret_scope_errors:
            with (
                self.subTest(module="agent.secret_scope", case=label),
                mock.patch.dict(
                    sys.modules,
                    {"hermes_constants": self.runtime.build_modules()["hermes_constants"]},
                ),
            ):
                sys.modules.pop("agent", None)
                sys.modules.pop("agent.secret_scope", None)
                with mock.patch.object(
                    builtins,
                    "__import__",
                    side_effect=_make_failing_import("agent.secret_scope", exc),
                ):
                    body_ran = False
                    with (
                        self.assertRaises(type(exc)),
                        bind_profile_scope(self.home_b),
                    ):
                        body_ran = True
                    self.assertFalse(body_ran)

    def test_build_subprocess_env_blocks_parent_home_and_scratch_symlink_leakage(self) -> None:
        # 1. Parent HOME / HERMES_REAL_HOME pointing at profile A (or A/home) must never leak to B.
        home_a_isolated = self.home_a / "home"
        home_a_isolated.mkdir(parents=True)
        for poisoned_home in (self.home_a, home_a_isolated):
            with (
                self.subTest(poisoned_home=str(poisoned_home)),
                self._patched_hermes(),
                mock.patch.dict(
                    os.environ,
                    {
                        "PATH": "/usr/bin",
                        "HOME": str(poisoned_home),
                        "HERMES_REAL_HOME": str(poisoned_home),
                        "HERMES_HOME": str(self.home_a),
                    },
                    clear=True,
                ),
            ):
                env_b = build_subprocess_env(self.home_b)
                for key in ("HOME", "HERMES_REAL_HOME"):
                    resolved = Path(env_b[key]).resolve(strict=False)
                    self.assertFalse(
                        resolved == self.home_a.resolve()
                        or self.home_a.resolve() in resolved.parents
                        and resolved != self.home_b.resolve()
                        and self.home_b.resolve() not in resolved.parents,
                        f"{key}={env_b[key]!r} leaked profile A's home",
                    )

        # 2. When pwd is unavailable and Path.home() points inside profile A, fall back to owner_home.
        with (
            self._patched_hermes(),
            mock.patch.dict(sys.modules, {"pwd": None}),
            mock.patch("waltz.hermes_adapter.profile_scope.Path.home", return_value=self.home_a),
            mock.patch.dict(
                os.environ,
                {"PATH": "/usr/bin", "HOME": str(self.home_a), "HERMES_HOME": str(self.home_a)},
                clear=True,
            ),
        ):
            env_b_isolated = build_subprocess_env(self.home_b)
            self.assertEqual(env_b_isolated["HOME"], str(self.home_b))
            self.assertEqual(env_b_isolated["HERMES_REAL_HOME"], str(self.home_b))

        # 3. Symlink at B's scratch dir pointing into A raises RuntimeError BEFORE creating A's dir.
        home_b_sym = self.home_a / "profiles" / "sym-scratch"
        home_b_sym.mkdir(parents=True)
        escaped_target = self.home_a / "escaped-scratch-dir"
        self.assertFalse(escaped_target.exists())
        (home_b_sym / "cache").mkdir(parents=True, exist_ok=True)
        (home_b_sym / "cache" / "scratch").symlink_to(escaped_target)
        with self._patched_hermes() as rt:
            calls_before = len(rt.apply_env_observed_homes)
            with self.assertRaisesRegex(RuntimeError, "symlinked scratch path"):
                build_subprocess_env(home_b_sym)
            self.assertEqual(len(rt.apply_env_observed_homes), calls_before)
            self.assertFalse(escaped_target.exists())

        # 4. Symlink at B's cache dir pointing into A also fails closed before apply.
        home_b_cache_sym = self.home_a / "profiles" / "sym-cache"
        home_b_cache_sym.mkdir(parents=True)
        escaped_cache = self.home_a / "escaped-cache"
        (home_b_cache_sym / "cache").symlink_to(escaped_cache)
        with self._patched_hermes() as rt:
            calls_before = len(rt.apply_env_observed_homes)
            with self.assertRaisesRegex(RuntimeError, "symlinked scratch path"):
                build_subprocess_env(home_b_cache_sym)
            self.assertEqual(len(rt.apply_env_observed_homes), calls_before)
            self.assertFalse(escaped_cache.exists())

        # 5. Post-apply validation rejects temp/scratch or HOME/HERMES_REAL_HOME escapes.
        with self._patched_hermes() as rt:
            rt.tamper_subprocess_tmpdir = str(self.home_a / "cache" / "scratch")
            with self.assertRaisesRegex(RuntimeError, "outside owner home"):
                build_subprocess_env(self.home_b)
            rt.tamper_subprocess_tmpdir = None

            rt.tamper_subprocess_home = str(self.home_a)
            with self.assertRaisesRegex(RuntimeError, "outside trusted OS home .* or owner home"):
                build_subprocess_env(self.home_b)
            rt.tamper_subprocess_home = None

            rt.tamper_subprocess_real_home = str(self.home_a / "home")
            with self.assertRaisesRegex(RuntimeError, "outside trusted OS home .* or owner home"):
                build_subprocess_env(self.home_b)
            rt.tamper_subprocess_real_home = None

        # 6. Symlink at <owner_home>/home pointing to an arbitrary external directory outside
        #    known Hermes roots must be rejected with RuntimeError.
        home_b_ext_home = self.home_a / "profiles" / "ext-home-sym"
        home_b_ext_home.mkdir(parents=True)
        external_dir = self.root / "arbitrary-external-home"
        external_dir.mkdir(parents=True)
        (home_b_ext_home / "home").symlink_to(external_dir)
        with (
            self._patched_hermes(),
            self.assertRaisesRegex(RuntimeError, "outside trusted OS home .* or owner home"),
        ):
            build_subprocess_env(home_b_ext_home)

        # 7. owner_home containing shell/env expansion syntax ($VAR, or %VAR% on Windows) is
        #    rejected BEFORE any directory creation or apply_subprocess_home_env call.
        with self._patched_hermes() as rt:
            calls_before = len(rt.apply_env_observed_homes)
            bad_dollar_home = self.root / "$UNEXPANDED_PROFILE_HOME"
            with self.assertRaisesRegex(ValueError, "environment expansion syntax"):
                build_subprocess_env(bad_dollar_home)
            self.assertEqual(len(rt.apply_env_observed_homes), calls_before)
            self.assertFalse(bad_dollar_home.exists())

        with (
            self._patched_hermes() as rt,
            mock.patch("waltz.hermes_adapter.profile_scope.os.name", "nt"),
        ):
            calls_before = len(rt.apply_env_observed_homes)
            bad_percent_home = self.root / "%UNEXPANDED_PROFILE_HOME%"
            with self.assertRaisesRegex(ValueError, "environment expansion syntax"):
                build_subprocess_env(bad_percent_home)
            self.assertEqual(len(rt.apply_env_observed_homes), calls_before)
            self.assertFalse(bad_percent_home.exists())

    def test_build_subprocess_env_blocks_reserved_control_launch_credentials(self) -> None:
        blocked_names = (
            "_HERMES_GATEWAY",
            "_HERMES_MODEL_API_KEY",
            "NODE_OPTIONS",
            "HERMES_SESSION_KEY",
            "HERMES_PLUGIN_HOST",
            "HERMES_GATEWAY_TOKEN",
            "HERMES_HOME",
            "HERMES_PROFILE",
            "HERMES_REAL_HOME",
            "HERMES_SCRATCH_DIR",
            "hermes_session_key",
            "GATEWAY_TOKEN",
            "gateway_status_report_url",
            "PYTHONUSERBASE",
            "PYTHONPATH",
            "pythonhome",
            "LD_PRELOAD",
            "ld_library_path",
            "DYLD_INSERT_LIBRARIES",
            "BASH_ENV",
            "BASH_FUNC_evil%%",
            "ENV",
            "env",
            "SSH_AUTH_SOCK",
            "XDG_CONFIG_HOME",
            "UV_PYTHON",
            "PIP_INDEX_URL",
            "VIRTUAL_ENV",
            "VIRTUAL_ENV_PROMPT",
            "HOME",
            "PATH",
            "TMPDIR",
            "TMP",
            "TEMP",
            "SHELL",
            "USER",
            "LOGNAME",
            "PWD",
        )
        non_credential_names = (
            "LAUNCH_ONLY_SENTINEL",
            "RUBYOPT",
            "JAVA_TOOL_OPTIONS",
            "openai_api_key",
        )
        with self._patched_hermes():
            for blocked in blocked_names:
                with (
                    self.subTest(blocked=blocked),
                    self.assertRaisesRegex(ValueError, "reserved environment variable"),
                ):
                    build_subprocess_env(self.home_a, launch_credential_names=(blocked,))

            for non_cred in non_credential_names:
                with (
                    self.subTest(non_cred=non_cred),
                    self.assertRaisesRegex(ValueError, "non-credential environment variable"),
                ):
                    build_subprocess_env(self.home_a, launch_credential_names=(non_cred,))

    def test_nested_scopes_under_active_runtime_scope_legacy_switch(self) -> None:
        """Model Hermes's real legacy_switch when an outer runtime scope is already bound."""
        with self._patched_hermes() as rt:
            # Direction 1: active runtime scope B -> A -> B (including exception recovery
            # and partial-setup failure after legacy_switch).
            with rt.runtime_scope(self.home_b):
                self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_b))
                self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))

                with bind_profile_scope(self.home_a):
                    self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_a))
                    self.assertEqual(rt.get_hermes_home(), self.home_a)
                    self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-a")
                    self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")
                    self.assertIsNone(rt.get_secret("B_ONLY_SECRET"))

                    with bind_profile_scope(self.home_b):
                        self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_b))
                        self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                        self.assertEqual(rt.get_secret("B_ONLY_SECRET"), "b-only")
                        self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))

                    self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_a))
                    self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")

                self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_b))
                self.assertEqual(rt.get_hermes_home(), self.home_b)
                self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))

                # Exception inside inner A unwinds legacy_switch back to B.
                with (
                    self.assertRaisesRegex(RuntimeError, "boom in A"),
                    bind_profile_scope(self.home_a),
                ):
                    self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_a))
                    raise RuntimeError("boom in A")
                self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_b))
                self.assertEqual(rt.get_hermes_home(), self.home_b)
                self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")

                # Failing owner_secret_scope after legacy_switch unwinds cleanly back to B.
                rt.fail_owner_secret_scope = RuntimeError("launch policy failed")
                try:
                    with (
                        self.assertRaisesRegex(RuntimeError, "launch policy failed"),
                        bind_profile_scope(self.home_a),
                    ):
                        pass
                finally:
                    rt.fail_owner_secret_scope = None
                self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_b))
                self.assertEqual(rt.get_hermes_home(), self.home_b)
                self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")

            self.assertIsNone(rt.current_runtime_scope_agent())
            self.assertGreaterEqual(len(rt.legacy_switches), 3)

            # Direction 2: active unstamped runtime scope A -> B -> A + task-local multiplex.
            with rt.runtime_scope(self.home_a, stamp_home=False):
                self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_a))
                self.assertIsNone(rt.current_secret_scope_home())
                self.assertFalse(rt.is_multiplex_active())

                with bind_profile_scope(self.home_b, multiplex=True):
                    self.assertTrue(rt.is_multiplex_active())
                    self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_b))
                    self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")
                    self.assertIsNone(rt.get_secret("LAUNCH_ONLY_SENTINEL"))

                    with bind_profile_scope(self.home_a):
                        self.assertTrue(rt.is_multiplex_active())
                        self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_a))
                        self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-a")
                        self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")

                    self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_b))
                    self.assertEqual(rt.get_secret("SHARED_TOKEN"), "token-b")

                self.assertFalse(rt.is_multiplex_active())
                self.assertEqual(rt.current_runtime_scope_agent(), str(self.home_a))
                self.assertIsNone(rt.current_secret_scope_home())
                self.assertEqual(rt.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")


@unittest.skipUnless(_real_hermes_available(), "Hermes core modules are not installed")
class RealHermesProfileScopeTestCase(unittest.TestCase):
    """Integration checks exercising profile_scope against real installed Hermes modules."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home_a = self.root / ".hermes"
        self.home_b = self.home_a / "profiles" / "work"
        self.home_custom = self.root / "standalone-custom"
        self.home_a.mkdir(parents=True)
        self.home_b.mkdir(parents=True)
        self.home_custom.mkdir(parents=True)

        (self.home_a / ".env").write_text(
            "SHARED_TOKEN=real-a\nA_FILE_SECRET=real-a-file\n",
            encoding="utf-8",
        )
        (self.home_b / ".env").write_text(
            "SHARED_TOKEN=real-b\nB_ONLY_SECRET=real-b-only\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_real_hermes_bind_subprocess_and_cli_args(self) -> None:
        import agent.secret_scope as secret_scope
        import hermes_constants

        prior_pin = (
            hermes_constants.get_routing_process_hermes_home()
            if hermes_constants.process_hermes_home_is_pinned()
            else None
        )
        hermes_constants.pin_process_hermes_home(self.home_a)
        try:
            with (
                mock.patch.dict(
                    os.environ,
                    {
                        "HERMES_HOME": str(self.home_a),
                        "HOME": str(self.home_a),
                        "HERMES_REAL_HOME": str(self.home_a),
                        "LAUNCH_ONLY_SENTINEL": "real-launch-a",
                        "LAUNCH_ONLY_TOKEN": "real-launch-token-a",
                    },
                    clear=False,
                ),
                mock.patch.object(hermes_constants, "prune_scratch_dir_if_due", return_value=False),
            ):
                # 1. Nested bind_profile_scope (B -> A -> B) against real Hermes modules.
                with bind_profile_scope(self.home_b):
                    self.assertEqual(hermes_constants.get_hermes_home(), self.home_b)
                    self.assertEqual(secret_scope.get_secret("SHARED_TOKEN"), "real-b")
                    self.assertEqual(secret_scope.get_secret("B_ONLY_SECRET"), "real-b-only")
                    self.assertIsNone(secret_scope.get_secret("LAUNCH_ONLY_SENTINEL"))

                    with bind_profile_scope(self.home_a):
                        self.assertEqual(hermes_constants.get_hermes_home(), self.home_a)
                        self.assertEqual(secret_scope.get_secret("SHARED_TOKEN"), "real-a")
                        self.assertEqual(secret_scope.get_secret("A_FILE_SECRET"), "real-a-file")
                        self.assertEqual(
                            secret_scope.get_secret("LAUNCH_ONLY_SENTINEL"), "real-launch-a"
                        )
                        self.assertIsNone(secret_scope.get_secret("B_ONLY_SECRET"))

                    self.assertEqual(hermes_constants.get_hermes_home(), self.home_b)
                    self.assertEqual(secret_scope.get_secret("SHARED_TOKEN"), "real-b")
                    self.assertIsNone(secret_scope.get_secret("LAUNCH_ONLY_SENTINEL"))

                # 2. build_subprocess_env isolates HOME, HERMES_REAL_HOME, and scratch dirs.
                env_b = build_subprocess_env(
                    self.home_b,
                    launch_credential_names=("LAUNCH_ONLY_TOKEN",),
                )
                self.assertEqual(env_b["HERMES_HOME"], str(self.home_b))
                self.assertNotIn("LAUNCH_ONLY_TOKEN", env_b)
                self.assertNotEqual(Path(env_b["HOME"]).resolve(), self.home_a.resolve())
                self.assertNotEqual(
                    Path(env_b["HERMES_REAL_HOME"]).resolve(), self.home_a.resolve()
                )
                self.assertEqual(
                    Path(env_b["TMPDIR"]).resolve(),
                    (self.home_b / "cache" / "scratch").resolve(),
                )

                # Symlink at B's scratch dir pointing into A must fail before Hermes touches A.
                sym_home = self.home_a / "profiles" / "real-sym"
                sym_home.mkdir(parents=True)
                escaped = self.home_a / "real-escaped-scratch"
                (sym_home / "cache").mkdir(parents=True)
                (sym_home / "cache" / "scratch").symlink_to(escaped)
                with self.assertRaisesRegex(RuntimeError, "symlinked scratch path"):
                    build_subprocess_env(sym_home)
                self.assertFalse(escaped.exists())

                env_a = build_subprocess_env(
                    self.home_a,
                    launch_credential_names=("LAUNCH_ONLY_TOKEN",),
                )
                self.assertEqual(env_a["HERMES_HOME"], str(self.home_a))
                self.assertEqual(env_a["LAUNCH_ONLY_TOKEN"], "real-launch-token-a")

                # 3. resolve_cli_profile_args against real hermes_constants (with sticky active_profile).
                (self.home_custom / "active_profile").write_text("work\n", encoding="utf-8")
                self.assertEqual(resolve_cli_profile_args(self.home_a), ["-p", "default"])
                self.assertEqual(resolve_cli_profile_args(self.home_b), ["-p", "work"])
                self.assertEqual(resolve_cli_profile_args(self.home_custom), ["-p", "default"])
        finally:
            hermes_constants.pin_process_hermes_home(prior_pin)

    def test_real_hermes_legacy_switch_nested_scopes(self) -> None:
        try:
            import agent.runtime_scope as runtime_scope
            import agent.secret_scope as secret_scope
            import hermes_constants
            import terminal_backends.terminal_scope  # noqa: F401
        except ImportError as exc:
            self.skipTest(f"Full Hermes runtime_scope dependencies are not installed: {exc}")

        prior_pin = (
            hermes_constants.get_routing_process_hermes_home()
            if hermes_constants.process_hermes_home_is_pinned()
            else None
        )
        hermes_constants.pin_process_hermes_home(self.home_a)
        try:
            with mock.patch.dict(
                os.environ,
                {
                    "HERMES_HOME": str(self.home_a),
                    "HOME": str(self.home_a),
                    "HERMES_REAL_HOME": str(self.home_a),
                    "LAUNCH_ONLY_SENTINEL": "real-launch-a",
                },
                clear=False,
            ):
                # B -> A -> B under an active real Hermes runtime_scope (triggers legacy_switch).
                with runtime_scope.bind_profile_scope(self.home_b, hydrate_secrets=False):
                    self.assertEqual(hermes_constants.get_hermes_home(), self.home_b)
                    self.assertEqual(secret_scope.get_secret("SHARED_TOKEN"), "real-b")
                    with bind_profile_scope(self.home_a):
                        self.assertEqual(hermes_constants.get_hermes_home(), self.home_a)
                        self.assertEqual(secret_scope.get_secret("SHARED_TOKEN"), "real-a")
                        self.assertEqual(
                            secret_scope.get_secret("LAUNCH_ONLY_SENTINEL"), "real-launch-a"
                        )
                        self.assertIsNone(secret_scope.get_secret("B_ONLY_SECRET"))
                    self.assertEqual(hermes_constants.get_hermes_home(), self.home_b)
                    self.assertEqual(secret_scope.get_secret("SHARED_TOKEN"), "real-b")
                    self.assertIsNone(secret_scope.get_secret("LAUNCH_ONLY_SENTINEL"))

                    with (
                        self.assertRaisesRegex(ValueError, "real inner failure"),
                        bind_profile_scope(self.home_a),
                    ):
                        raise ValueError("real inner failure")
                    self.assertEqual(hermes_constants.get_hermes_home(), self.home_b)
                    self.assertEqual(secret_scope.get_secret("SHARED_TOKEN"), "real-b")

                # A -> B -> A under an active real Hermes runtime_scope + task-local multiplex.
                with runtime_scope.bind_profile_scope(self.home_a, hydrate_secrets=False):
                    self.assertEqual(hermes_constants.get_hermes_home(), self.home_a)
                    self.assertEqual(
                        secret_scope.get_secret("LAUNCH_ONLY_SENTINEL"), "real-launch-a"
                    )
                    with bind_profile_scope(self.home_b, multiplex=True):
                        self.assertTrue(secret_scope.is_multiplex_active())
                        self.assertEqual(hermes_constants.get_hermes_home(), self.home_b)
                        self.assertEqual(secret_scope.get_secret("SHARED_TOKEN"), "real-b")
                        self.assertIsNone(secret_scope.get_secret("LAUNCH_ONLY_SENTINEL"))
                        with bind_profile_scope(self.home_a):
                            self.assertEqual(hermes_constants.get_hermes_home(), self.home_a)
                            self.assertEqual(
                                secret_scope.get_secret("LAUNCH_ONLY_SENTINEL"),
                                "real-launch-a",
                            )
                    self.assertEqual(hermes_constants.get_hermes_home(), self.home_a)
                    self.assertEqual(
                        secret_scope.get_secret("LAUNCH_ONLY_SENTINEL"), "real-launch-a"
                    )
        finally:
            hermes_constants.pin_process_hermes_home(prior_pin)


if __name__ == "__main__":
    unittest.main()
