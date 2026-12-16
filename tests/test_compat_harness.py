"""Offline unit and regression tests for the Hermes compatibility harness and runner.

Uses only synthetic dummy fixtures inside ``tmp_path``; never reads live ``~/.hermes``,
real ``.env`` files, or external networks.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from compat import harness as harness_mod
from compat import run as compat_run_mod

_DUMMY_GATEWAY_SCRIPT = """
import json
import os
import signal
import socket
import sys
import time
from pathlib import Path

mode = sys.argv[1]
hermes_home = Path(os.environ["HERMES_HOME"]).resolve()
hermes_home.mkdir(parents=True, exist_ok=True)
ignore_sigterm = mode == "ignore-sigterm"

if ignore_sigterm:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
else:
    def _handle_term(_signum, _frame):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, _handle_term)

tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
tcp.bind(("127.0.0.1", 0))
tcp.listen(4)
tcp_port = tcp.getsockname()[1]

sock_path = hermes_home / "gateway.sock"
pointer_path = hermes_home / "gateway.sock.path"
short_sock_dir = None
if len(str(sock_path)) > 95:
    import tempfile
    short_sock_dir = Path(tempfile.mkdtemp(prefix="wgw-", dir="/tmp"))
    sock_path = short_sock_dir / "control.sock"
    pointer_path.write_text(str(sock_path) + "\\n", encoding="utf-8")
if sock_path.exists():
    sock_path.unlink()
unix = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
unix.bind(str(sock_path))
unix.listen(4)
unix.settimeout(0.1)

stat_fields = Path(f"/proc/{os.getpid()}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
start_time = int(stat_fields[19])

pid_record = {
    "pid": os.getpid(),
    "kind": "hermes-gateway",
    "argv": sys.argv,
    "start_time": start_time,
    "hermes_home": str(hermes_home),
}
(hermes_home / "gateway.pid").write_text(json.dumps(pid_record), encoding="utf-8")
(hermes_home / "gateway_state.json").write_text(
    json.dumps({**pid_record, "gateway_state": "running", "api_port": tcp_port}),
    encoding="utf-8",
)

try:
    while True:
        try:
            conn, _ = unix.accept()
        except TimeoutError:
            continue
        with conn:
            conn.settimeout(1.0)
            data = conn.recv(4096)
            if b"identify" in data:
                reply = {
                    "ok": True,
                    "protocol": 1,
                    "id": 1,
                    "result": {
                        "state": "ready",
                        "pid": os.getpid(),
                        "sessions_only": True,
                        "api_origin": f"http://127.0.0.1:{tcp_port}",
                    },
                }
                conn.sendall((json.dumps(reply) + "\\n").encode("utf-8"))
finally:
    unix.close()
    tcp.close()
    for p in (sock_path, pointer_path, hermes_home / "gateway.pid"):
        try:
            p.unlink()
        except OSError:
            pass
    if short_sock_dir is not None:
        try:
            short_sock_dir.rmdir()
        except OSError:
            pass
"""


def _init_synthetic_hermes_repo(repo_dir: Path, *, tag: str = "v9.9.9") -> str:
    """Create a minimal clean synthetic Hermes git repo in ``repo_dir`` and return HEAD SHA."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / ".gitignore").write_text(
        ".env\n.op.env\n.env.local\n.hermes/\n__pycache__/\n*.pyc\nhermes_agent.egg-info/\n.bytecode-fingerprint\n",
        encoding="utf-8",
    )
    (repo_dir / ".env.example").write_text("# Synthetic tracked example\n", encoding="utf-8")
    (repo_dir / "hermes_cli").mkdir(parents=True, exist_ok=True)
    (repo_dir / "hermes_cli" / "__init__.py").write_text("", encoding="utf-8")
    (repo_dir / "hermes_cli" / "main.py").write_text(
        "def main():\n    return 0\n",
        encoding="utf-8",
    )

    git_env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }

    def _git(*args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            env=git_env,
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()

    _git("init", "-b", "main")
    _git("add", ".")
    _git("commit", "-m", "synthetic hermes release")
    _git("tag", "-a", tag, "-m", f"release {tag}")
    return _git("rev-parse", "HEAD")


def _wait_for_file(path: Path, *, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {path}")


def _make_profile(root: Path, *, hermes_src: Path, hermes_python: Path) -> Any:
    home_dir = root / "home"
    hermes_home = root / "hermes_home"
    workspace_dir = root / "workspace"
    for d in (home_dir, hermes_home, workspace_dir):
        d.mkdir(parents=True, exist_ok=True)
    launcher = root / "bin" / "hermes"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR)
    env = harness_mod.build_clean_env(
        home_dir=home_dir,
        hermes_home=hermes_home,
        hermes_src=hermes_src,
    )
    return harness_mod.IsolatedHermesProfile(
        root=root,
        home_dir=home_dir,
        hermes_home=hermes_home,
        workspace_dir=workspace_dir,
        plugin_dir=hermes_home / "plugins" / "hermes-waltz",
        launcher_path=launcher,
        env=env,
        config_path=hermes_home / "config.yaml",
    )


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def _stop_proc(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        proc.kill()
    proc.wait(timeout=5.0)


# ---------------------------------------------------------------------------
# Finding 1 regressions: detached sessions-only gateway ownership & teardown
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Finding 2 regressions: clean checkout boundary, synthetic .env & preflight
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Non-blocking fixes: run dir collision & pytest setup/teardown evidence
# ---------------------------------------------------------------------------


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
