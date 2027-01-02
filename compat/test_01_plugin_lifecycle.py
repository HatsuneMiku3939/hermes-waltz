"""Acceptance Test 1: Release CLI validation, plugin load, 11 tools + skill, scheduler unload, and session bind."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from compat.harness import (
    CompatConfig,
    EvidenceRecorder,
    create_isolated_profile,
    reset_hermes_inprocess_state,
)

EXPECTED_TOOLS = frozenset(
    {
        "waltz_bind",
        "waltz_status",
        "waltz_followup",
        "waltz_wake_now",
        "waltz_configure",
        "waltz_record_triage",
        "waltz_get_wake_payload",
        "waltz_list_inbox",
        "waltz_preview_triage",
        "waltz_health",
        "waltz_explain_item",
    }
)

# Known upstream seam gaps already tracked in docs/upstream-issue-candidates.md.
# No other file (especially waltz/kernel/ or compat/harness/) may introduce Rule 9 warnings.
KNOWN_RULE_9_SEAM_FILES = frozenset(
    {
        "waltz/hermes_adapter/connector_port.py",
        "waltz/hermes_adapter/profile_scope.py",
    }
)
# Hermes v1.0.8 predates agent.estop:check_paused in plugin_api.json; v1.1.0+ must stay warning-free.
LEGACY_V108_RULE_9_SEAM_FILES = frozenset(
    {
        "waltz/hermes_adapter/scheduler_runner.py",
    }
)
_RULE_9_FILE_RE = re.compile(r"([A-Za-z0-9_./-]+\.py):\d+")


def test_01_cli_validates_plugin_and_rejects_broken_manifest(
    compat_config: CompatConfig,
    tmp_path: Path,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """[SEC-AC-005] Actual pinned release CLI validates hermes-waltz and rejects an invalid manifest."""
    profile = create_isolated_profile(
        tmp_path / "cli-validate",
        config=compat_config,
        install_plugin=False,
        enable_plugin=False,
    )

    valid_proc = subprocess.run(
        [str(profile.launcher_path), "plugins", "validate", str(compat_config.waltz_repo)],
        env=profile.env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert valid_proc.returncode == 0, (
        f"hermes plugins validate failed (code={valid_proc.returncode}):\n"
        f"STDOUT:\n{valid_proc.stdout}\nSTDERR:\n{valid_proc.stderr}"
    )
    assert "Validation passed." in valid_proc.stdout
    assert "declared tools" in valid_proc.stdout
    combined = f"{valid_proc.stdout}\n{valid_proc.stderr}"
    combined_lower = combined.lower()
    has_rule_9_warning = (
        "catalog rule 9" in combined_lower
        or "private core imports" in combined_lower
        or "private core attribute access" in combined_lower
    )
    rule_9_files = set(_RULE_9_FILE_RE.findall(combined))
    allowed_rule_9_files = set(KNOWN_RULE_9_SEAM_FILES)
    if compat_config.hermes_tag == "v1.0.8":
        allowed_rule_9_files |= LEGACY_V108_RULE_9_SEAM_FILES
    unexpected_rule_9_files = sorted(rule_9_files - allowed_rule_9_files)
    assert not unexpected_rule_9_files, (
        f"hermes plugins validate emitted unexpected Catalog Rule 9 warning(s) in "
        f"{unexpected_rule_9_files}:\nSTDOUT:\n{valid_proc.stdout}\nSTDERR:\n{valid_proc.stderr}"
    )

    # Negative control: an invalid plugin manifest must be rejected by the release CLI.
    broken_dir = tmp_path / "broken-plugin"
    broken_dir.mkdir(parents=True, exist_ok=True)
    (broken_dir / "plugin.yaml").write_text("name: ''\nversion: 123\n", encoding="utf-8")
    broken_proc = subprocess.run(
        [str(profile.launcher_path), "plugins", "validate", str(broken_dir)],
        env=profile.env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert broken_proc.returncode != 0, (
        "Negative control failed: invalid plugin.yaml unexpectedly passed validation"
    )

    evidence_recorder.record(
        "test_01_cli_validate",
        {
            "valid_exit": valid_proc.returncode,
            "broken_exit": broken_proc.returncode,
            "has_private_import_warning": has_rule_9_warning,
        },
    )


def test_01_plugin_load_registrations_session_bind_and_clean_unload(
    compat_config: CompatConfig,
    tmp_path: Path,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Real PluginManager discovery, 11 tools + operator skill, session context bind, and clean unload."""
    profile = create_isolated_profile(
        tmp_path / "lifecycle",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
    )
    reset_hermes_inprocess_state(profile.hermes_home, profile.home_dir)

    import gateway.session_context as session_context
    import hermes_cli.plugins as plugins_mod
    from tools.registry import registry

    plugins_mod._plugin_manager = plugins_mod.PluginManager(scope_key=str(profile.hermes_home))
    plugins_mod.discover_plugins(force=True)
    manager = plugins_mod.get_plugin_manager()

    try:
        assert "hermes-waltz" in manager._plugins, (
            f"hermes-waltz not loaded; loaded plugins: {sorted(manager._plugins)}"
        )

        # Verify all 11 Waltz tools are registered in the real upstream tool registry.
        registered_tools = {name for name in EXPECTED_TOOLS if registry.get_entry(name) is not None}
        assert registered_tools == EXPECTED_TOOLS, (
            f"Missing registered Waltz tools: {EXPECTED_TOOLS - registered_tools}"
        )

        # Verify bundled operator skill registration.
        assert "hermes-waltz:operator" in manager._plugin_skills, (
            f"Operator skill missing; registered skills: {sorted(manager._plugin_skills)}"
        )
        skill_entry = manager._plugin_skills["hermes-waltz:operator"]
        assert (
            Path(skill_entry["path"]).resolve()
            == (compat_config.waltz_repo / "skills" / "hermes-waltz" / "SKILL.md").resolve()
        )

        # Verify background scheduler started (daemon thread when outside an event loop).
        loaded_entry = manager._plugins["hermes-waltz"]
        # Retrieve runtime instance from the bound handler on waltz_bind.
        bind_entry = registry.get_entry("waltz_bind")
        assert bind_entry is not None
        runtime = getattr(bind_entry.handler, "__self__", None)
        assert runtime is not None, "Could not inspect WaltzPluginRuntime from waltz_bind handler"
        scheduler_thread = runtime._scheduler_thread
        assert scheduler_thread is not None and scheduler_thread.is_alive(), (
            "Expected waltz-scheduler daemon thread to be alive after plugin register()"
        )

        # Negative control: binding without session context and without explicit session_key is rejected.
        session_context.reset_session_vars()
        missing_raw = registry.dispatch(
            "waltz_bind",
            {"route_id": "no-context", "seed": False},
        )
        missing_resp = json.loads(missing_raw) if isinstance(missing_raw, str) else missing_raw
        assert missing_resp["ok"] is False
        assert missing_resp["error"] == "SESSION_KEY_REQUIRED"

        # Positive path: real session_context binds without explicit session_key and preserves cwd.
        tokens = session_context.set_session_vars(
            platform="discord",
            chat_id="compat-42",
            chat_type="dm",
            user_id="compat-42",
            session_key="discord:dm:compat-42",
            cwd=str(profile.workspace_dir),
        )
        try:
            bind_raw = registry.dispatch(
                "waltz_bind",
                {"route_id": "personal", "seed": False},
            )
        finally:
            session_context.clear_session_vars(tokens)

        bind_resp = json.loads(bind_raw) if isinstance(bind_raw, str) else bind_raw
        assert bind_resp["ok"] is True, f"waltz_bind failed: {bind_resp}"
        assert bind_resp["session_key"] == "discord:dm:compat-42"
        assert bind_resp["workspace_dir"] == str(profile.workspace_dir)

        # Verify status via real registry dispatch reads persisted SQLite state.
        status_raw = registry.dispatch("waltz_status", {"route_id": "personal"})
        status_resp = json.loads(status_raw) if isinstance(status_raw, str) else status_raw
        assert status_resp["ok"] is True
        assert status_resp["route"]["session_key"] == "discord:dm:compat-42"
        assert status_resp["route"]["settings"]["workspace_dir"] == str(profile.workspace_dir)

        # Clean unload stops scheduler, closes SQLite, and removes tools and skill.
        unloaded = manager.unload(loaded_entry)
        assert unloaded is True
        assert runtime._stopped is True
        assert not scheduler_thread.is_alive(), "Scheduler thread remained alive after unload"
        for tool_name in EXPECTED_TOOLS:
            assert registry.get_entry(tool_name) is None, (
                f"Tool {tool_name} remained registered after unload"
            )
        assert "hermes-waltz:operator" not in manager._plugin_skills

        evidence_recorder.record(
            "test_01_lifecycle",
            {
                "tools_registered": sorted(registered_tools),
                "skill_registered": "hermes-waltz:operator",
                "bound_session_key": bind_resp["session_key"],
                "preserved_workspace_dir": bind_resp["workspace_dir"],
                "missing_context_error": missing_resp["error"],
                "unloaded_cleanly": True,
            },
        )
    finally:
        manager.unload(None)
        session_context.reset_session_vars()


def test_01_multi_profile_lifecycle_isolation(
    compat_config: CompatConfig,
    tmp_path: Path,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Two distinct profiles loaded via real per-home PluginManagers stay isolated through unload."""
    from hermes_yaml import safe_dump

    from waltz.hermes_adapter.db_path import resolve_active_db_path
    from waltz.kernel.store import WaltzStore

    profile_a = create_isolated_profile(
        tmp_path / "multi-lifecycle",
        config=compat_config,
        install_plugin=True,
        enable_plugin=True,
    )

    # Create secondary profile B nested under A/profiles/work (Hermes multiplexed profile layout).
    profile_b_home = profile_a.hermes_home / "profiles" / "work"
    profile_b_workspace = tmp_path / "multi-lifecycle" / "workspace-work"
    for d in (
        profile_b_home,
        profile_b_workspace,
        profile_b_home / "sessions",
        profile_b_home / "cron",
        profile_b_home / "memories",
        profile_b_home / "skills",
        profile_b_home / "plugins",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (profile_b_home / "plugins" / "hermes-waltz").symlink_to(
        compat_config.waltz_repo,
        target_is_directory=True,
    )
    cfg_b = {
        "security": {"allow_lazy_installs": False},
        "plugins": {
            "isolation": "in_process",
            "enabled": ["hermes-waltz"],
            "disabled": [],
            "entries": {
                "hermes-waltz": {
                    "enabled": True,
                    "allow_gateway_injection": True,
                    "config": {
                        "tick_interval_sec": 3600.0,
                        "hermes_bin": str(profile_a.launcher_path),
                    },
                }
            },
        },
        "tools": {"connectors": {"enabled": False}},
    }
    (profile_b_home / "config.yaml").write_text(safe_dump(cfg_b, sort_keys=False), encoding="utf-8")

    reset_hermes_inprocess_state(profile_a.hermes_home, profile_a.home_dir)

    import agent.secret_scope as secret_scope
    import gateway.session_context as session_context
    import hermes_cli.plugins as plugins_mod
    import hermes_constants
    from tools.registry import registry

    reset_managers = getattr(plugins_mod, "_reset_plugin_managers_for_tests", None)
    if callable(reset_managers):
        reset_managers()

    manager_a = None
    manager_b = None
    try:
        # 1. Load hermes-waltz on launch profile A through the real per-home PluginManager.
        plugins_mod.discover_plugins(force=True)
        manager_a = plugins_mod.get_plugin_manager()
        assert "hermes-waltz" in manager_a._plugins

        bind_entry_a = registry.get_entry("waltz_bind", scope=manager_a.scope_key)
        assert bind_entry_a is not None
        runtime_a = getattr(bind_entry_a.handler, "__self__", None)
        assert runtime_a is not None
        thread_a = runtime_a._scheduler_thread
        assert thread_a is not None and thread_a.is_alive()

        # 2. Load hermes-waltz on secondary profile B under task-local multiplex + home override.
        home_tok = hermes_constants.set_hermes_home_override(str(profile_b_home))
        mux_tok = secret_scope.set_multiplex_context(True)
        try:
            plugins_mod.discover_plugins(force=True)
            manager_b = plugins_mod.get_plugin_manager()
            assert manager_b is not manager_a
            assert "hermes-waltz" in manager_b._plugins

            bind_entry_b = registry.get_entry("waltz_bind", scope=manager_b.scope_key)
            assert bind_entry_b is not None
            runtime_b = getattr(bind_entry_b.handler, "__self__", None)
            assert runtime_b is not None
            assert runtime_b is not runtime_a
            thread_b = runtime_b._scheduler_thread
            assert thread_b is not None and thread_b.is_alive()
            assert thread_b is not thread_a
        finally:
            secret_scope.reset_multiplex_context(mux_tok)
            hermes_constants.reset_hermes_home_override(home_tok)

        # 3. Verify independent waltz.db files strictly under each owner's plugin storage.
        db_a = runtime_a.db_path.resolve()
        db_b = runtime_b.db_path.resolve()
        assert db_a != db_b
        assert (
            db_a == (profile_a.hermes_home / "plugin-data" / "hermes-waltz" / "waltz.db").resolve()
        )
        assert db_b == (profile_b_home / "plugin-data" / "hermes-waltz" / "waltz.db").resolve()
        assert resolve_active_db_path(hermes_home=profile_a.hermes_home) == db_a
        assert resolve_active_db_path(hermes_home=profile_b_home) == db_b

        # 4. Bind identical route_id="shared" on both profiles via real tool registry dispatch.
        tok_a = session_context.set_session_vars(
            platform="discord",
            chat_id="multi-a",
            chat_type="dm",
            user_id="multi-a",
            session_key="discord:dm:compat-profile-a",
            cwd=str(profile_a.workspace_dir),
        )
        try:
            bind_a_raw = registry.dispatch(
                "waltz_bind",
                {"route_id": "shared", "seed": False},
                scope=manager_a.scope_key,
            )
        finally:
            session_context.clear_session_vars(tok_a)
        bind_a_resp = json.loads(bind_a_raw) if isinstance(bind_a_raw, str) else bind_a_raw
        assert bind_a_resp["ok"] is True
        assert bind_a_resp["session_key"] == "discord:dm:compat-profile-a"

        home_tok = hermes_constants.set_hermes_home_override(str(profile_b_home))
        mux_tok = secret_scope.set_multiplex_context(True)
        tok_b = session_context.set_session_vars(
            platform="discord",
            chat_id="multi-b",
            chat_type="dm",
            user_id="multi-b",
            session_key="discord:dm:compat-profile-b",
            cwd=str(profile_b_workspace),
        )
        try:
            bind_b_raw = registry.dispatch(
                "waltz_bind",
                {"route_id": "shared", "seed": False},
                scope=manager_b.scope_key,
            )
            followup_b_raw = registry.dispatch(
                "waltz_followup",
                {"route_id": "shared", "title": "Work profile reminder", "delay": "30m"},
                scope=manager_b.scope_key,
            )
        finally:
            session_context.clear_session_vars(tok_b)
            secret_scope.reset_multiplex_context(mux_tok)
            hermes_constants.reset_hermes_home_override(home_tok)
        bind_b_resp = json.loads(bind_b_raw) if isinstance(bind_b_raw, str) else bind_b_raw
        followup_b_resp = (
            json.loads(followup_b_raw) if isinstance(followup_b_raw, str) else followup_b_raw
        )
        assert bind_b_resp["ok"] is True
        assert bind_b_resp["session_key"] == "discord:dm:compat-profile-b"
        assert followup_b_resp["ok"] is True

        # Verify SQLite isolation directly on disk.
        with WaltzStore(db_a) as store_a, WaltzStore(db_b) as store_b:
            route_a = store_a.get_route("shared")
            route_b = store_b.get_route("shared")
            assert route_a is not None and route_a.session_key == "discord:dm:compat-profile-a"
            assert route_b is not None and route_b.session_key == "discord:dm:compat-profile-b"
            assert store_a.list_timers("shared", status="pending") == []
            assert len(store_b.list_timers("shared", status="pending")) == 1

        # 5. Unload profile A; verify A stops cleanly while profile B stays intact and callable.
        unloaded_a = manager_a.unload(manager_a._plugins["hermes-waltz"])
        assert unloaded_a is True
        assert runtime_a._stopped is True
        assert not thread_a.is_alive()
        for tool_name in EXPECTED_TOOLS:
            assert registry.get_entry(tool_name, scope=manager_a.scope_key) is None

        assert runtime_b._stopped is False
        assert thread_b.is_alive()
        for tool_name in EXPECTED_TOOLS:
            assert registry.get_entry(tool_name, scope=manager_b.scope_key) is not None

        home_tok = hermes_constants.set_hermes_home_override(str(profile_b_home))
        mux_tok = secret_scope.set_multiplex_context(True)
        try:
            status_b_raw = registry.dispatch(
                "waltz_status",
                {"route_id": "shared"},
                scope=manager_b.scope_key,
            )
        finally:
            secret_scope.reset_multiplex_context(mux_tok)
            hermes_constants.reset_hermes_home_override(home_tok)
        status_b = json.loads(status_b_raw) if isinstance(status_b_raw, str) else status_b_raw
        assert status_b["ok"] is True
        assert status_b["route"]["session_key"] == "discord:dm:compat-profile-b"
        assert len(status_b["active_timers"]) == 1

        evidence_recorder.record(
            "test_01_multi_profile_lifecycle",
            {
                "db_a": str(db_a),
                "db_b": str(db_b),
                "distinct_managers": True,
                "distinct_schedulers": True,
                "unload_a_preserved_b": True,
            },
        )
    finally:
        if manager_b is not None:
            manager_b.unload(None)
        if manager_a is not None:
            manager_a.unload(None)
        if callable(reset_managers):
            reset_managers()
        session_context.reset_session_vars()
