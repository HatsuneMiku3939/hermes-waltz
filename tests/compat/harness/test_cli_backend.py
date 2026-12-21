"""Offline unit tests for --ollama-backend {fake,real} CLI policy and config validation."""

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


def test_run_cli_defaults_to_fake_backend_without_ollama_binary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Default fake backend passes preflight even when no ollama binary exists on PATH or HOME."""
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
    assert preflight["ollama_backend"] == "fake"
    assert preflight["ollama_bin"] == ""


@pytest.mark.parametrize(
    "bad_args",
    [
        ["--skip-pull"],
        ["--ollama-models", "/tmp/models"],
        ["--ollama-kv-cache-type", "q8_0"],
        ["--ollama-bin", "/nonexistent/ollama"],
    ],
)
def test_run_cli_fake_backend_rejects_real_only_flags(
    tmp_path: Path,
    bad_args: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Real-only runtime flags fail preflight clearly when --ollama-backend is fake."""
    repo = tmp_path / "hermes-clean"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")
    _stub_py_preflight(monkeypatch, repo)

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
            *bad_args,
        ]
    )
    assert rc == 2
    err = capsys.readouterr().err
    assert "[PREFLIGHT_ERROR]" in err
    assert "--ollama-backend real" in err


def test_run_cli_real_backend_requires_ollama_binary_for_triage_suites(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Real opt-in preserves Ollama binary preflight for triage suites, skipped for webapp."""
    repo = tmp_path / "hermes-clean"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")
    _stub_py_preflight(monkeypatch, repo)

    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    empty_home = tmp_path / "empty-home"
    empty_home.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    monkeypatch.setenv("HOME", str(empty_home))

    rc_all = compat_run_mod.main(
        [
            "--hermes-src",
            str(repo),
            "--hermes-python",
            sys.executable,
            "--hermes-tag",
            "v9.9.9",
            "--suite",
            "all",
            "--ollama-backend",
            "real",
            "--preflight-only",
        ]
    )
    assert rc_all == 2
    assert "Ollama CLI binary not found" in capsys.readouterr().err

    rc_webapp = compat_run_mod.main(
        [
            "--hermes-src",
            str(repo),
            "--hermes-python",
            sys.executable,
            "--hermes-tag",
            "v9.9.9",
            "--suite",
            "webapp",
            "--ollama-backend",
            "real",
            "--preflight-only",
        ]
    )
    assert rc_webapp == 0


def test_compat_config_from_env_ollama_backend_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CompatConfig.from_env defaults ollama_backend to fake and rejects invalid values."""
    repo = tmp_path / "hermes-clean"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")

    monkeypatch.setenv("WALTZ_COMPAT_HERMES_SRC", str(repo))
    monkeypatch.setenv("WALTZ_COMPAT_HERMES_PYTHON", sys.executable)
    monkeypatch.setenv("WALTZ_COMPAT_HERMES_TAG", "v9.9.9")
    monkeypatch.delenv("WALTZ_COMPAT_OLLAMA_BACKEND", raising=False)

    cfg_default = harness_mod.CompatConfig.from_env()
    assert cfg_default.ollama_backend == "fake"

    monkeypatch.setenv("WALTZ_COMPAT_OLLAMA_BACKEND", "real")
    cfg_real = harness_mod.CompatConfig.from_env()
    assert cfg_real.ollama_backend == "real"

    monkeypatch.setenv("WALTZ_COMPAT_OLLAMA_BACKEND", "bogus")
    with pytest.raises(
        harness_mod.PreflightError, match="ollama_backend|WALTZ_COMPAT_OLLAMA_BACKEND"
    ):
        harness_mod.CompatConfig.from_env()


def test_evidence_recorder_writes_ollama_backend_field(tmp_path: Path) -> None:
    """EvidenceRecorder includes top-level ollama_backend in compat-report.json."""
    recorder = harness_mod.EvidenceRecorder(
        hermes_src="/tmp/hermes",
        hermes_python="/tmp/python",
        hermes_commit="abc123",
        hermes_tag="v9.9.9",
        ollama_backend="fake",
    )
    out = tmp_path / "report.json"
    recorder.write(out)
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["ollama_backend"] == "fake"
