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
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from compat.harness import (
    CompatConfig,
    EvidenceRecorder,
    create_isolated_profile,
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


def _seed_isolated_waltz_db(hermes_home: Path) -> tuple[Path, int]:
    """Create a real Waltz SQLite DB with one bound route and one recorded wake run."""
    data_dir = hermes_home / "plugin-data" / "agent-plugin-hermes-waltz-compat"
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

    with WaltzStore(db_path) as store:
        kernel = WaltzKernel(store, sources_by_route={"personal": [source]}, clock=clock)
        kernel.bind_route(
            RouteConfig(
                route_id="personal",
                session_key="agent:main:discord:dm:42",
                sources=("gmail",),
                poll_interval_sec=600,
                daily_brief_time=None,
                timezone="UTC",
                settings={"triage_mode": "light"},
            ),
            seed=True,
        )
        runs, total = store.list_runs("personal", limit=5, offset=0)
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
