"""Offline unit tests for waltz.hermes_adapter and root plugin entrypoint."""

from __future__ import annotations

import asyncio
import concurrent.futures
import os
import sys
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from tests.waltz.hermes_adapter._fakes import (
    FakeClock,
    StubPluginContext,
)
from tests.waltz.hermes_adapter.test_profile_scope import FakeHermesRuntime
from waltz.hermes_adapter import (
    WaltzPluginRuntime,
)
from waltz.kernel.models import InboxItem, RouteConfig
from waltz.sources.registry import SourceRegistry


class TestSchedulerRunner(unittest.TestCase):
    def test_scheduler_tick_executes_multiple_routes_in_parallel(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 16, 10, 0, tzinfo=UTC))
            slow_entered = threading.Event()
            fast_completed = threading.Event()
            overlap_observed = {"slow_waited_ok": False, "fast_waited_ok": False}
            tick_active = False

            class SlowSource:
                name = "slow_src"

                def poll(self) -> tuple[list[InboxItem], str | None]:
                    if tick_active:
                        slow_entered.set()
                        overlap_observed["slow_waited_ok"] = fast_completed.wait(timeout=5.0)
                    return [], None

            class FastSource:
                name = "fast_src"

                def poll(self) -> tuple[list[InboxItem], str | None]:
                    if tick_active:
                        overlap_observed["fast_waited_ok"] = slow_entered.wait(timeout=5.0)
                        fast_completed.set()
                    return [], None

            registry = SourceRegistry()
            registry.register("slow_src", lambda _cfg, _conn, _clk: SlowSource())
            registry.register("fast_src", lambda _cfg, _conn, _clk: FastSource())

            ctx = StubPluginContext(
                Path(tmpdir),
                config={"max_concurrent_routes": 4},
            )
            runtime = WaltzPluginRuntime(ctx, clock=clock, registry=registry)
            try:
                runtime.handle_bind(
                    {
                        "route_id": "route-slow",
                        "session_key": "discord:dm:slow",
                        "sources": ["slow_src"],
                        "poll_interval_sec": 60,
                        "seed": True,
                    }
                )
                runtime.handle_bind(
                    {
                        "route_id": "route-fast",
                        "session_key": "discord:dm:fast",
                        "sources": ["fast_src"],
                        "poll_interval_sec": 60,
                        "seed": True,
                    }
                )

                clock.advance(seconds=61)
                expected_order = [wake.route_id for wake in runtime.scheduler.due_wakes()]
                self.assertEqual(set(expected_order), {"route-slow", "route-fast"})

                tick_active = True
                results = runtime.run_scheduler_tick_sync()
                self.assertEqual([r.route_id for r in results], expected_order)
                self.assertTrue(slow_entered.is_set())
                self.assertTrue(fast_completed.is_set())
                self.assertTrue(overlap_observed["slow_waited_ok"])
                self.assertTrue(overlap_observed["fast_waited_ok"])
            finally:
                runtime.close()

    def test_scheduler_tick_isolates_exception_in_sibling_route(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 16, 10, 0, tzinfo=UTC))
            ctx = StubPluginContext(
                Path(tmpdir),
                config={"max_concurrent_routes": 4},
            )
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            try:
                runtime.kernel.bind_route(
                    RouteConfig(
                        route_id="route-bad",
                        session_key="discord:dm:bad",
                        poll_interval_sec=60,
                    ),
                    seed=True,
                )
                runtime.kernel.bind_route(
                    RouteConfig(
                        route_id="route-good",
                        session_key="discord:dm:good",
                        poll_interval_sec=60,
                    ),
                    seed=True,
                )

                original_wake_route = runtime.kernel.wake_route

                def flaky_wake_route(
                    route_id: str,
                    *,
                    trigger: str = "poll",
                    force_brief: bool = False,
                ) -> Any:
                    if route_id == "route-bad":
                        raise RuntimeError("boom from route-bad")
                    return original_wake_route(
                        route_id,
                        trigger=trigger,
                        force_brief=force_brief,
                    )

                clock.advance(seconds=61)
                with mock.patch.object(runtime.kernel, "wake_route", side_effect=flaky_wake_route):
                    results = runtime.run_scheduler_tick_sync()

                self.assertEqual(len(results), 1)
                self.assertEqual(results[0].route_id, "route-good")
            finally:
                runtime.close()

    def test_profile_scheduler_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home_a = root / "profile-a"
            home_b = root / "profile-b"
            ambient_env_home = str(home_a)
            fake_hermes = FakeHermesRuntime(
                process_home=home_a,
                profile_secrets={
                    home_a: {"SHARED_TOKEN": "token-a-v1", "A_ONLY_KEY": "only-a"},
                    home_b: {"SHARED_TOKEN": "token-b-v1"},
                },
                launch_only_env={"LAUNCH_ONLY_KEY": "launch-a"},
                process_multiplex=False,
            )
            modules = fake_hermes.build_modules()
            hermes_constants = modules["hermes_constants"]
            secret_scope = modules["agent.secret_scope"]

            def _snapshot_scope() -> dict[str, Any]:
                return {
                    "home": hermes_constants.get_hermes_home(),
                    "token": secret_scope.get_secret("SHARED_TOKEN"),
                    "a_only": secret_scope.get_secret("A_ONLY_KEY"),
                    "launch_only": secret_scope.get_secret("LAUNCH_ONLY_KEY"),
                    "multiplex": secret_scope.is_multiplex_active(),
                    "scope_home": secret_scope.current_secret_scope_home(),
                    "env_home": os.environ.get("HERMES_HOME"),
                    "thread_id": threading.get_ident(),
                }

            def _make_runtime(
                owner_home: Path,
                *,
                subdir: str,
                clock: FakeClock,
                registry: SourceRegistry,
                max_concurrent_routes: int = 4,
                tick_interval_sec: float = 0.05,
                task_multiplex_at_register: bool = False,
                stale_register_token: str | None = None,
            ) -> WaltzPluginRuntime:
                data_dir = owner_home / "plugin-data" / subdir
                ctx = StubPluginContext(
                    data_dir,
                    config={
                        "max_concurrent_routes": max_concurrent_routes,
                        "tick_interval_sec": tick_interval_sec,
                    },
                )
                home_tok = hermes_constants.set_hermes_home_override(str(owner_home))
                mux_tok = (
                    secret_scope.set_multiplex_context(True) if task_multiplex_at_register else None
                )
                sec_tok = (
                    secret_scope.set_secret_scope(
                        {"SHARED_TOKEN": stale_register_token},
                        profile_home=str(owner_home),
                    )
                    if stale_register_token is not None
                    else None
                )
                try:
                    return WaltzPluginRuntime(ctx, clock=clock, registry=registry)
                finally:
                    if sec_tok is not None:
                        secret_scope.reset_secret_scope(sec_tok)
                    if mux_tok is not None:
                        secret_scope.reset_multiplex_context(mux_tok)
                    hermes_constants.reset_hermes_home_override(home_tok)

            def _reset_profile_dbs() -> None:
                for home in (home_a, home_b):
                    storage_dir = home / "plugin-data" / "hermes-waltz"
                    if storage_dir.is_dir():
                        for db_file in storage_dir.glob("waltz.db*"):
                            db_file.unlink(missing_ok=True)

            with (
                mock.patch.dict(sys.modules, modules),
                mock.patch.dict(os.environ, {"HERMES_HOME": ambient_env_home}, clear=False),
            ):
                # 1. Task-only multiplex preservation, async tick, clean context (no retained
                #    registering credentials), credential rotation, and active process multiplex.
                with self.subTest("task_only_multiplex_async_tick_and_rotation"):
                    _reset_profile_dbs()
                    clock_a = FakeClock(datetime(2026, 12, 18, 10, 0, tzinfo=UTC))
                    clock_b = FakeClock(datetime(2026, 12, 18, 10, 0, tzinfo=UTC))
                    obs_a: list[dict[str, Any]] = []
                    obs_b: list[dict[str, Any]] = []
                    reg_a = SourceRegistry()
                    reg_b = SourceRegistry()

                    class RecordingSource:
                        def __init__(self, sink: list[dict[str, Any]]) -> None:
                            self.name = "rec"
                            self._sink = sink

                        def poll(self) -> tuple[list[InboxItem], str | None]:
                            self._sink.append(_snapshot_scope())
                            return [], None

                    reg_a.register("rec", lambda _cfg, _conn, _clk: RecordingSource(obs_a))
                    reg_b.register("rec", lambda _cfg, _conn, _clk: RecordingSource(obs_b))

                    rt_a = _make_runtime(
                        home_a,
                        subdir="sub1-a",
                        clock=clock_a,
                        registry=reg_a,
                        task_multiplex_at_register=True,
                        stale_register_token="stale-reg-a",
                    )
                    rt_b = _make_runtime(
                        home_b,
                        subdir="sub1-b",
                        clock=clock_b,
                        registry=reg_b,
                        task_multiplex_at_register=True,
                        stale_register_token="stale-reg-b",
                    )
                    rt_a_nomux = _make_runtime(
                        home_a,
                        subdir="sub1-a-nomux",
                        clock=FakeClock(datetime(2026, 12, 18, 10, 0, tzinfo=UTC)),
                        registry=SourceRegistry(),
                        task_multiplex_at_register=False,
                    )
                    try:
                        self.assertTrue(rt_a._requires_task_multiplex)
                        self.assertTrue(rt_b._requires_task_multiplex)
                        self.assertFalse(rt_a_nomux._requires_task_multiplex)
                        # Task-only multiplex was reset after registration.
                        self.assertFalse(secret_scope.is_multiplex_active())

                        rt_a.handle_bind(
                            {
                                "route_id": "shared",
                                "session_key": "discord:dm:a",
                                "sources": ["rec"],
                                "poll_interval_sec": 60,
                                "seed": True,
                            }
                        )
                        rt_b.handle_bind(
                            {
                                "route_id": "shared",
                                "session_key": "discord:dm:b",
                                "sources": ["rec"],
                                "poll_interval_sec": 60,
                                "seed": True,
                            }
                        )
                        obs_a.clear()
                        obs_b.clear()

                        rt_a.store.request_manual_wake("shared")
                        rt_b.store.request_manual_wake("shared")

                        async def _run_async_ticks_from_polluted_task() -> None:
                            # Even if the calling task has a stale/foreign scope, async tick
                            # must start in a clean context and resolve fresh owner secrets.
                            stale_tok = secret_scope.set_secret_scope(
                                {"SHARED_TOKEN": "polluted-caller"},
                                profile_home=str(home_a),
                            )
                            try:
                                res_a = await rt_a.run_scheduler_tick()
                                res_b = await rt_b.run_scheduler_tick()
                                self.assertEqual([r.route_id for r in res_a], ["shared"])
                                self.assertEqual([r.route_id for r in res_b], ["shared"])
                            finally:
                                secret_scope.reset_secret_scope(stale_tok)

                        asyncio.run(_run_async_ticks_from_polluted_task())
                        self.assertFalse(secret_scope.is_multiplex_active())

                        self.assertEqual(len(obs_a), 1)
                        self.assertEqual(obs_a[0]["home"], home_a)
                        self.assertEqual(obs_a[0]["token"], "token-a-v1")
                        self.assertEqual(obs_a[0]["a_only"], "only-a")
                        self.assertEqual(obs_a[0]["launch_only"], "launch-a")
                        self.assertTrue(obs_a[0]["multiplex"])

                        self.assertEqual(len(obs_b), 1)
                        self.assertEqual(obs_b[0]["home"], home_b)
                        self.assertEqual(obs_b[0]["token"], "token-b-v1")
                        self.assertIsNone(obs_b[0]["a_only"])
                        self.assertIsNone(obs_b[0]["launch_only"])
                        self.assertTrue(obs_b[0]["multiplex"])

                        # Rotate credentials and verify second tick observes rotated values.
                        fake_hermes.profile_secrets[fake_hermes.hermes_home_key(home_a)][
                            "SHARED_TOKEN"
                        ] = "token-a-v2"
                        fake_hermes.profile_secrets[fake_hermes.hermes_home_key(home_b)][
                            "SHARED_TOKEN"
                        ] = "token-b-v2"

                        rt_a.store.request_manual_wake("shared")
                        rt_b.store.request_manual_wake("shared")
                        asyncio.run(rt_a.run_scheduler_tick())
                        asyncio.run(rt_b.run_scheduler_tick())
                        self.assertEqual(obs_a[-1]["token"], "token-a-v2")
                        self.assertEqual(obs_b[-1]["token"], "token-b-v2")

                        # Active process multiplex must never be disabled by a runtime whose
                        # _requires_task_multiplex is False.
                        fake_hermes.process_multiplex = True
                        try:
                            nomux_obs: list[bool] = []
                            rt_a_nomux.kernel.bind_route(
                                RouteConfig(
                                    route_id="nomux",
                                    session_key="discord:dm:nomux",
                                    poll_interval_sec=60,
                                ),
                                seed=True,
                            )
                            rt_a_nomux.store.request_manual_wake("nomux")
                            orig_wake = rt_a_nomux.kernel.wake_route

                            def _observe_nomux(
                                route_id: str,
                                *,
                                trigger: str = "poll",
                                force_brief: bool = False,
                            ) -> Any:
                                nomux_obs.append(secret_scope.is_multiplex_active())
                                return orig_wake(route_id, trigger=trigger, force_brief=force_brief)

                            with mock.patch.object(
                                rt_a_nomux.kernel, "wake_route", side_effect=_observe_nomux
                            ):
                                rt_a_nomux.run_scheduler_tick_sync()
                            self.assertEqual(nomux_obs, [True])
                            self.assertTrue(secret_scope.is_multiplex_active())
                        finally:
                            fake_hermes.process_multiplex = False
                    finally:
                        rt_a.close()
                        rt_b.close()
                        rt_a_nomux.close()

                # Restore v1/known tokens for remaining subtests.
                fake_hermes.profile_secrets[fake_hermes.hermes_home_key(home_a)]["SHARED_TOKEN"] = (
                    "token-a"
                )
                fake_hermes.profile_secrets[fake_hermes.hermes_home_key(home_b)]["SHARED_TOKEN"] = (
                    "token-b"
                )

                # 2. Serial execution (max_concurrent_routes=1) AND parallel ThreadPoolExecutor
                #    execution with 2 simultaneous route workers per runtime (4 total on barrier).
                with self.subTest("serial_and_parallel_overlapping_workers"):
                    _reset_profile_dbs()
                    clock_serial = FakeClock(datetime(2026, 12, 18, 11, 0, tzinfo=UTC))
                    serial_obs: list[tuple[str, dict[str, Any]]] = []
                    serial_reg = SourceRegistry()

                    class SerialSource:
                        def __init__(self, label: str) -> None:
                            self.name = label

                        def poll(self) -> tuple[list[InboxItem], str | None]:
                            serial_obs.append((self.name, _snapshot_scope()))
                            return [], None

                    serial_reg.register("s1", lambda _c, _cn, _ck: SerialSource("s1"))
                    serial_reg.register("s2", lambda _c, _cn, _ck: SerialSource("s2"))

                    rt_serial = _make_runtime(
                        home_b,
                        subdir="sub2-serial-b",
                        clock=clock_serial,
                        registry=serial_reg,
                        max_concurrent_routes=1,
                    )
                    try:
                        for rid, src in (("r1", "s1"), ("r2", "s2")):
                            rt_serial.handle_bind(
                                {
                                    "route_id": rid,
                                    "session_key": f"discord:dm:{rid}",
                                    "sources": [src],
                                    "poll_interval_sec": 60,
                                    "seed": True,
                                }
                            )
                        serial_obs.clear()
                        clock_serial.advance(seconds=61)
                        res = rt_serial.run_scheduler_tick_sync()
                        self.assertEqual(len(res), 2)
                        self.assertEqual(len(serial_obs), 2)
                        for _name, snap in serial_obs:
                            self.assertEqual(snap["home"], home_b)
                            self.assertEqual(snap["token"], "token-b")
                            self.assertIsNone(snap["a_only"])
                            self.assertIsNone(snap["launch_only"])
                            self.assertTrue(snap["multiplex"])
                        self.assertEqual(hermes_constants.get_hermes_home(), home_a)
                        self.assertIsNone(secret_scope.current_secret_scope())
                    finally:
                        rt_serial.close()

                    # Parallel: 2 routes in A + 2 routes in B = 4 simultaneous workers.
                    barrier = threading.Barrier(4, timeout=10.0)
                    parallel_active = False
                    parallel_obs: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
                    obs_lock = threading.Lock()
                    errors: list[BaseException] = []

                    class BarrierSource:
                        def __init__(self, key: str) -> None:
                            self.name = key
                            self._key = key

                        def poll(self) -> tuple[list[InboxItem], str | None]:
                            if parallel_active:
                                before = _snapshot_scope()
                                barrier.wait()
                                after = _snapshot_scope()
                                with obs_lock:
                                    parallel_obs[self._key] = (before, after)
                            return [], None

                    clock_pa = FakeClock(datetime(2026, 12, 18, 12, 0, tzinfo=UTC))
                    clock_pb = FakeClock(datetime(2026, 12, 18, 12, 0, tzinfo=UTC))
                    reg_pa = SourceRegistry()
                    reg_pb = SourceRegistry()
                    reg_pa.register("a1", lambda _c, _cn, _ck: BarrierSource("a1"))
                    reg_pa.register("a2", lambda _c, _cn, _ck: BarrierSource("a2"))
                    reg_pb.register("b1", lambda _c, _cn, _ck: BarrierSource("b1"))
                    reg_pb.register("b2", lambda _c, _cn, _ck: BarrierSource("b2"))

                    rt_pa = _make_runtime(
                        home_a,
                        subdir="sub2-par-a",
                        clock=clock_pa,
                        registry=reg_pa,
                        max_concurrent_routes=4,
                        task_multiplex_at_register=True,
                    )
                    rt_pb = _make_runtime(
                        home_b,
                        subdir="sub2-par-b",
                        clock=clock_pb,
                        registry=reg_pb,
                        max_concurrent_routes=4,
                        task_multiplex_at_register=True,
                    )
                    try:
                        for rid, src in (("r1", "a1"), ("r2", "a2")):
                            rt_pa.handle_bind(
                                {
                                    "route_id": rid,
                                    "session_key": f"discord:dm:a:{rid}",
                                    "sources": [src],
                                    "poll_interval_sec": 60,
                                    "seed": True,
                                }
                            )
                        for rid, src in (("r1", "b1"), ("r2", "b2")):
                            rt_pb.handle_bind(
                                {
                                    "route_id": rid,
                                    "session_key": f"discord:dm:b:{rid}",
                                    "sources": [src],
                                    "poll_interval_sec": 60,
                                    "seed": True,
                                }
                            )
                        clock_pa.advance(seconds=61)
                        clock_pb.advance(seconds=61)
                        parallel_active = True

                        def _run_tick(rt: WaltzPluginRuntime) -> None:
                            try:
                                results = rt.run_scheduler_tick_sync()
                                self.assertEqual(len(results), 2)
                            except BaseException as exc:  # pragma: no cover
                                errors.append(exc)

                        t_a = threading.Thread(target=_run_tick, args=(rt_pa,))
                        t_b = threading.Thread(target=_run_tick, args=(rt_pb,))
                        t_a.start()
                        t_b.start()
                        t_a.join(timeout=15.0)
                        t_b.join(timeout=15.0)
                        self.assertFalse(t_a.is_alive())
                        self.assertFalse(t_b.is_alive())
                        self.assertEqual(errors, [])
                        self.assertEqual(set(parallel_obs.keys()), {"a1", "a2", "b1", "b2"})

                        # Confirm 2 distinct worker threads per runtime.
                        self.assertNotEqual(
                            parallel_obs["a1"][0]["thread_id"],
                            parallel_obs["a2"][0]["thread_id"],
                        )
                        self.assertNotEqual(
                            parallel_obs["b1"][0]["thread_id"],
                            parallel_obs["b2"][0]["thread_id"],
                        )

                        for key in ("a1", "a2"):
                            for snap in parallel_obs[key]:
                                self.assertEqual(snap["home"], home_a)
                                self.assertEqual(snap["token"], "token-a")
                                self.assertEqual(snap["a_only"], "only-a")
                                self.assertEqual(snap["launch_only"], "launch-a")
                                self.assertTrue(snap["multiplex"])
                                self.assertEqual(snap["env_home"], ambient_env_home)

                        for key in ("b1", "b2"):
                            for snap in parallel_obs[key]:
                                self.assertEqual(snap["home"], home_b)
                                self.assertEqual(snap["token"], "token-b")
                                self.assertIsNone(snap["a_only"])
                                self.assertIsNone(snap["launch_only"])
                                self.assertTrue(snap["multiplex"])
                                self.assertEqual(snap["env_home"], ambient_env_home)
                    finally:
                        rt_pa.close()
                        rt_pb.close()

                # 3. Worker exception unwinds scope cleanly and reused thread does not inherit
                #    the prior owner's scope.
                with self.subTest("worker_exception_unwinds_and_reused_thread_is_clean"):
                    _reset_profile_dbs()
                    clock_ex = FakeClock(datetime(2026, 12, 18, 13, 0, tzinfo=UTC))
                    rt_ex = _make_runtime(
                        home_b,
                        subdir="sub3-ex-b",
                        clock=clock_ex,
                        registry=SourceRegistry(),
                        max_concurrent_routes=2,
                    )
                    try:
                        rt_ex.kernel.bind_route(
                            RouteConfig(
                                route_id="fail-route",
                                session_key="discord:dm:fail",
                                poll_interval_sec=60,
                            ),
                            seed=True,
                        )
                        in_worker_obs: dict[str, Any] = {}

                        def _raising_wake(
                            route_id: str,
                            *,
                            trigger: str = "poll",
                            force_brief: bool = False,
                        ) -> Any:
                            del route_id, trigger, force_brief
                            in_worker_obs.update(_snapshot_scope())
                            raise RuntimeError("worker-boom-b")

                        with (
                            mock.patch.object(
                                rt_ex.kernel, "wake_route", side_effect=_raising_wake
                            ),
                            concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool,
                        ):
                            res = pool.submit(
                                rt_ex._execute_route_wake, "fail-route", "poll", False
                            ).result(timeout=5.0)
                            self.assertIsNone(res)
                            self.assertEqual(in_worker_obs["home"], home_b)
                            self.assertEqual(in_worker_obs["token"], "token-b")

                            # Reuse the exact same worker thread and verify clean state.
                            def _probe_reused_thread() -> dict[str, Any]:
                                return {
                                    "thread_id": threading.get_ident(),
                                    "home": hermes_constants.get_hermes_home(),
                                    "scope": secret_scope.current_secret_scope(),
                                    "scope_home": secret_scope.current_secret_scope_home(),
                                    "multiplex": secret_scope.is_multiplex_active(),
                                }

                            reused = pool.submit(_probe_reused_thread).result(timeout=5.0)
                            self.assertEqual(reused["thread_id"], in_worker_obs["thread_id"])
                            self.assertEqual(reused["home"], home_a)
                            self.assertIsNone(reused["scope"])
                            self.assertIsNone(reused["scope_home"])
                            self.assertFalse(reused["multiplex"])
                    finally:
                        rt_ex.close()

                # 4. Plain daemon threads (start_scheduler / _run_scheduler_thread_loop) and
                #    close() on A stopping only A while B continues processing wakes.
                with self.subTest("daemon_thread_and_close_isolation"):
                    _reset_profile_dbs()
                    a_ticked = threading.Event()
                    b_tick_1 = threading.Event()
                    b_tick_2 = threading.Event()
                    daemon_obs_a: list[dict[str, Any]] = []
                    daemon_obs_b: list[dict[str, Any]] = []
                    seed_done = False

                    class DaemonSourceA:
                        name = "da"

                        def poll(self) -> tuple[list[InboxItem], str | None]:
                            if seed_done:
                                daemon_obs_a.append(_snapshot_scope())
                                a_ticked.set()
                            return [], None

                    class DaemonSourceB:
                        name = "db"

                        def poll(self) -> tuple[list[InboxItem], str | None]:
                            if seed_done:
                                daemon_obs_b.append(_snapshot_scope())
                                if len(daemon_obs_b) == 1:
                                    b_tick_1.set()
                                elif len(daemon_obs_b) >= 2:
                                    b_tick_2.set()
                            return [], None

                    reg_da = SourceRegistry()
                    reg_db = SourceRegistry()
                    reg_da.register("da", lambda _c, _cn, _ck: DaemonSourceA())
                    reg_db.register("db", lambda _c, _cn, _ck: DaemonSourceB())

                    rt_da = _make_runtime(
                        home_a,
                        subdir="sub4-daemon-a",
                        clock=FakeClock(datetime(2026, 12, 18, 14, 0, tzinfo=UTC)),
                        registry=reg_da,
                        tick_interval_sec=0.05,
                        task_multiplex_at_register=True,
                    )
                    rt_db = _make_runtime(
                        home_b,
                        subdir="sub4-daemon-b",
                        clock=FakeClock(datetime(2026, 12, 18, 14, 0, tzinfo=UTC)),
                        registry=reg_db,
                        tick_interval_sec=0.05,
                        task_multiplex_at_register=True,
                    )
                    try:
                        rt_da.handle_bind(
                            {
                                "route_id": "shared",
                                "session_key": "discord:dm:da",
                                "sources": ["da"],
                                "poll_interval_sec": 3600,
                                "seed": True,
                            }
                        )
                        rt_db.handle_bind(
                            {
                                "route_id": "shared",
                                "session_key": "discord:dm:db",
                                "sources": ["db"],
                                "poll_interval_sec": 3600,
                                "seed": True,
                            }
                        )
                        seed_done = True

                        rt_da.store.request_manual_wake("shared")
                        rt_db.store.request_manual_wake("shared")
                        rt_da.start_scheduler()
                        rt_db.start_scheduler()
                        self.assertIsNotNone(rt_da._scheduler_thread)
                        self.assertIsNotNone(rt_db._scheduler_thread)

                        self.assertTrue(a_ticked.wait(timeout=5.0))
                        self.assertTrue(b_tick_1.wait(timeout=5.0))
                        self.assertEqual(daemon_obs_a[0]["home"], home_a)
                        self.assertEqual(daemon_obs_a[0]["token"], "token-a")
                        self.assertTrue(daemon_obs_a[0]["multiplex"])
                        self.assertEqual(daemon_obs_b[0]["home"], home_b)
                        self.assertEqual(daemon_obs_b[0]["token"], "token-b")
                        self.assertIsNone(daemon_obs_b[0]["a_only"])
                        self.assertTrue(daemon_obs_b[0]["multiplex"])

                        # Close A; verify A's thread stops while B keeps running and wakes.
                        rt_da.close()
                        self.assertIsNone(rt_da._scheduler_thread)
                        self.assertIsNotNone(rt_db._scheduler_thread)
                        assert rt_db._scheduler_thread is not None
                        self.assertTrue(rt_db._scheduler_thread.is_alive())

                        rt_db.store.request_manual_wake("shared")
                        self.assertTrue(b_tick_2.wait(timeout=5.0))
                        self.assertEqual(len(daemon_obs_a), 1)
                        self.assertGreaterEqual(len(daemon_obs_b), 2)
                        self.assertEqual(daemon_obs_b[-1]["home"], home_b)
                        self.assertEqual(daemon_obs_b[-1]["token"], "token-b")
                    finally:
                        rt_da.close()
                        rt_db.close()

                # 5. Failed bind_profile_scope at tick entry must NOT consume pending manual
                #    wakes or dispatch work.
                with self.subTest("failed_bind_preserves_pending_manual_wake"):
                    _reset_profile_dbs()
                    poll_count = 0
                    reg_fail = SourceRegistry()

                    class CountingSource:
                        name = "cnt"

                        def poll(self) -> tuple[list[InboxItem], str | None]:
                            nonlocal poll_count
                            poll_count += 1
                            return [], None

                    reg_fail.register("cnt", lambda _c, _cn, _ck: CountingSource())
                    rt_fail = _make_runtime(
                        home_b,
                        subdir="sub5-fail-b",
                        clock=FakeClock(datetime(2026, 12, 18, 15, 0, tzinfo=UTC)),
                        registry=reg_fail,
                    )
                    try:
                        rt_fail.handle_bind(
                            {
                                "route_id": "shared",
                                "session_key": "discord:dm:fail",
                                "sources": ["cnt"],
                                "poll_interval_sec": 3600,
                                "seed": True,
                            }
                        )
                        poll_count = 0
                        rt_fail.store.request_manual_wake("shared")
                        fake_hermes.fail_build_secret_scope = RuntimeError("scope-builder-down")
                        try:
                            with self.assertRaisesRegex(RuntimeError, "scope-builder-down"):
                                rt_fail.run_scheduler_tick_sync()
                        finally:
                            fake_hermes.fail_build_secret_scope = None

                        self.assertEqual(poll_count, 0)
                        # Subsequent tick after recovery consumes and executes the preserved wake.
                        recovered = rt_fail.run_scheduler_tick_sync()
                        self.assertEqual(len(recovered), 1)
                        self.assertEqual(recovered[0].route_id, "shared")
                        self.assertEqual(recovered[0].trigger, "manual")
                        self.assertEqual(poll_count, 1)
                    finally:
                        rt_fail.close()

    def test_scheduler_tick_prunes_history_throttled_and_isolates_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 16, 12, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), config={"retention_days": 30})
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            try:
                mono_values = iter([1000.0, 2000.0, 4601.0])
                with (
                    mock.patch(
                        "waltz.hermes_adapter.scheduler_runner.time.monotonic",
                        side_effect=mono_values,
                    ),
                    mock.patch.object(
                        runtime.store,
                        "prune_history",
                        return_value={"runs": 1, "triage_results": 0, "outbox": 0},
                    ) as prune_mock,
                ):
                    # First tick invokes prune_history.
                    runtime.run_scheduler_tick_sync()
                    self.assertEqual(prune_mock.call_count, 1)
                    # Second tick within 3600s is throttled.
                    runtime.run_scheduler_tick_sync()
                    self.assertEqual(prune_mock.call_count, 1)
                    # Third tick after >= 3600s invokes prune_history again.
                    runtime.run_scheduler_tick_sync()
                    self.assertEqual(prune_mock.call_count, 2)

                # Pruning error does not interrupt wakes.
                runtime._last_prune_monotonic = None
                runtime.kernel.bind_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:dm:1",
                        poll_interval_sec=60,
                    ),
                    seed=True,
                )
                clock.advance(seconds=61)
                with mock.patch.object(
                    runtime.store,
                    "prune_history",
                    side_effect=RuntimeError("disk busy"),
                ):
                    results = runtime.run_scheduler_tick_sync()
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0].route_id, "personal")
            finally:
                runtime.close()

    def test_scheduler_tick_skips_pruning_when_retention_days_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 16, 12, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), config={"retention_days": 0})
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            try:
                with mock.patch.object(runtime.store, "prune_history") as prune_mock:
                    runtime.run_scheduler_tick_sync()
                    self.assertEqual(prune_mock.call_count, 0)
            finally:
                runtime.close()

    def test_run_scheduler_loop_survives_transient_bind_failure_and_cancels_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2026, 12, 18, 16, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), config={"tick_interval_sec": 0.01})
            poll_count = 0
            bind_calls = 0
            loop_holder: list[asyncio.AbstractEventLoop] = []
            polled_event: list[asyncio.Event] = []

            class CountingSource:
                name = "cnt"

                def poll(self) -> tuple[list[InboxItem], str | None]:
                    nonlocal poll_count
                    poll_count += 1
                    if loop_holder and polled_event:
                        loop_holder[0].call_soon_threadsafe(polled_event[0].set)
                    return [], None

            registry = SourceRegistry()
            registry.register("cnt", lambda _cfg, _conn, _clk: CountingSource())
            runtime = WaltzPluginRuntime(ctx, clock=clock, registry=registry)
            try:
                runtime.handle_bind(
                    {
                        "route_id": "personal",
                        "session_key": "discord:channel:123",
                        "sources": ["cnt"],
                        "poll_interval_sec": 3600,
                        "seed": True,
                    }
                )
                poll_count = 0
                runtime.store.request_manual_wake("personal")

                from waltz.hermes_adapter.profile_scope import (
                    bind_profile_scope as real_bind_profile_scope,
                )

                def flaky_bind_profile_scope(*args: Any, **kwargs: Any) -> Any:
                    nonlocal bind_calls
                    bind_calls += 1
                    if bind_calls == 1:
                        raise RuntimeError("transient-bind-failure")
                    return real_bind_profile_scope(*args, **kwargs)

                async def _run() -> None:
                    loop_holder.append(asyncio.get_running_loop())
                    polled_event.append(asyncio.Event())
                    task = asyncio.create_task(runtime.run_scheduler_loop())
                    try:
                        await asyncio.wait_for(polled_event[0].wait(), timeout=5.0)
                        self.assertFalse(task.done())
                        self.assertGreaterEqual(bind_calls, 2)
                        self.assertEqual(poll_count, 1)
                    finally:
                        task.cancel()
                        await asyncio.wait_for(task, timeout=5.0)

                with (
                    mock.patch(
                        "waltz.hermes_adapter.scheduler_runner.bind_profile_scope",
                        side_effect=flaky_bind_profile_scope,
                    ),
                    self.assertLogs("waltz.hermes_adapter.plugin", level="ERROR") as logs,
                ):
                    asyncio.run(_run())

                self.assertTrue(
                    any(
                        "Waltz background scheduler loop tick failed." in msg for msg in logs.output
                    )
                )
                self.assertFalse(runtime.store.consume_manual_wake("personal"))
            finally:
                runtime.close()

    def test_scheduler_tick_honors_hermes_estop_and_preserves_manual_wake(self) -> None:
        import types

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            owner_home = root / "profiles" / "work"
            owner_home.mkdir(parents=True, exist_ok=True)
            clock = FakeClock(datetime(2026, 12, 26, 9, 0, tzinfo=UTC))
            poll_count = 0

            class CountingSource:
                name = "counting_src"

                def poll(self) -> tuple[list[InboxItem], str | None]:
                    nonlocal poll_count
                    poll_count += 1
                    return [], None

            registry = SourceRegistry()
            registry.register("counting_src", lambda _cfg, _conn, _clk: CountingSource())

            paused_state = {"engaged": True}
            seen_components: list[str] = []

            fake_hermes = FakeHermesRuntime(
                process_home=owner_home,
                profile_secrets={owner_home: {}},
            )
            modules = fake_hermes.build_modules()
            modules["hermes_constants"].profile_name_for_home = lambda _p: "work"

            fake_estop = types.ModuleType("agent.estop")

            def _fake_check_paused(component: str, _log: Any) -> bool:
                seen_components.append(component)
                return paused_state["engaged"]

            fake_estop.check_paused = _fake_check_paused  # type: ignore[attr-defined]
            modules["agent"].__path__ = []
            modules["agent"].estop = fake_estop
            modules["agent.estop"] = fake_estop

            ctx = StubPluginContext(owner_home / "plugin-data" / "waltz")
            with mock.patch.dict(os.environ, {"HERMES_HOME": str(owner_home)}):
                runtime = WaltzPluginRuntime(
                    ctx,
                    clock=clock,
                    registry=registry,
                )
            try:
                runtime.handle_bind(
                    {
                        "route_id": "personal",
                        "session_key": "discord:dm:estop",
                        "sources": ["counting_src"],
                        "poll_interval_sec": 60,
                        "seed": True,
                    }
                )
                poll_count = 0
                runtime.store.request_manual_wake("personal")
                clock.advance(seconds=61)

                with (
                    mock.patch.dict(sys.modules, modules),
                    mock.patch.object(runtime, "_maybe_prune_history") as mock_prune,
                ):
                    self.assertEqual(runtime.run_scheduler_tick_sync(), [])
                    self.assertEqual(poll_count, 0)
                    mock_prune.assert_not_called()
                    self.assertEqual(seen_components, ["hermes-waltz:work"])

                    paused_state["engaged"] = False
                    resumed = runtime.run_scheduler_tick_sync()
                    self.assertEqual(len(resumed), 1)
                    self.assertEqual(resumed[0].trigger, "manual")
                    self.assertEqual(poll_count, 1)
                    mock_prune.assert_called_once()
                    self.assertEqual(
                        seen_components,
                        ["hermes-waltz:work", "hermes-waltz:work"],
                    )
            finally:
                runtime.close()

    def test_scheduler_estop_fails_open_when_module_missing_and_fails_safe_on_errors(self) -> None:
        import types

        from waltz.hermes_adapter.scheduler_runner import (
            _is_hermes_paused,
            _resolve_estop_component,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            owner_home = Path(tmpdir) / "custom-home"
            owner_home.mkdir(parents=True, exist_ok=True)

            # 1. Missing agent.estop module (Hermes < 1.1.0 / standalone): fail-open (False).
            with mock.patch.dict(sys.modules, {"agent.estop": None}):
                self.assertFalse(_is_hermes_paused(owner_home))

            # 2. Broken symbol import inside agent.estop: fail-safe (True).
            broken_estop = types.ModuleType("agent.estop")
            fake_agent_pkg = types.ModuleType("agent")
            fake_agent_pkg.__path__ = []
            fake_agent_pkg.estop = broken_estop  # type: ignore[attr-defined]
            with (
                mock.patch.dict(
                    sys.modules,
                    {"agent": fake_agent_pkg, "agent.estop": broken_estop},
                ),
                self.assertLogs("waltz.hermes_adapter.plugin", level="WARNING"),
            ):
                self.assertTrue(_is_hermes_paused(owner_home))

            # 3. Runtime exception inside check_paused: fail-safe (True).
            def _boom(_component: str, _log: Any) -> bool:
                raise OSError("stat permission denied")

            broken_estop.check_paused = _boom  # type: ignore[attr-defined]
            with (
                mock.patch.dict(
                    sys.modules,
                    {"agent": fake_agent_pkg, "agent.estop": broken_estop},
                ),
                self.assertLogs("waltz.hermes_adapter.plugin", level="WARNING"),
            ):
                self.assertTrue(_is_hermes_paused(owner_home))

            # 4. Component naming falls back to resolved path when hermes_constants is absent
            # or profile_name_for_home returns None.
            with mock.patch.dict(sys.modules, {"hermes_constants": None}):
                self.assertEqual(
                    _resolve_estop_component(owner_home),
                    f"hermes-waltz:{owner_home.expanduser().resolve(strict=False)}",
                )

    def test_idle_tick_updates_last_tick_at_before_early_return(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            try:
                self.assertIsNone(runtime.last_tick_at)
                results = runtime.run_scheduler_tick_sync()
                self.assertEqual(results, [])
                self.assertEqual(runtime.last_tick_at, clock.now_utc())
            finally:
                runtime.close()

    def test_health_transition_alerts_pointer_only_dedup_quiet_hours_and_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2027, 1, 2, 10, 0, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            try:
                missing_dir = Path(tmpdir) / "missing-workspace"
                runtime.kernel.bind_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:dm:55",
                        poll_interval_sec=0,
                        timezone="UTC",
                        settings={
                            "triage_enabled": True,
                            "triage_mode": "full",
                            "workspace_dir": str(missing_dir),
                            "quiet_hours": {"enabled": True, "start": "09:00", "end": "11:00"},
                        },
                    ),
                    seed=False,
                )

                # Inside quiet_hours -> alert is deferred.
                runtime.run_scheduler_tick_sync()
                self.assertEqual(len(ctx.injected_messages), 0)
                self.assertEqual(runtime.store.get_health_alert_state("personal"), (None, None))

                # Leave quiet_hours -> one pointer-only alert delivered directly (not via outbox).
                clock.advance(hours=2)  # 12:00 UTC
                runtime.run_scheduler_tick_sync()
                self.assertEqual(len(ctx.injected_messages), 1)
                msg = ctx.injected_messages[0]["content"]
                self.assertIn("[hermes-waltz] route=personal trigger=health_alert", msg)
                self.assertIn("status=unhealthy", msg)
                self.assertIn("codes=WORKSPACE_DIR_MISSING", msg)
                self.assertIn('waltz_health(route_id="personal")', msg)
                self.assertNotIn(str(missing_dir), msg)
                self.assertEqual(runtime.store.list_outbox("personal"), [])

                # Subsequent tick with same failure -> deduplicated (no repeat alert).
                clock.advance(minutes=1)
                runtime.run_scheduler_tick_sync()
                self.assertEqual(len(ctx.injected_messages), 1)

                # Fix workspace_dir -> recovery clears fingerprint without sending a message.
                missing_dir.mkdir(parents=True, exist_ok=True)
                clock.advance(minutes=1)
                runtime.run_scheduler_tick_sync()
                self.assertEqual(len(ctx.injected_messages), 1)
                self.assertEqual(runtime.store.get_health_alert_state("personal"), (None, None))

                # Regression after recovery -> alerts once again.
                missing_dir.rmdir()
                clock.advance(minutes=1)
                runtime.run_scheduler_tick_sync()
                self.assertEqual(len(ctx.injected_messages), 2)
            finally:
                runtime.close()

    def test_health_alert_delivery_failures_escalate_to_delivery_unreachable_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2027, 1, 2, 12, 0, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=False)
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            try:
                runtime.kernel.bind_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:dm:dead",
                        poll_interval_sec=0,
                        settings={
                            "triage_enabled": True,
                            "triage_mode": "full",
                            "workspace_dir": str(Path(tmpdir) / "nope"),
                        },
                    ),
                    seed=False,
                )

                deliver_calls = 0
                original_deliver = runtime.delivery_adapter.deliver

                def failing_deliver(session_key: str, content: str) -> bool:
                    nonlocal deliver_calls
                    deliver_calls += 1
                    return original_deliver(session_key, content)

                runtime.delivery_adapter.deliver = failing_deliver  # type: ignore[method-assign]

                # Run 5 ticks: should attempt 3 times, trip DELIVERY_UNREACHABLE, then stop retrying.
                for _ in range(5):
                    clock.advance(minutes=1)
                    runtime.run_scheduler_tick_sync()

                self.assertEqual(deliver_calls, 3)
                delivery_health = runtime.store.get_delivery_health("personal")
                self.assertEqual(delivery_health["consecutive_failures"], 3)
                self.assertTrue(delivery_health["warning"])
                self.assertEqual(runtime.store.get_health_alert_state("personal"), (None, None))
            finally:
                runtime.close()

    def test_health_transition_alerts_refires_when_alert_set_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2027, 1, 2, 12, 0, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            try:
                missing_dir = Path(tmpdir) / "missing-workspace"
                runtime.kernel.bind_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:dm:55",
                        poll_interval_sec=0,
                        settings={
                            "triage_enabled": True,
                            "triage_mode": "full",
                            "workspace_dir": str(missing_dir),
                        },
                    ),
                    seed=False,
                )

                # 1 failing check -> 1 alert.
                runtime.run_scheduler_tick_sync()
                self.assertEqual(len(ctx.injected_messages), 1)
                self.assertIn("codes=WORKSPACE_DIR_MISSING", ctx.injected_messages[0]["content"])

                # Same failing check -> deduplicated.
                clock.advance(minutes=1)
                runtime.run_scheduler_tick_sync()
                self.assertEqual(len(ctx.injected_messages), 1)

                # Add a 2nd failing check (TRIAGE_ERROR_LOOP: 3 consecutive triage errors) -> 1 new alert.
                for idx in range(3):
                    ts = (clock.now_utc() - timedelta(seconds=30 - idx * 5)).isoformat()
                    runtime.store.record_run(
                        "personal",
                        trigger="poll",
                        started_at=ts,
                        finished_at=ts,
                        changed_events=1,
                        due_timers=0,
                        decision="TRIAGE_ERROR",
                        source_errors=[],
                        trace={"triage": {"ran": True, "error": "llm timeout"}},
                    )
                clock.advance(minutes=1)
                runtime.run_scheduler_tick_sync()
                self.assertEqual(len(ctx.injected_messages), 2)
                second_msg = ctx.injected_messages[1]["content"]
                self.assertIn("WORKSPACE_DIR_MISSING", second_msg)
                self.assertIn("TRIAGE_ERROR_LOOP", second_msg)

                # Both still failing -> deduplicated.
                clock.advance(minutes=1)
                runtime.run_scheduler_tick_sync()
                self.assertEqual(len(ctx.injected_messages), 2)
            finally:
                runtime.close()

    def test_health_alert_delivery_exception_records_failure_and_stops_at_threshold(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2027, 1, 2, 12, 0, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            try:
                runtime.kernel.bind_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:dm:dead",
                        poll_interval_sec=0,
                        settings={
                            "triage_enabled": True,
                            "triage_mode": "full",
                            "workspace_dir": str(Path(tmpdir) / "nope"),
                        },
                    ),
                    seed=False,
                )

                deliver_calls = 0

                def raising_deliver(session_key: str, content: str) -> bool:
                    nonlocal deliver_calls
                    deliver_calls += 1
                    raise RuntimeError("adapter exploded")

                runtime.delivery_adapter.deliver = raising_deliver  # type: ignore[method-assign]

                for _ in range(5):
                    clock.advance(minutes=1)
                    runtime.run_scheduler_tick_sync()

                self.assertEqual(deliver_calls, 3)
                delivery_health = runtime.store.get_delivery_health("personal")
                self.assertEqual(delivery_health["consecutive_failures"], 3)
                self.assertTrue(delivery_health["warning"])
                self.assertEqual(runtime.store.get_health_alert_state("personal"), (None, None))
            finally:
                runtime.close()

    def test_long_running_tick_does_not_trigger_false_scheduler_stalled_alert(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            clock = FakeClock(datetime(2027, 1, 2, 12, 0, 0, tzinfo=UTC))
            ctx = StubPluginContext(Path(tmpdir), allow_gateway_injection=True)
            runtime = WaltzPluginRuntime(ctx, clock=clock)
            try:
                runtime.kernel.bind_route(
                    RouteConfig(
                        route_id="personal",
                        session_key="discord:dm:55",
                        poll_interval_sec=600,
                        settings={"triage_enabled": False},
                    ),
                    seed=True,
                )
                runtime.store.request_manual_wake("personal")

                def slow_wake(route_id: str, trigger: str, force_brief: bool) -> None:
                    # Simulate a >300s Full Triage run completing during this tick.
                    clock.advance(seconds=400)
                    return None

                runtime._execute_route_wake = slow_wake  # type: ignore[method-assign]
                runtime.run_scheduler_tick_sync()

                self.assertEqual(ctx.injected_messages, [])
                self.assertEqual(runtime.store.get_health_alert_state("personal"), (None, None))
                self.assertEqual(runtime.last_tick_at, clock.now_utc())
            finally:
                runtime.close()


if __name__ == "__main__":
    unittest.main()
