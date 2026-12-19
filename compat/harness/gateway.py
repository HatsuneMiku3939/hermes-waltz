"""Isolated sessions gateway lifecycle, PID/socket inspection, and reaping."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import suppress
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Linux/POSIX primary target
    fcntl = None  # type: ignore[assignment]

from compat.harness.config import PreflightError
from compat.harness.profile import IsolatedHermesProfile


def _proc_ancestor_pids(pid: int | None = None) -> set[int]:
    """Return ``pid`` and all of its ancestor PIDs on Linux so teardown never signals them."""
    cur = os.getpid() if pid is None else pid
    ancestors: set[int] = set()
    while cur > 1 and cur not in ancestors:
        ancestors.add(cur)
        try:
            stat_text = Path(f"/proc/{cur}/stat").read_text(encoding="utf-8", errors="replace")
            fields = stat_text.rsplit(")", 1)[1].split()
            ppid = int(fields[1])
        except (OSError, IndexError, ValueError):
            break
        if ppid <= 1:
            break
        cur = ppid
    return ancestors


def _read_proc_info(pid: int) -> dict[str, Any] | None:
    """Read live Linux ``/proc/<pid>`` identity attributes for exact process matching."""
    proc_dir = Path(f"/proc/{pid}")
    try:
        uid = proc_dir.stat().st_uid
        raw_cmd = (proc_dir / "cmdline").read_bytes()
        raw_env = (proc_dir / "environ").read_bytes()
        stat_text = (proc_dir / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    cmdline = [part.decode("utf-8", errors="replace") for part in raw_cmd.split(b"\x00") if part]
    environ: dict[str, str] = {}
    for entry in raw_env.split(b"\x00"):
        if b"=" in entry:
            key, val = entry.split(b"=", 1)
            environ[key.decode("utf-8", errors="replace")] = val.decode("utf-8", errors="replace")

    pgid: int | None = None
    sid: int | None = None
    start_time: int | None = None
    try:
        fields = stat_text.rsplit(")", 1)[1].split()
        # After "(comm) ": [0]=state, [1]=ppid, [2]=pgrp, [3]=session, ..., [19]=starttime
        pgid = int(fields[2])
        sid = int(fields[3])
        start_time = int(fields[19])
    except (IndexError, ValueError):
        pass

    cwd = ""
    with suppress(OSError):
        cwd = os.readlink(proc_dir / "cwd")
    exe = ""
    with suppress(OSError):
        exe = os.readlink(proc_dir / "exe")

    return {
        "pid": pid,
        "uid": uid,
        "cmdline": cmdline,
        "environ": environ,
        "cwd": cwd,
        "exe": exe,
        "pgid": pgid,
        "sid": sid,
        "start_time": start_time,
    }


def _matches_profile_gateway_identity(
    pid: int,
    info: dict[str, Any] | None,
    *,
    hermes_home: Path,
    profile_root: Path | None = None,
    hermes_src: Path | None = None,
    hermes_python: Path | None = None,
    launcher_path: Path | None = None,
    expected_start_time: int | float | None = None,
    ancestor_pids: set[int] | None = None,
) -> bool:
    """Strictly verify ``pid`` is a gateway process owned by this exact disposable profile."""
    if info is None or pid <= 1:
        return False
    ancestors = _proc_ancestor_pids() if ancestor_pids is None else ancestor_pids
    if pid in ancestors:
        return False
    if info.get("uid") != os.getuid():
        return False

    resolved_home = str(hermes_home.resolve())
    proc_env = info.get("environ") or {}
    if proc_env.get("HERMES_HOME") != resolved_home:
        return False

    if expected_start_time is not None and info.get("start_time") is not None:
        try:
            if int(info["start_time"]) != int(expected_start_time):
                return False
        except (TypeError, ValueError):
            return False

    cmdline: list[str] = list(info.get("cmdline") or [])
    if not cmdline or "gateway" not in cmdline or "run" not in cmdline:
        return False

    # Interpreter / launcher match when supplied.
    if hermes_python is not None or launcher_path is not None:
        argv0 = cmdline[0]
        allowed_bins: set[str] = set()
        if hermes_python is not None:
            allowed_bins.add(os.path.abspath(str(hermes_python)))
            with suppress(OSError):
                allowed_bins.add(str(hermes_python.resolve()))
        if launcher_path is not None:
            allowed_bins.add(os.path.abspath(str(launcher_path)))
            with suppress(OSError):
                allowed_bins.add(str(launcher_path.resolve()))

        exe = str(info.get("exe") or "")
        argv0_abs = os.path.abspath(argv0) if os.path.isabs(argv0) else argv0
        argv0_res = ""
        if os.path.isabs(argv0):
            with suppress(OSError):
                argv0_res = str(Path(argv0).resolve())
        if not ({argv0_abs, argv0_res, exe} & allowed_bins):
            return False

    # CWD boundary check when supplied.
    proc_cwd = str(info.get("cwd") or "")
    if proc_cwd and (hermes_src is not None or profile_root is not None):
        try:
            resolved_cwd = Path(proc_cwd).resolve()
        except OSError:
            return False
        cwd_ok = False
        if hermes_src is not None and resolved_cwd == hermes_src.resolve():
            cwd_ok = True
        if profile_root is not None and resolved_cwd.is_relative_to(profile_root.resolve()):
            cwd_ok = True
        if not cwd_ok:
            return False

    return True


def _resolve_profile_control_sockets(hermes_home: Path) -> list[Path]:
    """Return candidate AF_UNIX control socket paths for a disposable ``hermes_home``."""
    candidates: list[Path] = []
    direct = hermes_home / "gateway.sock"
    if os.path.lexists(direct):
        candidates.append(direct)
    pointer = hermes_home / "gateway.sock.path"
    if pointer.is_file() and not pointer.is_symlink():
        with suppress(OSError):
            raw = pointer.read_text(encoding="utf-8", errors="replace").strip()
            if raw and os.path.isabs(raw):
                target = Path(raw)
                if os.path.lexists(target) and target not in candidates:
                    candidates.append(target)
    return candidates


def _is_unix_socket_listening(sock_path: Path, *, timeout: float = 0.5) -> bool:
    """Return True if an AF_UNIX socket accepts a local connection."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect(str(sock_path))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _query_control_socket_identify(
    hermes_home: Path, *, timeout: float = 1.0
) -> dict[str, Any] | None:
    """Query the disposable profile's gateway control socket ``identify`` verb."""
    for sock_path in _resolve_profile_control_sockets(hermes_home):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(timeout)
            sock.connect(str(sock_path))
            sock.sendall(b'{"protocol":1,"verb":"identify","id":1}\n')
            data = bytearray()
            while b"\n" not in data and len(data) < 65536:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data.extend(chunk)
            if not data:
                continue
            payload = json.loads(data.split(b"\n", 1)[0].decode("utf-8", errors="replace"))
            if isinstance(payload, dict) and payload.get("ok") is True:
                result = payload.get("result")
                if isinstance(result, dict):
                    return result
        except (OSError, ValueError):
            continue
        finally:
            sock.close()
    return None


def _is_loopback_port_listening(port: int, *, timeout: float = 0.5) -> bool:
    """Return True if ``127.0.0.1:<port>`` accepts a TCP connection."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_gateway_lock_held(hermes_home: Path) -> bool:
    """Return True if ``hermes_home/gateway.lock`` is currently held by another process."""
    lock_path = hermes_home / "gateway.lock"
    if fcntl is None or not lock_path.is_file() or lock_path.is_symlink():
        return False
    try:
        fd = os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    else:
        with suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _extract_loopback_port(api_origin: str) -> int | None:
    if not api_origin:
        return None
    parsed = urllib.parse.urlsplit(api_origin)
    if parsed.hostname in {"127.0.0.1", "localhost", "::1"} and parsed.port:
        return int(parsed.port)
    return None


def find_profile_gateway_pids(
    profile: IsolatedHermesProfile,
    *,
    hermes_src: Path | None = None,
    hermes_python: Path | None = None,
) -> list[int]:
    """Return verified live gateway PIDs strictly owned by ``profile.hermes_home``."""
    ancestors = _proc_ancestor_pids()
    resolved_home = profile.hermes_home.resolve()
    candidates: dict[int, int | float | None] = {}

    # 1. Profile PID and state files.
    for filename in ("gateway.pid", "gateway_state.json"):
        path = resolved_home / filename
        if not path.is_file() or path.is_symlink():
            continue
        with suppress(OSError, ValueError):
            rec = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(rec, dict):
                continue
            rec_home = rec.get("hermes_home")
            if rec_home and Path(str(rec_home)).resolve() != resolved_home:
                continue
            pid = rec.get("pid")
            if isinstance(pid, int) and pid > 1:
                candidates.setdefault(pid, rec.get("start_time"))

    # 2. Control socket identify answer.
    ident = _query_control_socket_identify(resolved_home, timeout=0.5)
    if isinstance(ident, dict) and isinstance(ident.get("pid"), int):
        candidates.setdefault(int(ident["pid"]), None)

    # 3. Same-UID /proc scan filtered strictly through exact profile identity checks.
    my_uid = os.getuid()
    with suppress(OSError):
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if pid in candidates or pid in ancestors:
                continue
            with suppress(OSError):
                if entry.stat().st_uid == my_uid:
                    candidates[pid] = None

    verified: list[int] = []
    for pid, expected_start in sorted(candidates.items()):
        info = _read_proc_info(pid)
        if _matches_profile_gateway_identity(
            pid,
            info,
            hermes_home=resolved_home,
            profile_root=profile.root,
            hermes_src=hermes_src,
            hermes_python=hermes_python,
            launcher_path=profile.launcher_path,
            expected_start_time=expected_start,
            ancestor_pids=ancestors,
        ):
            verified.append(pid)
    return verified


def reap_profile_gateway(
    profile: IsolatedHermesProfile,
    *,
    hermes_src: Path | None = None,
    hermes_python: Path | None = None,
    term_timeout_sec: float = 8.0,
    kill_timeout_sec: float = 5.0,
) -> list[int]:
    """Boundedly stop ONLY verified gateway processes owned by ``profile.hermes_home``.

    Never runs global ``hermes gateway stop``, never uses generic kill patterns, and
    re-checks exact ``/proc/<pid>`` identity (including kernel ``start_time``) before
    both ``SIGTERM`` and ``SIGKILL`` escalation.
    """
    ancestors = _proc_ancestor_pids()
    resolved_home = profile.hermes_home.resolve()
    pids = find_profile_gateway_pids(
        profile,
        hermes_src=hermes_src,
        hermes_python=hermes_python,
    )
    if not pids:
        return []

    targeted: dict[int, tuple[int | None, int | None]] = {}
    for pid in pids:
        info = _read_proc_info(pid)
        if not _matches_profile_gateway_identity(
            pid,
            info,
            hermes_home=resolved_home,
            profile_root=profile.root,
            hermes_src=hermes_src,
            hermes_python=hermes_python,
            launcher_path=profile.launcher_path,
            ancestor_pids=ancestors,
        ):
            continue
        assert info is not None
        start_time = info.get("start_time")
        pgid = info.get("pgid")
        targeted[pid] = (start_time, pgid)
        with suppress(ProcessLookupError, PermissionError, OSError):
            if pgid == pid:
                os.killpg(pid, signal.SIGTERM)
            else:
                os.kill(pid, signal.SIGTERM)

    def _still_matching(pid: int, start_time: int | None) -> bool:
        info = _read_proc_info(pid)
        return _matches_profile_gateway_identity(
            pid,
            info,
            hermes_home=resolved_home,
            profile_root=profile.root,
            hermes_src=hermes_src,
            hermes_python=hermes_python,
            launcher_path=profile.launcher_path,
            expected_start_time=start_time,
            ancestor_pids=ancestors,
        )

    deadline = time.monotonic() + max(0.0, term_timeout_sec)
    while time.monotonic() < deadline:
        remaining = [pid for pid, (st, _pg) in targeted.items() if _still_matching(pid, st)]
        if not remaining:
            return sorted(targeted.keys())
        time.sleep(0.05)

    # Bounded SIGKILL escalation only for PIDs whose exact identity still matches.
    for pid, (start_time, pgid) in targeted.items():
        if not _still_matching(pid, start_time):
            continue
        with suppress(ProcessLookupError, PermissionError, OSError):
            if pgid == pid:
                os.killpg(pid, signal.SIGKILL)
            else:
                os.kill(pid, signal.SIGKILL)

    kill_deadline = time.monotonic() + max(0.0, kill_timeout_sec)
    while time.monotonic() < kill_deadline:
        remaining = [pid for pid, (st, _pg) in targeted.items() if _still_matching(pid, st)]
        if not remaining:
            break
        time.sleep(0.05)

    return sorted(targeted.keys())


def assert_no_profile_gateway_running(
    profile: IsolatedHermesProfile,
    *,
    hermes_src: Path | None = None,
    hermes_python: Path | None = None,
    api_port: int | None = None,
) -> None:
    """Assert that zero gateway processes, control sockets, locks, or listeners remain for ``profile``."""
    live_pids = find_profile_gateway_pids(
        profile,
        hermes_src=hermes_src,
        hermes_python=hermes_python,
    )
    assert not live_pids, (
        f"Leftover gateway process(es) still running for isolated profile "
        f"{profile.hermes_home}: pids={live_pids}"
    )

    listening_sockets = [
        str(sock)
        for sock in _resolve_profile_control_sockets(profile.hermes_home.resolve())
        if _is_unix_socket_listening(sock)
    ]
    assert not listening_sockets, (
        f"Leftover gateway control socket(s) still listening for isolated profile "
        f"{profile.hermes_home}: {listening_sockets}"
    )

    assert not _is_gateway_lock_held(profile.hermes_home.resolve()), (
        f"gateway.lock is still held for isolated profile {profile.hermes_home}"
    )

    if api_port is not None:
        assert not _is_loopback_port_listening(api_port), (
            f"Leftover gateway loopback TCP listener on 127.0.0.1:{api_port} for "
            f"isolated profile {profile.hermes_home}"
        )


class IsolatedSessionsGateway:
    """Deliberately owned, disposable-profile ``gateway run --quiet --sessions-only`` child.

    Starting this owned process before ``hermes chat --oneshot`` prevents Hermes from
    auto-spawning an unmanaged detached ``--idle-exit`` daemon, and guarantees bounded
    teardown (plus an exact-identity profile reap safety net) on both success and failure.
    """

    def __init__(
        self,
        profile: IsolatedHermesProfile,
        *,
        hermes_src: Path,
        hermes_python: Path,
        log_path: Path | None = None,
        ready_timeout_sec: float = 30.0,
        term_timeout_sec: float = 8.0,
        kill_timeout_sec: float = 5.0,
    ) -> None:
        self.profile = profile
        self.hermes_src = hermes_src.resolve()
        self.hermes_python = hermes_python
        self.log_path = log_path or (profile.root / "sessions-gateway.log")
        self.ready_timeout_sec = ready_timeout_sec
        self.term_timeout_sec = term_timeout_sec
        self.kill_timeout_sec = kill_timeout_sec
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_handle: Any = None
        self.pid: int | None = None
        self.api_origin: str = ""
        self.api_port: int | None = None
        self.start_duration_sec: float = 0.0
        self.reaped_extra_pids: list[int] = []

    def start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        self._log_handle = self.log_path.open("wb")
        cmd = [
            str(self.profile.launcher_path),
            "--profile",
            "default",
            "gateway",
            "run",
            "--quiet",
            "--sessions-only",
        ]
        self._proc = subprocess.Popen(
            cmd,
            cwd=str(self.hermes_src),
            env=self.profile.env,
            stdin=subprocess.DEVNULL,
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self.pid = self._proc.pid
        try:
            self._wait_ready()
        except Exception:
            self.stop()
            raise
        self.start_duration_sec = time.monotonic() - t0

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + self.ready_timeout_sec
        last_ident: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                raise PreflightError(
                    f"Owned sessions-only gateway exited early (code={self._proc.returncode}). "
                    f"Log: {self._tail_log()}"
                )
            ident = _query_control_socket_identify(self.profile.hermes_home.resolve(), timeout=0.5)
            if isinstance(ident, dict):
                last_ident = ident
                state = str(ident.get("state") or "")
                ident_pid = ident.get("pid")
                if state == "ready" and (ident_pid is None or ident_pid == self.pid):
                    self.api_origin = str(ident.get("api_origin") or "")
                    self.api_port = _extract_loopback_port(self.api_origin)
                    return
            time.sleep(0.1)
        raise PreflightError(
            f"Owned sessions-only gateway did not become ready within {self.ready_timeout_sec}s "
            f"(last_identify={last_ident!r}). Log: {self._tail_log()}"
        )

    def _tail_log(self, max_chars: int = 1200) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")[-max_chars:]
        except OSError:
            return ""

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except OSError:
                proc.terminate()
            try:
                proc.wait(timeout=self.term_timeout_sec)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError:
                    proc.kill()
                with suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=self.kill_timeout_sec)
        if self._log_handle is not None:
            with suppress(OSError):
                self._log_handle.close()
            self._log_handle = None

        # Safety net: reap any secondary detached gateway strictly belonging to this profile.
        self.reaped_extra_pids = reap_profile_gateway(
            self.profile,
            hermes_src=self.hermes_src,
            hermes_python=self.hermes_python,
            term_timeout_sec=self.term_timeout_sec,
            kill_timeout_sec=self.kill_timeout_sec,
        )

    def __enter__(self) -> IsolatedSessionsGateway:
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()
