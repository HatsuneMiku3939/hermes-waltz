"""Offline unit and regression tests for the Hermes compatibility harness and runner.

Uses only synthetic dummy fixtures inside ``tmp_path``; never reads live ``~/.hermes``,
real ``.env`` files, or external networks.
"""

from __future__ import annotations

import json
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from compat import harness as harness_mod
from tests.compat.harness._helpers import (
    _DUMMY_GATEWAY_SCRIPT,
    _make_profile,
    _pid_alive,
    _stop_proc,
    _wait_for_file,
)


def test_reap_profile_gateway_stops_only_matching_profile_and_spares_decoy(
    tmp_path: Path,
) -> None:
    """Profile-scoped reap stops only the disposable profile's gateway and spares an unrelated decoy."""
    hermes_src = tmp_path / "hermes-src"
    hermes_src.mkdir()
    script_path = tmp_path / "dummy_gateway.py"
    script_path.write_text(_DUMMY_GATEWAY_SCRIPT, encoding="utf-8")

    py = Path(sys.executable)
    target_profile = _make_profile(tmp_path / "target", hermes_src=hermes_src, hermes_python=py)
    decoy_profile = _make_profile(tmp_path / "decoy", hermes_src=hermes_src, hermes_python=py)

    target_proc = subprocess.Popen(
        [
            str(py),
            str(script_path),
            "normal",
            "gateway",
            "run",
            "--quiet",
            "--idle-exit",
            "--sessions-only",
        ],
        cwd=str(hermes_src),
        env=target_profile.env,
        start_new_session=True,
    )
    decoy_proc = subprocess.Popen(
        [
            str(py),
            str(script_path),
            "normal",
            "gateway",
            "run",
            "--quiet",
            "--idle-exit",
            "--sessions-only",
        ],
        cwd=str(hermes_src),
        env=decoy_profile.env,
        start_new_session=True,
    )

    try:
        _wait_for_file(target_profile.hermes_home / "gateway_state.json")
        _wait_for_file(decoy_profile.hermes_home / "gateway_state.json")
        target_state = json.loads(
            (target_profile.hermes_home / "gateway_state.json").read_text(encoding="utf-8")
        )
        target_port = int(target_state["api_port"])

        # Before reaping, verification MUST fail because the profile gateway is running.
        with pytest.raises(AssertionError):
            harness_mod.assert_no_profile_gateway_running(
                target_profile,
                hermes_src=hermes_src,
                hermes_python=py,
                api_port=target_port,
            )

        reaped = harness_mod.reap_profile_gateway(
            target_profile,
            hermes_src=hermes_src,
            hermes_python=py,
        )
        assert target_proc.pid in reaped
        assert decoy_proc.pid not in reaped

        target_proc.wait(timeout=5.0)
        assert not _pid_alive(target_proc.pid)
        assert decoy_proc.poll() is None and _pid_alive(decoy_proc.pid), (
            "Decoy gateway belonging to a different HERMES_HOME must never be stopped"
        )

        # After reaping, target profile has no process, control socket, or TCP listener left.
        harness_mod.assert_no_profile_gateway_running(
            target_profile,
            hermes_src=hermes_src,
            hermes_python=py,
            api_port=target_port,
        )
    finally:
        _stop_proc(target_proc)
        _stop_proc(decoy_proc)


def test_reap_profile_gateway_refuses_mismatched_pid_file(tmp_path: Path) -> None:
    """A stale or forged gateway.pid pointing to an unrelated process must never be signaled."""
    hermes_src = tmp_path / "hermes-src"
    hermes_src.mkdir()
    py = Path(sys.executable)
    profile = _make_profile(tmp_path / "profile", hermes_src=hermes_src, hermes_python=py)
    other_profile = _make_profile(tmp_path / "other", hermes_src=hermes_src, hermes_python=py)

    unrelated = subprocess.Popen(
        [str(py), "-c", "import time; time.sleep(60)"],
        cwd=str(other_profile.home_dir),
        env=other_profile.env,
        start_new_session=True,
    )
    try:
        (profile.hermes_home / "gateway.pid").write_text(
            json.dumps(
                {
                    "pid": unrelated.pid,
                    "kind": "hermes-gateway",
                    "hermes_home": str(profile.hermes_home.resolve()),
                }
            ),
            encoding="utf-8",
        )
        reaped = harness_mod.reap_profile_gateway(
            profile,
            hermes_src=hermes_src,
            hermes_python=py,
        )
        assert reaped == []
        assert unrelated.poll() is None and _pid_alive(unrelated.pid)
    finally:
        _stop_proc(unrelated)


@pytest.mark.parametrize("mode", ["normal", "ignore-sigterm"])
def test_isolated_sessions_gateway_owns_and_tears_down_after_failure(
    tmp_path: Path,
    mode: str,
) -> None:
    """IsolatedSessionsGateway stops its owned child boundedly even after CLI/model failure."""
    hermes_src = tmp_path / "hermes-src"
    hermes_src.mkdir()
    script_path = tmp_path / "dummy_gateway.py"
    script_path.write_text(_DUMMY_GATEWAY_SCRIPT, encoding="utf-8")

    py = Path(sys.executable)
    profile = _make_profile(tmp_path / f"owned-{mode}", hermes_src=hermes_src, hermes_python=py)
    # Replace launcher with an exec wrapper running our synthetic gateway script with exact argv.
    launcher_script = (
        f"#!{py}\n"
        "import os, sys\n"
        f"os.execv({str(py)!r}, [{str(py)!r}, {str(script_path)!r}, {mode!r}, *sys.argv[1:]])\n"
    )
    profile.launcher_path.write_text(launcher_script, encoding="utf-8")
    profile.launcher_path.chmod(profile.launcher_path.stat().st_mode | stat.S_IXUSR)

    owned_pid: int | None = None
    owned_port: int | None = None
    with (
        pytest.raises(RuntimeError, match="simulated model failure"),
        harness_mod.IsolatedSessionsGateway(
            profile,
            hermes_src=hermes_src,
            hermes_python=py,
            ready_timeout_sec=10.0,
            term_timeout_sec=1.0,
            kill_timeout_sec=2.0,
        ) as gw,
    ):
        owned_pid = gw.pid
        owned_port = gw.api_port
        assert owned_pid is not None and _pid_alive(owned_pid)
        assert owned_port is not None and owned_port > 0
        # Verify TCP listener is live while gateway runs.
        with socket.create_connection(("127.0.0.1", owned_port), timeout=1.0):
            pass
        raise RuntimeError("simulated model failure")

    assert owned_pid is not None and not _pid_alive(owned_pid)
    harness_mod.assert_no_profile_gateway_running(
        profile,
        hermes_src=hermes_src,
        hermes_python=py,
        api_port=owned_port,
    )
