"""Offline unit tests for compat/run.py single Fake LLM CLI policy and config loading."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from compat import harness as harness_mod
from compat import run as compat_run_mod
from tests.compat.harness._helpers import _init_synthetic_hermes_repo


def _stub_py_preflight(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    monkeypatch.setattr(
        compat_run_mod,
        "verify_hermes_python_preflight",
        lambda *, hermes_src, hermes_python, waltz_repo: {
            "python_and_pytest": "3.14.9 9.1.1",
            "hermes_cli_origin": str(repo / "hermes_cli" / "main.py"),
        },
    )


def test_run_cli_passes_preflight_without_ollama_binary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Compat preflight succeeds with no ollama binary on PATH or HOME."""
    repo = tmp_path / "hermes-clean"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")
    _stub_py_preflight(monkeypatch, repo)

    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    empty_home = tmp_path / "empty-home"
    empty_home.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    monkeypatch.setenv("HOME", str(empty_home))

    rc = compat_run_mod.main(
        [
            "--hermes-src",
            str(repo),
            "--hermes-python",
            sys.executable,
            "--hermes-tag",
            "v9.9.9",
            "--suite",
            "all",
            "--preflight-only",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    json_start = out.index("{")
    preflight = json.loads(out[json_start:])
    assert preflight["hermes_tag"] == "v9.9.9"
    assert "ollama_bin" not in preflight


@pytest.mark.parametrize(
    "removed_args",
    [
        ["--ollama-backend", "real"],
        ["--skip-pull"],
        ["--ollama-models", "/tmp/models"],
        ["--ollama-kv-cache-type", "q8_0"],
        ["--ollama-bin", "/nonexistent/ollama"],
    ],
)
def test_run_cli_rejects_removed_real_ollama_flags(
    tmp_path: Path,
    removed_args: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Removed real-Ollama CLI flags are rejected by argparse."""
    repo = tmp_path / "hermes-clean"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")
    _stub_py_preflight(monkeypatch, repo)

    with pytest.raises(SystemExit) as exc_info:
        compat_run_mod.main(
            [
                "--hermes-src",
                str(repo),
                "--hermes-python",
                sys.executable,
                "--hermes-tag",
                "v9.9.9",
                "--suite",
                "all",
                "--preflight-only",
                *removed_args,
            ]
        )
    assert exc_info.value.code == 2


def test_compat_config_from_env_loads_pinned_inputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CompatConfig.from_env loads pinned Hermes paths and synthetic Fake LLM settings."""
    repo = tmp_path / "hermes-clean"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")

    monkeypatch.setenv("WALTZ_COMPAT_HERMES_SRC", str(repo))
    monkeypatch.setenv("WALTZ_COMPAT_HERMES_PYTHON", sys.executable)
    monkeypatch.setenv("WALTZ_COMPAT_HERMES_TAG", "v9.9.9")

    cfg = harness_mod.CompatConfig.from_env()
    assert cfg.hermes_tag == "v9.9.9"
    assert cfg.ollama_model == harness_mod.DEFAULT_OLLAMA_MODEL
    assert cfg.ollama_context_length == harness_mod.DEFAULT_OLLAMA_CONTEXT_LENGTH
