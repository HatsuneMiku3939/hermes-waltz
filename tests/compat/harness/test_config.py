"""Direct contract tests for compat.harness config, clean env, and model info."""

from __future__ import annotations

import time
from pathlib import Path
from unittest import mock

import pytest

from compat import harness as harness_mod
from compat.harness import (
    DEFAULT_OLLAMA_MODEL,
    WALTZ_REPO_ROOT,
    OllamaModelInfo,
    build_clean_env,
    find_free_loopback_port,
)


def test_waltz_repo_root_and_loopback_port_contract() -> None:
    assert (WALTZ_REPO_ROOT / "plugin.yaml").is_file()
    assert DEFAULT_OLLAMA_MODEL
    port = find_free_loopback_port()
    assert isinstance(port, int) and 1024 <= port <= 65535


def test_build_clean_env_strips_sensitive_vars_and_pins_hermes_home(tmp_path: Path) -> None:
    home_dir = tmp_path / "home"
    hermes_home = tmp_path / "hermes-home"
    home_dir.mkdir()
    hermes_home.mkdir()
    with mock.patch.dict(
        "os.environ",
        {
            "LANG": "C.UTF-8",
            "OPENAI_API_KEY": "sk-secret",
            "HERMES_GATEWAY_TOKEN": "tok-secret",
            "DISCORD_BOT_TOKEN": "disc-secret",
        },
        clear=False,
    ):
        env = build_clean_env(
            home_dir=home_dir,
            hermes_home=hermes_home,
            hermes_src=tmp_path,
        )
    assert env["HERMES_HOME"] == str(hermes_home)
    assert env["HOME"] == str(home_dir)
    assert "OPENAI_API_KEY" not in env
    assert "HERMES_GATEWAY_TOKEN" not in env
    assert "DISCORD_BOT_TOKEN" not in env


def test_ollama_model_info_to_dict_contract() -> None:
    info = OllamaModelInfo(
        name="qwen3:4b-instruct",
        digest="sha256:abc",
        size_bytes=1024,
        parameter_size="4B",
        pull_duration_sec=1.23456,
    )
    data = info.to_dict()
    assert data["name"] == "qwen3:4b-instruct"
    assert data["parameter_size"] == "4B"
    assert data["pull_duration_sec"] == 1.235


def test_create_run_root_avoids_same_second_collision(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two runs created within the same second get distinct private run-* directories."""
    monkeypatch.setattr(time, "time", lambda: 1797440000.0)
    monkeypatch.setattr(
        time, "gmtime", lambda *_a: time.struct_time((2026, 12, 17, 5, 0, 0, 3, 351, 0))
    )

    d1 = harness_mod.create_run_root(tmp_path)
    d2 = harness_mod.create_run_root(tmp_path)
    assert d1 != d2
    assert d1.is_dir() and d2.is_dir()
    assert d1.name.startswith("run-") and d2.name.startswith("run-")
