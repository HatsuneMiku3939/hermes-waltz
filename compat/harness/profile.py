"""Isolated Hermes profile provisioning, clean env builder, and in-process state reset."""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from compat.harness.config import (
    _SAFE_PASSTHROUGH_VARS,
    WALTZ_REPO_ROOT,
    CompatConfig,
)


def build_clean_env(
    *,
    home_dir: Path,
    hermes_home: Path,
    hermes_src: Path,
    waltz_repo: Path = WALTZ_REPO_ROOT,
    extra: dict[str, str] | None = None,
    include_system_path: bool = True,
) -> dict[str, str]:
    """Construct a clean, deterministic subprocess environment with zero live leaks."""
    env: dict[str, str] = {}
    for key in _SAFE_PASSTHROUGH_VARS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val

    # Deliberately minimal PATH that excludes ~/.hermes/* or ambient venvs.
    base_path = "/usr/local/bin:/usr/bin:/bin" if include_system_path else "/usr/bin:/bin"
    xdg_root = home_dir / ".xdg"
    lock_dir = home_dir / "gateway-locks"
    relay_plugins = home_dir / "relay-plugins.toml"
    if not relay_plugins.exists():
        relay_plugins.parent.mkdir(parents=True, exist_ok=True)
        relay_plugins.write_text(
            "version = 1\n\n[plugins.policy.defaults]\nallowed = false\n",
            encoding="utf-8",
        )

    env.update(
        {
            "PATH": base_path,
            "HOME": str(home_dir),
            "USERPROFILE": str(home_dir),
            "XDG_CONFIG_HOME": str(xdg_root / "config"),
            "XDG_STATE_HOME": str(xdg_root / "state"),
            "XDG_DATA_HOME": str(xdg_root / "data"),
            "XDG_CACHE_HOME": str(xdg_root / "cache"),
            "TMPDIR": str(home_dir / "tmp"),
            "HERMES_HOME": str(hermes_home),
            "HERMES_DISABLE_LAZY_INSTALLS": "1",
            "HERMES_TEST_ISOLATION": str(hermes_home),
            "HERMES_GATEWAY_LOCK_DIR": str(lock_dir),
            "HERMES_NEMO_RELAY_PLUGINS_TOML": str(relay_plugins),
            "PYTHONPATH": f"{hermes_src}{os.pathsep}{waltz_repo}",
            "PYTHONUNBUFFERED": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "OLLAMA_NO_CLOUD": "1",
        }
    )
    (home_dir / "tmp").mkdir(parents=True, exist_ok=True)
    if extra:
        env.update(extra)
    return env


def create_hermes_launcher(
    launcher_path: Path,
    *,
    hermes_python: Path,
    hermes_src: Path,
    waltz_repo: Path,
    home_dir: Path,
    hermes_home: Path,
    extra_env: dict[str, str] | None = None,
) -> Path:
    """Create a test-only ``hermes`` launcher pinning exact interpreter, source, and HOME."""
    launcher_path.parent.mkdir(parents=True, exist_ok=True)
    clean_env = build_clean_env(
        home_dir=home_dir,
        hermes_home=hermes_home,
        hermes_src=hermes_src,
        waltz_repo=waltz_repo,
        extra=extra_env,
    )
    env_literal = json.dumps(clean_env, indent=2, sort_keys=True)
    script = (
        f"#!{hermes_python}\n"
        "import os\n"
        "import sys\n"
        "\n"
        f"PINNED_ENV = {env_literal}\n"
        "os.environ.clear()\n"
        "os.environ.update(PINNED_ENV)\n"
        f"os.execv({str(hermes_python)!r}, [{str(hermes_python)!r}, '-m', 'hermes_cli.main', *sys.argv[1:]])\n"
    )
    launcher_path.write_text(script, encoding="utf-8")
    launcher_path.chmod(launcher_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return launcher_path


@dataclass
class IsolatedHermesProfile:
    """Fresh, isolated HOME + HERMES_HOME + workspace + pinned test-only Hermes launcher."""

    root: Path
    home_dir: Path
    hermes_home: Path
    workspace_dir: Path
    plugin_dir: Path
    launcher_path: Path
    env: dict[str, str]
    config_path: Path


def create_isolated_profile(
    root: Path,
    *,
    config: CompatConfig,
    ollama_base_url: str | None = None,
    install_plugin: bool = True,
    enable_plugin: bool = True,
    allow_gateway_injection: bool = True,
    minimal_waltz_toolset: bool = True,
    connectors_enabled: bool = False,
    plugin_config: dict[str, Any] | None = None,
    extra_config: dict[str, Any] | None = None,
    extra_env: dict[str, str] | None = None,
) -> IsolatedHermesProfile:
    """Create a completely isolated Hermes profile with optional loopback Ollama wiring."""
    from hermes_yaml import safe_dump

    root.mkdir(parents=True, exist_ok=True)
    home_dir = root / "home"
    hermes_home = root / "hermes_home"
    workspace_dir = root / "workspace"
    for d in (
        home_dir,
        hermes_home,
        workspace_dir,
        hermes_home / "sessions",
        hermes_home / "cron",
        hermes_home / "memories",
        hermes_home / "skills",
        hermes_home / "plugins",
    ):
        d.mkdir(parents=True, exist_ok=True)

    plugin_dir = hermes_home / "plugins" / "hermes-waltz"
    if install_plugin:
        if plugin_dir.exists() or plugin_dir.is_symlink():
            if plugin_dir.is_symlink():
                plugin_dir.unlink()
            else:
                shutil.rmtree(plugin_dir)
        plugin_dir.symlink_to(config.waltz_repo, target_is_directory=True)

    launcher_path = create_hermes_launcher(
        root / "bin" / "hermes",
        hermes_python=config.hermes_python,
        hermes_src=config.hermes_src,
        waltz_repo=config.waltz_repo,
        home_dir=home_dir,
        hermes_home=hermes_home,
        extra_env=extra_env,
    )

    merged_plugin_cfg: dict[str, Any] = {
        "tick_interval_sec": 3600.0,
        "hermes_bin": str(launcher_path),
    }
    if plugin_config:
        merged_plugin_cfg.update(plugin_config)

    cfg_data: dict[str, Any] = {
        "security": {
            "allow_lazy_installs": False,
        },
        "plugins": {
            "isolation": "in_process",
            "enabled": ["hermes-waltz"] if enable_plugin else [],
            "disabled": [] if enable_plugin else ["hermes-waltz"],
            "entries": {
                "hermes-waltz": {
                    "enabled": bool(enable_plugin),
                    "allow_gateway_injection": bool(allow_gateway_injection),
                    "config": merged_plugin_cfg,
                }
            },
        },
        "tools": {
            "connectors": {
                "enabled": bool(connectors_enabled),
            }
        },
    }

    if minimal_waltz_toolset:
        cfg_data["platform_toolsets"] = {
            "cli": ["waltz"],
        }

    if ollama_base_url:
        cfg_data["model"] = {
            "provider": "custom",
            "default": config.ollama_model,
            "base_url": ollama_base_url,
            "api_key": "ollama",
            "streaming": False,
            "ollama_num_ctx": config.ollama_context_length,
            "context_length": config.ollama_context_length,
        }
        cfg_data["agent"] = {
            "reasoning_effort": "none",
            "max_turns": 6,
        }

    if extra_config:
        for k, v in extra_config.items():
            cfg_data[k] = v

    config_path = hermes_home / "config.yaml"
    config_path.write_text(safe_dump(cfg_data, sort_keys=False), encoding="utf-8")

    env = build_clean_env(
        home_dir=home_dir,
        hermes_home=hermes_home,
        hermes_src=config.hermes_src,
        waltz_repo=config.waltz_repo,
        extra=extra_env,
    )

    return IsolatedHermesProfile(
        root=root,
        home_dir=home_dir,
        hermes_home=hermes_home,
        workspace_dir=workspace_dir,
        plugin_dir=plugin_dir,
        launcher_path=launcher_path,
        env=env,
        config_path=config_path,
    )


def reset_hermes_inprocess_state(hermes_home: Path, home_dir: Path) -> None:
    """Reset process-level Hermes singletons and env pointers for an in-process test."""
    os.environ["HOME"] = str(home_dir)
    os.environ["USERPROFILE"] = str(home_dir)
    os.environ["HERMES_HOME"] = str(hermes_home)
    os.environ["HERMES_DISABLE_LAZY_INSTALLS"] = "1"
    os.environ["HERMES_TEST_ISOLATION"] = str(hermes_home)
    os.environ["HERMES_GATEWAY_LOCK_DIR"] = str(home_dir / "gateway-locks")
    os.environ["OLLAMA_NO_CLOUD"] = "1"

    # Clear cached plugin manager and pinned process home if already imported.
    if "hermes_constants" in sys.modules:
        hc: Any = sys.modules["hermes_constants"]
        if hasattr(hc, "_PINNED_PROCESS_HERMES_HOME"):
            hc._PINNED_PROCESS_HERMES_HOME = None
    if "hermes_cli.plugins" in sys.modules:
        pm: Any = sys.modules["hermes_cli.plugins"]
        mgr = getattr(pm, "_plugin_manager", None)
        if mgr is not None:
            with suppress(Exception):
                mgr.unload(None)
        pm._plugin_manager = None
    if "gateway.session_context" in sys.modules:
        sys.modules["gateway.session_context"].reset_session_vars()
    if "agent.secret_scope" in sys.modules:
        ss: Any = sys.modules["agent.secret_scope"]
        if hasattr(ss, "_MULTIPLEX_ACTIVE"):
            ss._MULTIPLEX_ACTIVE = False
        if hasattr(ss, "_AUTO_PINNED_HOME"):
            ss._AUTO_PINNED_HOME = None
    if "agent.auxiliary_client" in sys.modules:
        ac = sys.modules["agent.auxiliary_client"]
        for fn_name in ("clear_provider_cache", "reset_auxiliary_caches"):
            fn = getattr(ac, fn_name, None)
            if callable(fn):
                with suppress(Exception):
                    fn()
