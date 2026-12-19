"""Offline unit and regression tests for the Hermes compatibility harness and runner.

Uses only synthetic dummy fixtures inside ``tmp_path``; never reads live ``~/.hermes``,
real ``.env`` files, or external networks.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from compat import harness as harness_mod
from tests.compat.harness._helpers import (
    _init_synthetic_hermes_repo,
)


def test_evidence_recorder_separates_supplemental_and_captures_setup_teardown_outcomes(
    tmp_path: Path,
) -> None:
    """compat-report.json separates pytest tests from supplemental evidence and tracks all phases."""
    repo = tmp_path / "hermes-clean"
    _init_synthetic_hermes_repo(repo, tag="v9.9.9")
    report_path = tmp_path / "compat-report.json"

    test_file = tmp_path / "test_evidence_probe.py"
    test_file.write_text(
        "import pytest\n"
        "\n"
        "@pytest.fixture\n"
        "def failing_setup():\n"
        "    pytest.fail('[PREFLIGHT_ERROR] simulated setup failure', pytrace=False)\n"
        "\n"
        "@pytest.fixture\n"
        "def failing_teardown():\n"
        "    yield\n"
        "    raise RuntimeError('simulated teardown leak')\n"
        "\n"
        "def test_ok(evidence_recorder):\n"
        "    evidence_recorder.record('supplemental_metric', {'checked': True})\n"
        "    assert True\n"
        "\n"
        "def test_setup_err(failing_setup, evidence_recorder):\n"
        "    assert True\n"
        "\n"
        "def test_call_fail(evidence_recorder):\n"
        "    assert False, 'compat mismatch'\n"
        "\n"
        "def test_teardown_err(failing_teardown, evidence_recorder):\n"
        "    assert True\n",
        encoding="utf-8",
    )

    env = harness_mod.build_clean_env(
        home_dir=tmp_path / "home",
        hermes_home=tmp_path / "hermes_home",
        hermes_src=repo,
        extra={
            "WALTZ_COMPAT_HERMES_SRC": str(repo),
            "WALTZ_COMPAT_HERMES_PYTHON": sys.executable,
            "WALTZ_COMPAT_HERMES_TAG": "v9.9.9",
            "WALTZ_COMPAT_WORKDIR": str(tmp_path / "work"),
            "WALTZ_COMPAT_REPORT_JSON": str(report_path),
        },
    )
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-o", "addopts=", "-p", "compat.conftest", str(test_file)],
        cwd=str(harness_mod.WALTZ_REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode != 0
    assert report_path.is_file(), f"Missing report! stdout={proc.stdout}\nstderr={proc.stderr}"

    report = json.loads(report_path.read_text(encoding="utf-8"))
    tests = report["tests"]
    supplemental = report["supplemental_evidence"]
    summary = report["summary"]

    # Exactly 4 pytest tests — supplemental key must NOT be mixed into report["tests"].
    assert len(tests) == 4
    assert "supplemental_metric" not in tests
    assert supplemental["supplemental_metric"] == {"checked": True}
    assert summary == {"total": 4, "passed": 1, "failed": 1, "error": 2, "skipped": 0}

    by_short = {nodeid.split("::")[-1]: data for nodeid, data in tests.items()}
    assert by_short["test_ok"]["outcome"] == "passed"
    assert by_short["test_setup_err"]["outcome"] == "error"
    assert by_short["test_setup_err"]["phases"]["setup"]["outcome"] == "failed"
    assert by_short["test_setup_err"]["failure_kind"] == "preflight"
    assert by_short["test_call_fail"]["outcome"] == "failed"
    assert by_short["test_call_fail"]["failure_kind"] == "compatibility"
    assert by_short["test_teardown_err"]["outcome"] == "error"
    assert by_short["test_teardown_err"]["phases"]["call"]["outcome"] == "passed"
    assert by_short["test_teardown_err"]["phases"]["teardown"]["outcome"] == "failed"
