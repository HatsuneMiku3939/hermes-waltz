"""Unit tests for waltz.hermes_adapter.profile_scope."""

from __future__ import annotations

import asyncio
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
        self.apply_env_observed_homes: list[Path] = []

        self.fail_build_secret_scope: Exception | None = None
        self.fail_owner_secret_scope: Exception | None = None
        self.bad_scope_return: Any = None
        self.tamper_subprocess_hermes_home: str | None = None

    @staticmethod
    def _key(path: Path | str) -> str:
        return os.path.normcase(str(Path(path).expanduser().resolve(strict=False)))

    def get_routing_process_hermes_home(self) -> Path:
        return self.process_home

    def hermes_home_key(self, path: str | Path | None = None) -> str:
        candidate = Path(path) if path is not None else self.get_hermes_home()
        return self._key(candidate)

    def get_hermes_home(self) -> Path:
        override = self._home_override.get()
        if override:
            return Path(override)
        return self.process_home

    def set_hermes_home_override(self, path: str | Path | None) -> contextvars.Token[str | None]:
        self.events.append(f"set_home:{path}")
        return self._home_override.set(None if path is None else str(path))

    def reset_hermes_home_override(self, token: contextvars.Token[str | None]) -> None:
        self.events.append("reset_home")
        self._home_override.reset(token)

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
    ) -> tuple[contextvars.Token[Mapping[str, str] | None], contextvars.Token[str | None]]:
        self.events.append(f"set_secret_scope:{profile_home}")
        t_scope = self._secret_scope.set(secrets)
        t_home = self._secret_scope_home.set(str(profile_home) if profile_home else None)
        return (t_scope, t_home)

    def reset_secret_scope(
        self,
        token: tuple[contextvars.Token[Mapping[str, str] | None], contextvars.Token[str | None]],
    ) -> None:
        self.events.append("reset_secret_scope")
        t_scope, t_home = token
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
        scratch = str(target / "cache" / "scratch")
        env["HERMES_REAL_HOME"] = str(self.default_root.parent)
        env["TMPDIR"] = scratch
        env["TMP"] = scratch
        env["TEMP"] = scratch
        env["HERMES_SCRATCH_DIR"] = scratch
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
            launch_only_env={"LAUNCH_ONLY_SENTINEL": "launch-a-env"},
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
                    launch_only_env={"LAUNCH_ONLY_SENTINEL": "launch-a-env"},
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
            launch_only_env={"LAUNCH_ONLY_SENTINEL": "launch-a-env"},
            process_multiplex=True,
        )
        with self._patched_hermes(rt_mux):
            with bind_profile_scope(self.home_a, multiplex=False):
                self.assertTrue(rt_mux.is_multiplex_active())
                self.assertEqual(rt_mux.get_secret("LAUNCH_ONLY_SENTINEL"), "launch-a-env")
            self.assertTrue(rt_mux.is_multiplex_active())
            self.assertFalse(any(ev.startswith("set_multiplex:") for ev in rt_mux.events))

    def test_overlapping_threads_barrier_isolation_and_no_environ_mutation(self) -> None:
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
            "ARBITRARY_PROVIDER_SECRET": "top-secret-a",
        }
        with self._patched_hermes() as rt, mock.patch.dict(os.environ, ambient, clear=True):
            # Foreign profile B: allowlisted keys + B's HERMES_HOME + scratch/home, ZERO secrets.
            env_b = build_subprocess_env(
                self.home_b,
                launch_credential_names=("LAUNCH_ONLY_SENTINEL", "SHARED_TOKEN"),
            )
            self.assertEqual(env_b["HERMES_HOME"], str(self.home_b))
            self.assertEqual(env_b["PATH"], "/usr/local/bin:/usr/bin")
            self.assertEqual(env_b["LANG"], "en_US.UTF-8")
            self.assertEqual(env_b["TZ"], "UTC")
            self.assertEqual(env_b["TMPDIR"], str(self.home_b / "cache" / "scratch"))
            self.assertEqual(env_b["HOME"], str(self.home_a.parent))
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
                "ARBITRARY_PROVIDER_SECRET",
                "SHARED_TOKEN",
            ):
                self.assertNotIn(forbidden, env_b)

            # Launch profile A: forwards ONLY individually requested credential names.
            env_a = build_subprocess_env(
                self.home_a,
                launch_credential_names=("LAUNCH_ONLY_SENTINEL",),
            )
            self.assertEqual(env_a["HERMES_HOME"], str(self.home_a))
            self.assertEqual(env_a["LAUNCH_ONLY_SENTINEL"], "launch-a-env")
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
                    launch_credential_names=("LAUNCH_ONLY_SENTINEL",),
                )
                self.assertEqual(env_a_from_b["LAUNCH_ONLY_SENTINEL"], "launch-a-env")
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
                    launch_credential_names=("LAUNCH_ONLY_SENTINEL",),
                )
                self.assertNotIn("LAUNCH_ONLY_SENTINEL", env_a_empty)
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
            self.assertEqual(resolve_cli_profile_args(self.home_custom), [])

        with mock.patch.dict(sys.modules, {"hermes_constants": None}):
            self.assertEqual(resolve_cli_profile_args(self.home_a), [])

        with self.assertRaises(ValueError):
            resolve_cli_profile_args("   ")


if __name__ == "__main__":
    unittest.main()
