"""Offline unit and regression tests for the Hermes compatibility harness and runner.

Uses only synthetic dummy fixtures inside ``tmp_path``; never reads live ``~/.hermes``,
real ``.env`` files, or external networks.
"""

from __future__ import annotations

import os
import signal
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

from compat import harness as harness_mod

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
