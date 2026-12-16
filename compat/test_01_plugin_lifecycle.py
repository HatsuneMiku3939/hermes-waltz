"""Acceptance Test 1: Release CLI validation, plugin load, 6 tools + skill, scheduler unload, and session bind."""

from __future__ import annotations

import json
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
    }
)


def test_01_cli_validates_plugin_and_rejects_broken_manifest(
    compat_config: CompatConfig,
    tmp_path: Path,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Actual pinned release CLI validates hermes-waltz and rejects an invalid manifest."""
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
            "has_private_import_warning": "private core imports" in valid_proc.stdout,
        },
    )


def test_01_plugin_load_registrations_session_bind_and_clean_unload(
    compat_config: CompatConfig,
    tmp_path: Path,
    evidence_recorder: EvidenceRecorder,
) -> None:
    """Real PluginManager discovery, 6 tools + operator skill, session context bind, and clean unload."""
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

        # Verify all 6 Waltz tools are registered in the real upstream tool registry.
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
