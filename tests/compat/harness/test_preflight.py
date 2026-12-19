"""Offline unit and regression tests for the Hermes compatibility harness and runner.

Uses only synthetic dummy fixtures inside ``tmp_path``; never reads live ``~/.hermes``,
real ``.env`` files, or external networks.
"""

from __future__ import annotations

import stat
import sys
from pathlib import Path

import pytest

from compat import harness as harness_mod
from compat import run as compat_run_mod
from tests.compat.harness._helpers import (
    _init_synthetic_hermes_repo,
)


def test_validate_hermes_source_rejects_ignored_root_dotenv(tmp_path: Path) -> None:
    """An ignored root .env containing synthetic dummy creds must be rejected before invocation."""
    repo = tmp_path / "hermes-dirty-env"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")
    # Synthetic dummy fixture only (never real credentials).
    (repo / ".env").write_text("SYNTHETIC_DUMMY_TOKEN=never-source-me\n", encoding="utf-8")

    with pytest.raises(harness_mod.PreflightError, match=r"\.env"):
        harness_mod.validate_hermes_source_checkout(repo, expected_tag="v9.9.9")

    rc = compat_run_mod.main(
        [
            "--hermes-src",
            str(repo),
            "--hermes-python",
            sys.executable,
            "--hermes-tag",
            "v9.9.9",
            "--suite",
            "webapp",
            "--preflight-only",
        ]
    )
    assert rc == 2


def test_validate_hermes_source_rejects_dirty_code_and_untracked_files(tmp_path: Path) -> None:
    """Dirty tracked files and untracked files in --hermes-src must fail preflight."""
    repo = tmp_path / "hermes-dirty-code"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")

    # 1. Dirty tracked file.
    main_py = repo / "hermes_cli" / "main.py"
    original = main_py.read_text(encoding="utf-8")
    main_py.write_text(original + "\n# local edit\n", encoding="utf-8")
    with pytest.raises(harness_mod.PreflightError, match="clean"):
        harness_mod.validate_hermes_source_checkout(repo, expected_tag="v9.9.9")

    # Restore tracked file; add untracked file.
    main_py.write_text(original, encoding="utf-8")
    (repo / "stray_untracked.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(harness_mod.PreflightError, match="clean"):
        harness_mod.validate_hermes_source_checkout(repo, expected_tag="v9.9.9")


def test_validate_hermes_source_rejects_symlinks_breaking_boundary(tmp_path: Path) -> None:
    """Symlinks escaping --hermes-src or symlinked --hermes-src itself must be rejected."""
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_secret = outside / "dummy.env"
    outside_secret.write_text("SYNTHETIC_DUMMY_SECRET=outside\n", encoding="utf-8")

    repo = tmp_path / "hermes-symlink"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")

    # 1. Symlinked root itself.
    repo_link = tmp_path / "hermes-link"
    repo_link.symlink_to(repo, target_is_directory=True)
    with pytest.raises(harness_mod.PreflightError, match="symlink"):
        harness_mod.validate_hermes_source_checkout(repo_link, expected_tag="v9.9.9")

    # 2. Ignored symlinked .env pointing outside boundary.
    env_link = repo / ".env"
    env_link.symlink_to(outside_secret)
    with pytest.raises(harness_mod.PreflightError):
        harness_mod.validate_hermes_source_checkout(repo, expected_tag="v9.9.9")
    env_link.unlink()

    # 3. Ignored symlink inside .hermes/bin escaping boundary.
    (repo / ".hermes" / "bin").mkdir(parents=True)
    bad_link = repo / ".hermes" / "bin" / "escape"
    bad_link.symlink_to(outside_secret)
    with pytest.raises(harness_mod.PreflightError, match="symlink"):
        harness_mod.validate_hermes_source_checkout(repo, expected_tag="v9.9.9")


def test_validate_hermes_source_allows_pm_artifacts_and_rejects_hermes_dotenv(
    tmp_path: Path,
) -> None:
    """Benign PM build artifacts pass, while .hermes/.env inside the checkout is rejected."""
    repo = tmp_path / "hermes-pm-clean"
    head = _init_synthetic_hermes_repo(repo, tag="v9.9.9")

    # Simulate exact benign artifacts produced by `source ./activate && pm.build_env`.
    (repo / ".hermes" / "bin").mkdir(parents=True)
    (repo / ".hermes" / "bin" / "hermes").write_text("#!/bin/sh\n", encoding="utf-8")
    (repo / "__pycache__").mkdir()
    (repo / "__pycache__" / "mod.cpython-314.pyc").write_bytes(b"")
    (repo / "hermes_agent.egg-info").mkdir()
    (repo / "hermes_agent.egg-info" / "PKG-INFO").write_text("Name: hermes-agent\n")
    (repo / ".bytecode-fingerprint").write_text(f"git:HEAD:{head}", encoding="utf-8")

    commit, tag = harness_mod.validate_hermes_source_checkout(repo, expected_tag="v9.9.9")
    assert commit == head
    assert tag == "v9.9.9"

    # A dotenv placed inside the ignored .hermes/ directory must still be rejected.
    (repo / ".hermes" / ".env").write_text("SYNTHETIC_DUMMY=1\n", encoding="utf-8")
    with pytest.raises(harness_mod.PreflightError):
        harness_mod.validate_hermes_source_checkout(repo, expected_tag="v9.9.9")


def test_preflight_sanitizes_python_env_and_refuses_installed_hermes_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Python preflight ignores ambient PYTHONPATH/creds and rejects installed-Hermes fallback."""
    repo = tmp_path / "hermes-clean"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")

    # Decoy "installed Hermes" outside --hermes-src.
    decoy_installed = tmp_path / "installed-hermes"
    (decoy_installed / "hermes_cli").mkdir(parents=True)
    (decoy_installed / "hermes_cli" / "__init__.py").write_text("", encoding="utf-8")
    (decoy_installed / "hermes_cli" / "main.py").write_text(
        "INSTALLED_DECOY = True\n", encoding="utf-8"
    )

    # 1. Ambient env pollution must not leak into preflight or cause decoy import.
    monkeypatch.setenv("PYTHONPATH", str(decoy_installed))
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-ambient-key-must-not-leak")
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "ambient-hermes-home"))

    info = harness_mod.verify_hermes_python_preflight(
        hermes_src=repo,
        hermes_python=Path(sys.executable),
    )
    assert Path(info["hermes_cli_origin"]).resolve().is_relative_to(repo.resolve())

    # 2. An interpreter that natively resolves hermes_cli outside --hermes-src (like an
    # installed Hermes venv with editable .pth / site-packages) must be rejected.
    wrapper_py = tmp_path / "installed-venv-python"
    wrapper_py.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        f"extra = {str(decoy_installed)!r}\n"
        "existing = os.environ.get('PYTHONPATH', '')\n"
        "os.environ['PYTHONPATH'] = f'{existing}{os.pathsep}{extra}' if existing else extra\n"
        f"os.execv({sys.executable!r}, [{sys.executable!r}, *sys.argv[1:]])\n",
        encoding="utf-8",
    )
    wrapper_py.chmod(wrapper_py.stat().st_mode | stat.S_IXUSR)

    with pytest.raises(harness_mod.PreflightError, match="outside --hermes-src"):
        harness_mod.verify_hermes_python_preflight(
            hermes_src=repo,
            hermes_python=wrapper_py,
        )
