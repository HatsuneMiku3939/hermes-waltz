"""Acceptance Test 6 (Separate Webapp Gate): Real upstream FastAPI mounting & sidebar discovery.

Exercises the real upstream Hermes v1.0.4 FastAPI application (``hermes_cli.web_server.app``)
in-process via Starlette ``TestClient`` against an isolated ``HERMES_HOME`` and isolated
Waltz SQLite database:

1. Mounted plugin API routes under ``/api/plugins/hermes-waltz/*`` (overview read, skills read,
   route settings PUT + read-back, follow-up timer create/read-back/cancel, runs list + run
   detail with trace, manual wake queue, plus 404/400/runtime-disabled negative controls).
2. Webapp sidebar desktop-plugin discovery under ``/api/desktop-plugins/*`` (reconcile/root,
   directory listing, reading ``plugin.js`` and ``.hermes-package.json``, path-traversal and
   non-webapp surface negative controls, and optional Node ESM syntax check if ``node`` is
   installed).

Coverage boundary: this gate verifies server-side FastAPI mounting, isolated DB persistence,
and desktop-plugin discovery/serving. Headless browser DOM rendering of ``desktop/plugin.js``
is explicitly NOT exercised by this gate and is recorded as uncovered in test evidence.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from compat.harness import (
    CompatConfig,
    EvidenceRecorder,
    create_isolated_profile,
    find_free_loopback_port,
    reset_hermes_inprocess_state,
)
from waltz.hermes_adapter.db_path import record_active_db_path
from waltz.kernel.engine import WaltzKernel
from waltz.kernel.models import InboxItem, RouteConfig, compute_snapshot_hash
from waltz.kernel.store import WaltzStore


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now_utc(self) -> datetime:
        return self._now


class _StaticSource:
    name = "synthetic_inbox"

    def __init__(self, items: list[InboxItem]) -> None:
        self._items = items

    def poll(self) -> tuple[list[InboxItem], str | None]:
        return list(self._items), None


def _seed_isolated_waltz_db(
    hermes_home: Path,
    *,
    route_id: str = "personal",
    session_key: str = "agent:main:discord:dm:42",
    triage_instructions: str = "",
    data_subdir: str = "agent-plugin-hermes-waltz-compat",
) -> tuple[Path, int]:
    """Create a real Waltz SQLite DB with one bound route and one recorded wake run."""
    data_dir = hermes_home / "plugin-data" / data_subdir
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "waltz.db"
    clock = _FixedClock(datetime(2026, 12, 17, 2, 0, 0, tzinfo=UTC))

    seed_meta = {
        "title": "Board sync agenda",
        "snippet": "Synthetic seed item for Webapp API verification.",
        "timestamp": "2026-12-17T01:30:00Z",
    }
    source = _StaticSource(
        [
            InboxItem(
                source="synthetic_inbox",
                item_id="evt-webapp-1",
                kind="message",
                snapshot_hash=compute_snapshot_hash(seed_meta),
                metadata=seed_meta,
            )
        ]
    )

    settings: dict[str, Any] = {"triage_mode": "light"}
    if triage_instructions:
        settings["triage_instructions"] = triage_instructions

    with WaltzStore(db_path) as store:
        kernel = WaltzKernel(store, sources_by_route={route_id: [source]}, clock=clock)
        kernel.bind_route(
            RouteConfig(
                route_id=route_id,
                session_key=session_key,
                sources=("gmail",),
                poll_interval_sec=600,
                daily_brief_time=None,
                timezone="UTC",
                settings=settings,
            ),
            seed=True,
        )
        runs, total = store.list_runs(route_id, limit=5, offset=0)
        assert total >= 1 and runs, "Expected at least one recorded run after bind_route"
        run_id = int(runs[0]["id"])

    record_active_db_path(db_path, hermes_home=hermes_home)
    return db_path, run_id


def _clear_mounted_waltz_routes(app: Any) -> None:
    """Remove any previously mounted /api/plugins/hermes-waltz routes so each test mounts cleanly."""
    from hermes_cli.web_server_dashboard import _plugin_api_hot_mount

    app.router.routes[:] = [
        route
        for route in app.router.routes
        if not (
            str(getattr(route, "path", "")).startswith("/api/plugins/hermes-waltz")
            and getattr(route, "endpoint", None) is not _plugin_api_hot_mount
        )
    ]


@pytest.mark.webapp
def test_06_webapp_fastapi_mounted_api_crud_and_run_detail(
    compat_config: CompatConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Mount hermes-waltz API on real upstream web_server.app and verify CRUD + run detail."""
    profile = create_isolated_profile(
        tmp_path / "webapp-api",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
        allow_gateway_injection=True,
    )
    monkeypatch.chdir(profile.home_dir)
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

    db_path, run_id = _seed_isolated_waltz_db(profile.hermes_home)

    from hermes_cli import web_server
    from starlette.testclient import TestClient

    _clear_mounted_waltz_routes(web_server.app)
    for key, value in (
        ("auth_required", False),
        ("bound_host", None),
        ("ui_surface", "webapp"),
    ):
        monkeypatch.setattr(web_server.app.state, key, value, raising=False)

    client = TestClient(web_server.app)
    client.headers[web_server._SESSION_HEADER_NAME] = web_server._SESSION_TOKEN
    try:
        # 1. Read overview via real upstream FastAPI hot-mount/router.
        overview_resp = client.get("/api/plugins/hermes-waltz/overview")
        assert overview_resp.status_code == 200, overview_resp.text
        overview = overview_resp.json()
        assert Path(overview["db_path"]).resolve() == db_path.resolve()
        assert len(overview["routes"]) == 1
        assert overview["routes"][0]["route"]["route_id"] == "personal"

        # 2. Read bundled skills endpoint.
        skills_resp = client.get("/api/plugins/hermes-waltz/skills")
        assert skills_resp.status_code == 200, skills_resp.text
        skills_payload = skills_resp.json()
        assert "waltz_bind" in skills_payload.get("skill_md", "")

        # 3. Write route settings via PUT and read back via overview.
        put_resp = client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={
                "poll_interval_sec": 420,
                "timezone": "Asia/Seoul",
                "daily_brief_time": "08:30",
                "triage_instructions": "Prioritize urgent gate changes.",
            },
        )
        assert put_resp.status_code == 200, put_resp.text
        put_data = put_resp.json()
        assert put_data["ok"] is True
        assert put_data["route"]["poll_interval_sec"] == 420
        assert put_data["route"]["timezone"] == "Asia/Seoul"

        readback_overview = client.get("/api/plugins/hermes-waltz/overview").json()
        readback_route = readback_overview["routes"][0]["route"]
        assert readback_route["poll_interval_sec"] == 420
        assert readback_route["timezone"] == "Asia/Seoul"
        assert readback_route["daily_brief_time"] == "08:30"
        assert readback_route["settings"]["triage_instructions"] == (
            "Prioritize urgent gate changes."
        )

        # 4. Create follow-up timer, verify read-back, then cancel it.
        timer_create = client.post(
            "/api/plugins/hermes-waltz/routes/personal/timers",
            json={"title": "Webapp smoke reminder", "delay": "20m"},
        )
        assert timer_create.status_code == 200, timer_create.text
        created_timer = timer_create.json()["timer"]
        timer_id = created_timer["id"]

        after_timer = client.get("/api/plugins/hermes-waltz/overview").json()
        assert any(t["id"] == timer_id for t in after_timer["routes"][0]["active_timers"])

        timer_cancel = client.delete(f"/api/plugins/hermes-waltz/routes/personal/timers/{timer_id}")
        assert timer_cancel.status_code == 200, timer_cancel.text
        assert timer_cancel.json()["cancelled"] is True

        after_cancel = client.get("/api/plugins/hermes-waltz/overview").json()
        assert all(t["id"] != timer_id for t in after_cancel["routes"][0]["active_timers"])

        # 5. List runs and inspect run detail (including trace).
        runs_resp = client.get("/api/plugins/hermes-waltz/routes/personal/runs")
        assert runs_resp.status_code == 200, runs_resp.text
        runs_data = runs_resp.json()
        assert runs_data["total"] >= 1
        assert any(int(r["id"]) == run_id for r in runs_data["runs"])

        detail_resp = client.get(f"/api/plugins/hermes-waltz/routes/personal/runs/{run_id}")
        assert detail_resp.status_code == 200, detail_resp.text
        detail = detail_resp.json()
        assert int(detail["id"]) == run_id
        assert detail["decision"] == "SEEDED"
        assert "trace" in detail

        # 6. Queue manual wake via POST and verify persisted flag in SQLite.
        wake_resp = client.post("/api/plugins/hermes-waltz/routes/personal/wake")
        assert wake_resp.status_code == 200, wake_resp.text
        assert wake_resp.json() == {"ok": True, "queued": True}
        with WaltzStore(db_path) as store:
            assert store.consume_manual_wake("personal") is True

        # 7. Negative controls: unknown route 404, invalid setting 400, runtime-disabled gate.
        not_found = client.get("/api/plugins/hermes-waltz/routes/does-not-exist/runs")
        assert not_found.status_code == 404

        bad_put = client.put(
            "/api/plugins/hermes-waltz/routes/personal",
            json={"triage_mode": "invalid-mode"},
        )
        assert bad_put.status_code == 400

        # Disable hermes-waltz in isolated config.yaml via plugins.disabled -> upstream runtime
        # gate (_plugin_api_runtime_gate / _plugin_consent_withheld) must refuse subsequent calls.
        from hermes_yaml import safe_dump, safe_load

        cfg = safe_load(profile.config_path.read_text(encoding="utf-8")) or {}
        plugins_cfg = cfg.setdefault("plugins", {})
        disabled_list = list(plugins_cfg.get("disabled") or [])
        if "hermes-waltz" not in disabled_list:
            disabled_list.append("hermes-waltz")
        plugins_cfg["disabled"] = disabled_list
        profile.config_path.write_text(safe_dump(cfg, sort_keys=False), encoding="utf-8")

        refused_resp = client.get("/api/plugins/hermes-waltz/overview")
        assert refused_resp.status_code in (403, 404), (
            f"Expected upstream runtime gate refusal when plugin disabled, got "
            f"{refused_resp.status_code}: {refused_resp.text}"
        )

        evidence_recorder.record(
            "test_06_webapp_api",
            {
                "db_path": str(db_path),
                "run_id": run_id,
                "overview_ok": True,
                "skills_ok": True,
                "route_put_readback_ok": True,
                "timer_crud_ok": True,
                "run_detail_ok": True,
                "manual_wake_queued": True,
                "unknown_route_status": not_found.status_code,
                "invalid_put_status": bad_put.status_code,
                "runtime_disabled_status": refused_resp.status_code,
            },
        )
    finally:
        client.close()
        _clear_mounted_waltz_routes(web_server.app)


@pytest.mark.webapp
def test_06_webapp_sidebar_desktop_plugin_discovery_and_read(
    compat_config: CompatConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Verify upstream /api/desktop-plugins/* discovers and serves hermes-waltz desktop/plugin.js."""
    profile = create_isolated_profile(
        tmp_path / "webapp-sidebar",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
        allow_gateway_injection=True,
    )
    monkeypatch.chdir(profile.home_dir)
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

    from hermes_cli import web_server
    from starlette.testclient import TestClient

    for key, value in (
        ("auth_required", False),
        ("bound_host", None),
        ("ui_surface", "webapp"),
    ):
        monkeypatch.setattr(web_server.app.state, key, value, raising=False)

    client = TestClient(web_server.app)
    client.headers[web_server._SESSION_HEADER_NAME] = web_server._SESSION_TOKEN
    try:
        root_resp = client.get("/api/desktop-plugins/root")
        assert root_resp.status_code == 200, root_resp.text
        root_path = Path(root_resp.json()["root"])
        assert root_path.resolve().is_relative_to(profile.hermes_home.resolve()), (
            f"desktop-plugins root escaped isolated HERMES_HOME: {root_path}"
        )

        list_root = client.get("/api/desktop-plugins/list", params={"path": str(root_path)})
        assert list_root.status_code == 200, list_root.text
        folders = {entry["name"]: entry for entry in list_root.json()["entries"]}
        assert "hermes-waltz" in folders and folders["hermes-waltz"]["isDirectory"] is True

        plugin_dir = folders["hermes-waltz"]["path"]
        list_plugin = client.get("/api/desktop-plugins/list", params={"path": plugin_dir})
        assert list_plugin.status_code == 200, list_plugin.text
        files = {entry["name"]: entry["path"] for entry in list_plugin.json()["entries"]}
        assert "plugin.js" in files
        assert ".hermes-package.json" in files

        read_js = client.get("/api/desktop-plugins/read", params={"path": files["plugin.js"]})
        assert read_js.status_code == 200, read_js.text
        js_payload = read_js.json()
        assert js_payload["truncated"] is False
        repo_plugin_js = (compat_config.waltz_repo / "desktop" / "plugin.js").read_text(
            encoding="utf-8"
        )
        assert js_payload["text"] == repo_plugin_js

        read_marker = client.get(
            "/api/desktop-plugins/read",
            params={"path": files[".hermes-package.json"]},
        )
        assert read_marker.status_code == 200, read_marker.text
        marker = json.loads(read_marker.json()["text"])
        assert marker["package"] == "hermes-waltz"

        # Negative control 1: traversal / non-plugin file must be refused with 404.
        traversal = client.get(
            "/api/desktop-plugins/read",
            params={"path": str(root_path / ".." / "config.yaml")},
        )
        assert traversal.status_code == 404

        # Negative control 2: headless 'serve' surface must not expose /api/desktop-plugins/*.
        monkeypatch.setattr(web_server.app.state, "ui_surface", "serve", raising=False)
        serve_refusal = client.get("/api/desktop-plugins/root")
        assert serve_refusal.status_code == 404

        # Optional Node ESM syntax check on the served desktop/plugin.js copy.
        node_bin = shutil.which("node")
        node_syntax_ok: bool | None = None
        if node_bin is not None:
            served_copy = Path(files["plugin.js"])
            check = subprocess.run(
                [node_bin, "--input-type=module", "--check"],
                input=served_copy.read_text(encoding="utf-8"),
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            assert check.returncode == 0, (
                f"Served desktop/plugin.js failed Node ESM syntax check: {check.stderr}"
            )
            node_syntax_ok = True

        evidence_recorder.record(
            "test_06_webapp_sidebar",
            {
                "desktop_plugins_root": str(root_path),
                "discovered_plugin": "hermes-waltz",
                "plugin_js_bytes": js_payload["byteSize"],
                "plugin_js_matches_repo": True,
                "package_marker_package": marker["package"],
                "traversal_status": traversal.status_code,
                "serve_surface_status": serve_refusal.status_code,
                "node_esm_syntax_checked": node_syntax_ok is True,
                "browser_dom_rendering_tested": False,
            },
        )
        evidence_recorder.notes["webapp_coverage_boundary"] = (
            "Server-side FastAPI mounting (/api/plugins/hermes-waltz/*) and desktop-plugin "
            "reconciliation/discovery/serving (/api/desktop-plugins/*) verified against upstream "
            "hermes_cli.web_server.app; live headless browser DOM rendering of desktop/plugin.js "
            "is NOT exercised."
        )
    finally:
        client.close()


def _create_secondary_profile(
    root_hermes_home: Path,
    name: str,
    *,
    waltz_repo: Path,
    launcher_path: Path,
    enable_waltz: bool,
) -> Path:
    """Create a named Hermes profile directory under ``<root>/profiles/<name>``."""
    from hermes_yaml import safe_dump

    profile_home = root_hermes_home / "profiles" / name
    for d in (
        profile_home,
        profile_home / "sessions",
        profile_home / "cron",
        profile_home / "memories",
        profile_home / "skills",
        profile_home / "plugins",
    ):
        d.mkdir(parents=True, exist_ok=True)

    plugin_dir = profile_home / "plugins" / "hermes-waltz"
    if plugin_dir.exists() or plugin_dir.is_symlink():
        if plugin_dir.is_symlink():
            plugin_dir.unlink()
        else:
            shutil.rmtree(plugin_dir)
    plugin_dir.symlink_to(waltz_repo, target_is_directory=True)

    cfg: dict[str, Any] = {
        "security": {"allow_lazy_installs": False},
        "plugins": {
            "isolation": "in_process",
            "enabled": ["hermes-waltz"] if enable_waltz else [],
            "disabled": [] if enable_waltz else ["hermes-waltz"],
            "entries": {
                "hermes-waltz": {
                    "enabled": bool(enable_waltz),
                    "allow_gateway_injection": True,
                    "config": {
                        "tick_interval_sec": 3600.0,
                        "hermes_bin": str(launcher_path),
                    },
                }
            },
        },
        "tools": {"connectors": {"enabled": False}},
    }
    (profile_home / "config.yaml").write_text(safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return profile_home


def _shutdown_all_plugin_hosts() -> None:
    """Stop any per-profile plugin host subprocesses and clear cached profile plugin state."""
    import hermes_cli.plugins as plugins_mod

    known = getattr(plugins_mod, "_known_plugin_managers", None)
    managers = list(known()) if callable(known) else []
    for mgr in managers:
        host = getattr(mgr, "_plugin_host_instance", None)
        if host is not None:
            with suppress(Exception):
                host.shutdown()
    reset_managers = getattr(plugins_mod, "_reset_plugin_managers_for_tests", None)
    if callable(reset_managers):
        with suppress(Exception):
            reset_managers()

    try:
        from hermes_cli import web_server_plugin_profiles as wspp
    except ImportError:
        return
    with wspp._profile_plugins_lock:
        wspp._profile_plugins.clear()
        wspp._unknown_plugins.clear()


@pytest.mark.webapp
def test_06_webapp_multi_profile_routing_and_host_isolation(
    compat_config: CompatConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Authenticated loopback requests route A in-process and B via its own plugin host."""
    import httpx
    import uvicorn

    profile_a = create_isolated_profile(
        tmp_path / "webapp-multi-profile",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
        allow_gateway_injection=True,
    )
    profile_b_home = _create_secondary_profile(
        profile_a.hermes_home,
        "work",
        waltz_repo=compat_config.waltz_repo,
        launcher_path=profile_a.launcher_path,
        enable_waltz=True,
    )
    _create_secondary_profile(
        profile_a.hermes_home,
        "disabled-prof",
        waltz_repo=compat_config.waltz_repo,
        launcher_path=profile_a.launcher_path,
        enable_waltz=False,
    )

    monkeypatch.chdir(profile_a.home_dir)
    reset_hermes_inprocess_state(profile_a.hermes_home, profile_a.home_dir)
    _shutdown_all_plugin_hosts()

    db_a, _ = _seed_isolated_waltz_db(
        profile_a.hermes_home,
        route_id="shared",
        session_key="agent:main:discord:dm:profile-a",
        triage_instructions="PROFILE_A_INSTRUCTIONS",
        data_subdir="agent-plugin-hermes-waltz-a",
    )
    db_b, _ = _seed_isolated_waltz_db(
        profile_b_home,
        route_id="shared",
        session_key="agent:main:discord:dm:profile-b",
        triage_instructions="PROFILE_B_INSTRUCTIONS",
        data_subdir="agent-plugin-hermes-waltz-b",
    )

    from hermes_cli import plugins as plugins_mod
    from hermes_cli import web_server

    _clear_mounted_waltz_routes(web_server.app)
    port = find_free_loopback_port()
    for key, value in (
        ("auth_required", False),
        ("bound_host", "127.0.0.1"),
        ("ui_surface", "webapp"),
    ):
        monkeypatch.setattr(web_server.app.state, key, value, raising=False)

    uv_config = uvicorn.Config(
        web_server.app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(uv_config)
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    server_thread = threading.Thread(target=server.run, name="compat-webapp-loopback", daemon=True)
    server_thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 15.0
    while not server.started:
        assert server_thread.is_alive(), "Loopback uvicorn server exited before startup"
        if time.monotonic() >= deadline:
            server.should_exit = True
            server_thread.join(timeout=5.0)
            pytest.fail("Timed out waiting for loopback web_server.app startup")
        time.sleep(0.05)

    unauth_client = httpx.Client(base_url=base_url, timeout=30.0)
    client = httpx.Client(
        base_url=base_url,
        headers={web_server._SESSION_HEADER_NAME: web_server._SESSION_TOKEN},
        timeout=30.0,
    )
    try:
        # 1. Negative control: unauthenticated loopback request is rejected with 401.
        unauth_resp = unauth_client.get("/api/plugins/hermes-waltz/overview")
        assert unauth_resp.status_code == 401, unauth_resp.text

        # 2. Launch profile A (default) serves A's DB in-process.
        resp_a = client.get("/api/plugins/hermes-waltz/overview")
        assert resp_a.status_code == 200, resp_a.text
        data_a = resp_a.json()
        assert Path(data_a["db_path"]).resolve() == db_a.resolve()
        assert len(data_a["routes"]) == 1
        assert data_a["routes"][0]["route"]["route_id"] == "shared"
        assert data_a["routes"][0]["route"]["session_key"] == "agent:main:discord:dm:profile-a"
        assert (
            data_a["routes"][0]["route"]["settings"]["triage_instructions"]
            == "PROFILE_A_INSTRUCTIONS"
        )

        # 3. Secondary profile B ("work") routes through Hermes profile routing into B's
        #    separate plugin-host subprocess and serves B's DB without relying on gateway ContextVars.
        resp_b = client.get("/api/plugins/hermes-waltz/overview", params={"profile": "work"})
        assert resp_b.status_code == 200, resp_b.text
        data_b = resp_b.json()
        assert Path(data_b["db_path"]).resolve() == db_b.resolve()
        assert Path(data_b["db_path"]).resolve() != db_a.resolve()
        assert len(data_b["routes"]) == 1
        assert data_b["routes"][0]["route"]["route_id"] == "shared"
        assert data_b["routes"][0]["route"]["session_key"] == "agent:main:discord:dm:profile-b"
        assert (
            data_b["routes"][0]["route"]["settings"]["triage_instructions"]
            == "PROFILE_B_INSTRUCTIONS"
        )

        # Confirm B was actually served by a separate live plugin host pinned to B's home.
        from hermes_constants import hermes_home_key

        key_b = hermes_home_key(profile_b_home)
        mgr_b = plugins_mod._plugin_managers_by_home.get(key_b)
        assert mgr_b is not None, (
            "Expected Hermes to create a dedicated PluginManager for profile B"
        )
        host_b = getattr(mgr_b, "_plugin_host_instance", None)
        assert host_b is not None, "Expected secondary profile B to run in its own PluginHost"
        assert host_b.alive, "Expected secondary profile B PluginHost subprocess to be alive"
        assert host_b.home.resolve() == profile_b_home.resolve()
        assert host_b.pid is not None and host_b.pid != os.getpid()

        # 4. Probe /p/<profile>/ Webapp prefix if supported by the target Hermes version;
        #    never allow it to fall back to A's DB.
        p_prefix_resp = client.get("/p/work/api/plugins/hermes-waltz/overview")
        p_prefix_supported = False
        if p_prefix_resp.status_code == 200 and "application/json" in p_prefix_resp.headers.get(
            "content-type", ""
        ):
            p_data = p_prefix_resp.json()
            assert Path(p_data["db_path"]).resolve() == db_b.resolve()
            p_prefix_supported = True
        else:
            assert str(db_a.resolve()) not in p_prefix_resp.text
            assert "PROFILE_A_INSTRUCTIONS" not in p_prefix_resp.text

        # 5. B-only route update and B-only manual wake mutate ONLY B's DB, leaving A untouched.
        put_b = client.put(
            "/api/plugins/hermes-waltz/routes/shared",
            params={"profile": "work"},
            json={
                "poll_interval_sec": 333,
                "triage_instructions": "UPDATED_ONLY_IN_B",
            },
        )
        assert put_b.status_code == 200, put_b.text
        assert put_b.json()["ok"] is True
        assert put_b.json()["route"]["poll_interval_sec"] == 333

        wake_b = client.post(
            "/api/plugins/hermes-waltz/routes/shared/wake",
            params={"profile": "work"},
        )
        assert wake_b.status_code == 200, wake_b.text
        assert wake_b.json() == {"ok": True, "queued": True}

        with WaltzStore(db_a) as store_a, WaltzStore(db_b) as store_b:
            route_a = store_a.get_route("shared")
            route_b = store_b.get_route("shared")
            assert route_a is not None and route_b is not None
            assert route_a.poll_interval_sec == 600
            assert route_a.settings.get("triage_instructions") == "PROFILE_A_INSTRUCTIONS"
            assert store_a.consume_manual_wake("shared") is False

            assert route_b.poll_interval_sec == 333
            assert route_b.settings.get("triage_instructions") == "UPDATED_ONLY_IN_B"
            assert store_b.consume_manual_wake("shared") is True

        # 6. Unknown profile is denied (404) and never falls back to A's DB.
        unknown_get = client.get(
            "/api/plugins/hermes-waltz/overview",
            params={"profile": "does-not-exist"},
        )
        assert unknown_get.status_code == 404, unknown_get.text
        assert str(db_a.resolve()) not in unknown_get.text

        unknown_wake = client.post(
            "/api/plugins/hermes-waltz/routes/shared/wake",
            params={"profile": "does-not-exist"},
        )
        assert unknown_wake.status_code == 404, unknown_wake.text

        # 7. Disabled profile is denied (403/404) and never falls back to A's DB.
        disabled_get = client.get(
            "/api/plugins/hermes-waltz/overview",
            params={"profile": "disabled-prof"},
        )
        assert disabled_get.status_code in (403, 404), disabled_get.text
        assert str(db_a.resolve()) not in disabled_get.text

        disabled_wake = client.post(
            "/api/plugins/hermes-waltz/routes/shared/wake",
            params={"profile": "disabled-prof"},
        )
        assert disabled_wake.status_code in (403, 404), disabled_wake.text

        with WaltzStore(db_a) as store_a:
            assert store_a.consume_manual_wake("shared") is False

        evidence_recorder.record(
            "test_06_webapp_multi_profile_routing",
            {
                "db_a": str(db_a),
                "db_b": str(db_b),
                "secondary_host_home": str(host_b.home),
                "secondary_host_pid_distinct": host_b.pid != os.getpid(),
                "p_prefix_supported": p_prefix_supported,
                "p_prefix_status": p_prefix_resp.status_code,
                "b_only_mutation_isolated": True,
                "unknown_profile_status": unknown_get.status_code,
                "disabled_profile_status": disabled_get.status_code,
            },
        )
    finally:
        client.close()
        unauth_client.close()
        server.should_exit = True
        server_thread.join(timeout=8.0)
        _shutdown_all_plugin_hosts()
        _clear_mounted_waltz_routes(web_server.app)
