"""Shared isolation harness, loopback Ollama lifecycle, and Hermes profile builders.

All helpers in this module are strictly opt-in test infrastructure living outside
default pytest ``testpaths``. They never read live ``~/.hermes``, never source
ambient ``.env`` files, never rely on PATH-selected ``hermes``, and deterministically
terminate only child processes they spawn.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Linux/POSIX primary target
    fcntl = None  # type: ignore[assignment]

WALTZ_REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_OLLAMA_MODEL = "qwen3:4b-instruct"
DEFAULT_OLLAMA_CONTEXT_LENGTH = 65536
_SEMVER_RELEASE_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+$")

# Environment variables intentionally scrubbed so live credentials or user profiles
# can never leak into compatibility tests.
_STRIPPED_ENV_PREFIXES = (
    "HERMES_",
    "OPENAI_",
    "OPENROUTER_",
    "ANTHROPIC_",
    "GEMINI_",
    "GOOGLE_",
    "DISCORD_",
    "TELEGRAM_",
    "SLACK_",
    "NOUS_",
    "OLLAMA_",
    "HF_",
    "FAL_",
    "KIMI_",
    "GLM_",
    "MINIMAX_",
    "DEEPINFRA_",
    "NVIDIA_",
    "XIAOMI_",
    "ARCEE",
    "AZURE_",
    "AWS_",
)

_SAFE_PASSTHROUGH_VARS = (
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TERM",
    "USER",
    "LOGNAME",
)


class PreflightError(RuntimeError):
    """Raised when required pinned inputs or local Ollama preflight fail.

    Kept distinct from compatibility assertion failures so operators can tell
    environment/model setup issues apart from Hermes-Waltz boundary regressions.
    """


@dataclass(frozen=True)
class CompatConfig:
    """Explicitly provisioned inputs for a compatibility test run."""

    hermes_src: Path
    hermes_python: Path
    waltz_repo: Path = WALTZ_REPO_ROOT
    ollama_models_dir: Path | None = None
    ollama_model: str = DEFAULT_OLLAMA_MODEL
    ollama_bin: str = "ollama"
    ollama_context_length: int = DEFAULT_OLLAMA_CONTEXT_LENGTH
    ollama_kv_cache_type: str = ""
    ollama_skip_pull: bool = False
    ollama_pull_timeout_sec: float = 300.0
    ollama_ready_timeout_sec: float = 30.0
    workdir: Path | None = None
    hermes_commit: str = ""
    hermes_tag: str = ""

    @classmethod
    def from_env(cls) -> CompatConfig:
        raw_src = os.environ.get("WALTZ_COMPAT_HERMES_SRC", "").strip()
        raw_py = os.environ.get("WALTZ_COMPAT_HERMES_PYTHON", "").strip()
        if not raw_src or not raw_py:
            raise PreflightError(
                "Missing explicit pinned upstream inputs. Set WALTZ_COMPAT_HERMES_SRC and "
                "WALTZ_COMPAT_HERMES_PYTHON, or run via `python compat/run.py --hermes-src ... "
                "--hermes-python ...`. Live/PATH-selected Hermes is intentionally disallowed."
            )
        raw_src_path = Path(os.path.abspath(raw_src))
        # Preserve symlink path for venv interpreters so Python finds pyvenv.cfg.
        hermes_python = Path(os.path.abspath(raw_py))
        if not hermes_python.is_file() or not os.access(hermes_python, os.X_OK):
            raise PreflightError(f"Invalid --hermes-python ({hermes_python}): executable not found")

        raw_models = os.environ.get("WALTZ_COMPAT_OLLAMA_MODELS", "").strip()
        ollama_models_dir = Path(raw_models).resolve() if raw_models else None
        raw_workdir = os.environ.get("WALTZ_COMPAT_WORKDIR", "").strip()
        workdir = Path(raw_workdir).resolve() if raw_workdir else None
        raw_ctx = os.environ.get("WALTZ_COMPAT_OLLAMA_CONTEXT_LENGTH", "").strip()
        ctx_len = int(raw_ctx) if raw_ctx else DEFAULT_OLLAMA_CONTEXT_LENGTH

        expected_tag = os.environ.get("WALTZ_COMPAT_HERMES_TAG", "").strip()
        commit, tag = validate_hermes_source_checkout(raw_src_path, expected_tag=expected_tag)
        hermes_src = raw_src_path.resolve()

        return cls(
            hermes_src=hermes_src,
            hermes_python=hermes_python,
            waltz_repo=WALTZ_REPO_ROOT,
            ollama_models_dir=ollama_models_dir,
            ollama_model=os.environ.get("WALTZ_COMPAT_OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL).strip()
            or DEFAULT_OLLAMA_MODEL,
            ollama_bin=os.environ.get("WALTZ_COMPAT_OLLAMA_BIN", "ollama").strip() or "ollama",
            ollama_context_length=ctx_len,
            ollama_kv_cache_type=os.environ.get("WALTZ_COMPAT_OLLAMA_KV_CACHE_TYPE", "").strip(),
            ollama_skip_pull=os.environ.get("WALTZ_COMPAT_OLLAMA_SKIP_PULL", "").strip().lower()
            in {"1", "true", "yes"},
            ollama_pull_timeout_sec=float(
                os.environ.get("WALTZ_COMPAT_OLLAMA_PULL_TIMEOUT", "300")
            ),
            ollama_ready_timeout_sec=float(
                os.environ.get("WALTZ_COMPAT_OLLAMA_READY_TIMEOUT", "30")
            ),
            workdir=workdir,
            hermes_commit=commit,
            hermes_tag=tag,
        )


_FORBIDDEN_DOTENV_NAMES = frozenset(
    {
        ".env",
        ".op.env",
        ".env.local",
        ".env.development",
        ".env.development.local",
        ".env.test",
        ".env.test.local",
        ".env.production",
        ".env.production.local",
    }
)


def _build_sanitized_git_env() -> dict[str, str]:
    """Minimal environment for git metadata/status checks, blocking ambient GIT_* overrides."""
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
        "LANG": "C",
    }


def _git_stdout(repo_dir: Path, args: list[str]) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            env=_build_sanitized_git_env(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _is_forbidden_dotenv_name(name: str) -> bool:
    if name in _FORBIDDEN_DOTENV_NAMES:
        return True
    return name.startswith(".env.") and name != ".env.example"


def _parse_git_status_porcelain_z(raw: bytes) -> list[tuple[str, str]]:
    """Parse ``git status --porcelain=v1 -z`` records into ``(xy, path)`` pairs."""
    entries: list[tuple[str, str]] = []
    tokens = raw.split(b"\x00")
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        idx += 1
        if not tok:
            continue
        if len(tok) < 4:
            continue
        xy = tok[:2].decode("utf-8", errors="replace")
        path = tok[3:].decode("utf-8", errors="replace")
        entries.append((xy, path))
        # Renamed/copied records carry an additional NUL-terminated source path.
        if xy[0] in {"R", "C"} or xy[1] in {"R", "C"}:
            idx += 1
    return entries


def _is_allowed_ignored_checkout_entry(repo_root: Path, rel_path: str) -> tuple[bool, str]:
    """Allow only benign PM/Python build artifacts created in a clean disposable checkout."""
    normalized = rel_path.rstrip("/")
    parts = Path(normalized).parts
    if not parts:
        return False, "empty ignored path"
    if any(_is_forbidden_dotenv_name(part) for part in parts):
        return False, f"forbidden dotenv path: {rel_path}"

    # Pure Python bytecode / pytest cache / editable egg-info / Hermes bytecode fingerprint.
    if (
        normalized == "__pycache__"
        or normalized.endswith("/__pycache__")
        or normalized.endswith((".pyc", ".pyo"))
        or normalized == ".pytest_cache"
        or normalized == "hermes_agent.egg-info"
        or normalized == ".bytecode-fingerprint"
    ):
        target = repo_root / normalized
        if target.is_symlink():
            return False, f"symlink in ignored build artifact: {rel_path}"
        if normalized == ".bytecode-fingerprint" and not target.is_file():
            return False, f"non-regular .bytecode-fingerprint entry: {rel_path}"
        if target.is_dir():
            for walk_root, dirnames, filenames in os.walk(target, followlinks=False):
                wroot = Path(walk_root)
                for name in (*dirnames, *filenames):
                    child = wroot / name
                    if child.is_symlink():
                        return False, f"symlink inside ignored build artifact: {child}"
                    if _is_forbidden_dotenv_name(name):
                        return False, f"dotenv file inside ignored build artifact: {child}"
        return True, ""

    # `source ./activate` creates `.hermes/bin/hermes` and `.hermes/bin/hermes-acp`.
    # Permit `.hermes/` ONLY when it contains exclusively regular files under `.hermes/bin/`.
    if normalized == ".hermes" or normalized.startswith(".hermes/"):
        hermes_dir = repo_root / ".hermes"
        if hermes_dir.is_symlink():
            return False, "symlinked .hermes directory in checkout"
        if hermes_dir.is_dir():
            for walk_root, dirnames, filenames in os.walk(hermes_dir, followlinks=False):
                wroot = Path(walk_root)
                rel_dir = wroot.relative_to(hermes_dir)
                for dname in dirnames:
                    dpath = wroot / dname
                    if dpath.is_symlink():
                        return False, f"symlink inside .hermes: {dpath}"
                    if rel_dir == Path(".") and dname != "bin":
                        return False, f"unexpected directory inside checkout .hermes/: {dname}"
                    if rel_dir != Path("."):
                        return (
                            False,
                            f"unexpected nested directory inside checkout .hermes/: {dpath}",
                        )
                for fname in filenames:
                    fpath = wroot / fname
                    if fpath.is_symlink():
                        return False, f"symlink inside .hermes: {fpath}"
                    if _is_forbidden_dotenv_name(fname) or rel_dir != Path("bin"):
                        return (
                            False,
                            f"unexpected file inside checkout .hermes/: {fpath.relative_to(repo_root)}",
                        )
        return True, ""

    return False, f"disallowed ignored entry in checkout: {rel_path}"


def validate_hermes_source_checkout(
    repo_dir: Path,
    *,
    expected_tag: str = "",
) -> tuple[str, str]:
    """Enforce a clean disposable Hermes checkout boundary before any Python or CLI invocation.

    Rejects symlinked roots, non-git directories, tag/HEAD mismatches, dirty tracked or
    untracked files, ignored root/nested ``.env`` or ``.op.env`` files, disallowed ignored
    files, and any symlinks that escape the checkout boundary or are not tracked in git.
    """
    raw_path = Path(os.path.abspath(str(repo_dir)))
    if raw_path.is_symlink():
        raise PreflightError(
            f"--hermes-src must be a clean disposable directory, not a symlink: {raw_path}"
        )
    if not raw_path.is_dir():
        raise PreflightError(f"--hermes-src directory does not exist: {raw_path}")

    resolved = raw_path.resolve()
    main_py = resolved / "hermes_cli" / "main.py"
    if not main_py.is_file() or main_py.is_symlink():
        raise PreflightError(
            f"--hermes-src is missing a regular hermes_cli/main.py file: {resolved}"
        )

    # Explicit root dotenv fail-fast before git queries (Hermes CLI auto-loads PROJECT_ROOT/.env).
    for name in sorted(_FORBIDDEN_DOTENV_NAMES):
        candidate = resolved / name
        if candidate.exists() or candidate.is_symlink():
            raise PreflightError(
                f"--hermes-src contains forbidden dotenv file {name!r} ({candidate}); "
                "refusing to run against a checkout that could leak credentials via Hermes CLI"
            )

    toplevel = _git_stdout(resolved, ["rev-parse", "--show-toplevel"])
    if not toplevel or Path(toplevel).resolve() != resolved:
        raise PreflightError(
            f"--hermes-src must be the root of a git checkout (got toplevel={toplevel!r}): "
            f"{resolved}"
        )

    commit, tag = resolve_hermes_git_identity(resolved, expected_tag=expected_tag)
    if not commit:
        raise PreflightError(f"--hermes-src has no resolvable HEAD commit: {resolved}")

    # Inspect working tree cleanliness including untracked and ignored files.
    status_proc = subprocess.run(
        [
            "git",
            "-C",
            str(resolved),
            "status",
            "--porcelain=v1",
            "--ignored=matching",
            "--untracked-files=all",
            "-z",
        ],
        env=_build_sanitized_git_env(),
        capture_output=True,
        timeout=30,
        check=False,
    )
    if status_proc.returncode != 0:
        err = status_proc.stderr.decode("utf-8", errors="replace").strip()
        raise PreflightError(f"git status failed for --hermes-src ({resolved}): {err}")

    dirty_entries: list[str] = []
    disallowed_ignored: list[str] = []
    for xy, rel_path in _parse_git_status_porcelain_z(status_proc.stdout):
        if xy == "!!":
            allowed, reason = _is_allowed_ignored_checkout_entry(resolved, rel_path)
            if not allowed:
                disallowed_ignored.append(reason)
        else:
            dirty_entries.append(f"{xy} {rel_path}")

    if dirty_entries:
        preview = ", ".join(dirty_entries[:8])
        suffix = f" (+{len(dirty_entries) - 8} more)" if len(dirty_entries) > 8 else ""
        raise PreflightError(
            f"--hermes-src is not a clean checkout ({len(dirty_entries)} dirty/untracked "
            f"entry(ies): {preview}{suffix}). Use a fresh disposable release checkout."
        )
    if disallowed_ignored:
        preview = "; ".join(disallowed_ignored[:6])
        raise PreflightError(
            f"--hermes-src failed clean checkout boundary check: {preview}. "
            "Remove local/ignored files (especially .env/.op.env) or use a fresh clone."
        )

    # Audit every symlink inside the checkout (excluding .git) to prevent boundary escapes.
    ls_proc = subprocess.run(
        ["git", "-C", str(resolved), "ls-files", "-s", "-z"],
        env=_build_sanitized_git_env(),
        capture_output=True,
        timeout=30,
        check=False,
    )
    if ls_proc.returncode != 0:
        raise PreflightError(f"git ls-files failed for --hermes-src ({resolved})")
    tracked_symlinks: set[str] = set()
    for raw_entry in ls_proc.stdout.split(b"\x00"):
        if not raw_entry:
            continue
        meta, _, rel_bytes = raw_entry.partition(b"\t")
        if meta.startswith(b"120000 ") and rel_bytes:
            tracked_symlinks.add(rel_bytes.decode("utf-8", errors="replace"))

    for walk_root, dirnames, filenames in os.walk(resolved, topdown=True, followlinks=False):
        if ".git" in dirnames:
            dirnames.remove(".git")
        wroot = Path(walk_root)
        for name in (*dirnames, *filenames):
            entry = wroot / name
            if not entry.is_symlink():
                continue
            rel = entry.relative_to(resolved).as_posix()
            if _is_forbidden_dotenv_name(name):
                raise PreflightError(f"--hermes-src contains forbidden dotenv symlink: {rel}")
            target = entry.resolve(strict=False)
            if not target.is_relative_to(resolved):
                raise PreflightError(
                    f"--hermes-src contains symlink escaping checkout boundary: {rel} -> {target}"
                )
            if not target.exists():
                raise PreflightError(f"--hermes-src contains dangling symlink: {rel} -> {target}")
            if rel not in tracked_symlinks:
                raise PreflightError(
                    f"--hermes-src contains untracked/ignored symlink: {rel} -> {target}"
                )

    return commit, tag


def verify_hermes_python_preflight(
    *,
    hermes_src: Path,
    hermes_python: Path,
    waltz_repo: Path = WALTZ_REPO_ROOT,
) -> dict[str, str]:
    """Validate ``--hermes-python`` inside a sanitized env and forbid installed-Hermes fallback."""
    resolved_src = hermes_src.resolve()
    if not hermes_python.is_file() or not os.access(hermes_python, os.X_OK):
        raise PreflightError(f"--hermes-python is not an executable file: {hermes_python}")

    with tempfile.TemporaryDirectory(prefix="waltz-preflight-") as tmp_dir:
        tmp_root = Path(tmp_dir)
        home_dir = tmp_root / "home"
        hermes_home = tmp_root / "hermes-home"
        home_dir.mkdir(parents=True, exist_ok=True)
        hermes_home.mkdir(parents=True, exist_ok=True)

        clean_env = build_clean_env(
            home_dir=home_dir,
            hermes_home=hermes_home,
            hermes_src=resolved_src,
            waltz_repo=waltz_repo,
        )

        # Probe 1: Run WITHOUT PYTHONPATH to prove the interpreter does not resolve
        # hermes_cli/gateway/agent from an installed or mismatched Hermes location.
        probe_no_pypath_env = dict(clean_env)
        probe_no_pypath_env.pop("PYTHONPATH", None)
        no_fallback_script = (
            "import importlib.util, json, pathlib, sys\n"
            "expected = pathlib.Path(sys.argv[1]).resolve()\n"
            "outside = {}\n"
            "for mod in ('hermes_cli', 'gateway', 'agent'):\n"
            "    spec = importlib.util.find_spec(mod)\n"
            "    if spec is None:\n"
            "        continue\n"
            "    origin = spec.origin\n"
            "    if origin and origin != 'namespace':\n"
            "        resolved = pathlib.Path(origin).resolve()\n"
            "    elif spec.submodule_search_locations:\n"
            "        resolved = pathlib.Path(list(spec.submodule_search_locations)[0]).resolve()\n"
            "    else:\n"
            "        continue\n"
            "    if not resolved.is_relative_to(expected):\n"
            "        outside[mod] = str(resolved)\n"
            "print(json.dumps({'outside': outside}))\n"
        )
        probe1 = subprocess.run(
            [str(hermes_python), "-s", "-c", no_fallback_script, str(resolved_src)],
            cwd=str(home_dir),
            env=probe_no_pypath_env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if probe1.returncode != 0:
            raise PreflightError(
                f"--hermes-python failed sanitized fallback probe: {probe1.stderr.strip()}"
            )
        try:
            probe1_data = json.loads(probe1.stdout.strip() or "{}")
        except json.JSONDecodeError as exc:
            raise PreflightError(
                f"--hermes-python produced invalid preflight output: {probe1.stdout!r}"
            ) from exc
        outside = probe1_data.get("outside") or {}
        if outside:
            details = ", ".join(f"{mod}={path}" for mod, path in sorted(outside.items()))
            raise PreflightError(
                f"--hermes-python resolves Hermes module(s) outside --hermes-src ({resolved_src}): "
                f"{details}. Refusing to fall back to an installed or mismatched Hermes."
            )

        # Probe 2: Run WITH clean pinned PYTHONPATH to confirm pytest and exact hermes_cli origin.
        pinned_probe_script = (
            "import importlib.util, json, pathlib, sys, pytest\n"
            "spec = importlib.util.find_spec('hermes_cli.main')\n"
            "origin = str(pathlib.Path(spec.origin).resolve()) if (spec and spec.origin) else ''\n"
            "print(json.dumps({\n"
            "    'python_version': sys.version.split()[0],\n"
            "    'pytest_version': pytest.__version__,\n"
            "    'hermes_cli_origin': origin,\n"
            "    'executable': sys.executable,\n"
            "}))\n"
        )
        probe2 = subprocess.run(
            [str(hermes_python), "-s", "-c", pinned_probe_script],
            cwd=str(home_dir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if probe2.returncode != 0:
            raise PreflightError(
                f"--hermes-python failed pytest/import preflight check: {probe2.stderr.strip()}"
            )
        try:
            info = json.loads(probe2.stdout.strip())
        except json.JSONDecodeError as exc:
            raise PreflightError(
                f"--hermes-python produced invalid pytest preflight JSON: {probe2.stdout!r}"
            ) from exc

        origin = str(info.get("hermes_cli_origin") or "")
        if not origin or not Path(origin).resolve().is_relative_to(resolved_src):
            raise PreflightError(
                f"--hermes-python resolved hermes_cli.main to {origin!r}, outside --hermes-src "
                f"({resolved_src})"
            )

        py_ver = str(info.get("python_version") or "")
        pytest_ver = str(info.get("pytest_version") or "")
        return {
            "python_version": py_ver,
            "pytest_version": pytest_ver,
            "python_and_pytest": f"{py_ver} {pytest_ver}".strip(),
            "hermes_cli_origin": origin,
            "executable": str(info.get("executable") or ""),
        }


def create_run_root(workdir: Path) -> Path:
    """Create a collision-free, private (0700) ``run-*`` directory under ``workdir``."""
    workdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(time.time()))
    created = Path(tempfile.mkdtemp(prefix=f"run-{stamp}-", dir=str(workdir)))
    return created


def resolve_hermes_git_identity(repo_dir: Path, *, expected_tag: str = "") -> tuple[str, str]:
    """Return ``(head_commit, selected_tag)`` preferring official release tags over canary aliases.

    When ``expected_tag`` is specified, verify that the tag exists in ``repo_dir`` and
    that its peeled commit SHA matches ``HEAD``; raise ``PreflightError`` otherwise.
    """
    commit = _git_stdout(repo_dir, ["rev-parse", "HEAD"])
    cleaned_expected = expected_tag.strip()
    if cleaned_expected:
        peeled = _git_stdout(repo_dir, ["rev-parse", f"refs/tags/{cleaned_expected}^{{commit}}"])
        if not peeled:
            raise PreflightError(
                f"Requested --hermes-tag {cleaned_expected!r} does not exist in {repo_dir}"
            )
        if commit and peeled != commit:
            raise PreflightError(
                f"Requested --hermes-tag {cleaned_expected!r} peels to {peeled}, "
                f"which does not match HEAD ({commit}) in {repo_dir}"
            )
        return commit, cleaned_expected

    raw_tags = _git_stdout(repo_dir, ["tag", "--points-at", "HEAD"])
    tags = [line.strip() for line in raw_tags.splitlines() if line.strip()]
    if tags:
        official = sorted(t for t in tags if _SEMVER_RELEASE_TAG_RE.fullmatch(t))
        if official:
            return commit, official[-1]
        non_prerelease = sorted(
            t
            for t in tags
            if not any(tok in t.lower() for tok in ("canary", "rc", "alpha", "beta", "dev"))
        )
        if non_prerelease:
            return commit, non_prerelease[-1]
        non_canary = sorted(t for t in tags if "canary" not in t.lower())
        if non_canary:
            return commit, non_canary[-1]
        return commit, sorted(tags)[0]

    fallback_tag = _git_stdout(repo_dir, ["describe", "--tags", "--exact-match"])
    return commit, fallback_tag


def find_free_loopback_port() -> int:
    """Bind an ephemeral TCP port on 127.0.0.1 and return its port number."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def resolve_ollama_bin(configured: str = "ollama") -> str:
    """Resolve the ollama binary path without relying on live Hermes directories."""
    if os.path.isabs(configured) and os.access(configured, os.X_OK):
        return configured
    found = shutil.which(configured)
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / configured
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    raise PreflightError(f"Ollama CLI binary not found: {configured!r}")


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


@dataclass
class OllamaModelInfo:
    """Identity and metadata reported by the local loopback Ollama server."""

    name: str
    digest: str = ""
    size_bytes: int = 0
    parameter_size: str = ""
    quantization_level: str = ""
    family: str = ""
    pulled: bool = False
    pull_duration_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "digest": self.digest,
            "size_bytes": self.size_bytes,
            "parameter_size": self.parameter_size,
            "quantization_level": self.quantization_level,
            "family": self.family,
            "pulled": self.pulled,
            "pull_duration_sec": round(self.pull_duration_sec, 3),
        }


class LoopbackOllamaServer:
    """Manages an isolated, loopback-only ``ollama serve`` child process.

    Starts on a free ``127.0.0.1:<port>`` with ``OLLAMA_NO_CLOUD=1``,
    ``OLLAMA_NUM_PARALLEL=1``, ``OLLAMA_CONTEXT_LENGTH=65536`` (configurable),
    and terminates ONLY the child process it spawned on exit or failure.
    """

    def __init__(
        self,
        *,
        models_dir: Path,
        log_path: Path,
        ollama_bin: str = "ollama",
        context_length: int = DEFAULT_OLLAMA_CONTEXT_LENGTH,
        kv_cache_type: str = "",
        ready_timeout_sec: float = 30.0,
    ) -> None:
        self.models_dir = models_dir
        self.log_path = log_path
        self.ollama_bin = resolve_ollama_bin(ollama_bin)
        self.context_length = context_length
        self.kv_cache_type = kv_cache_type
        self.ready_timeout_sec = ready_timeout_sec
        self.port: int = 0
        self.host: str = ""
        self.base_url: str = ""
        self.openai_base_url: str = ""
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_handle: Any = None
        self.start_duration_sec: float = 0.0

    def start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.port = find_free_loopback_port()
        self.host = f"127.0.0.1:{self.port}"
        self.base_url = f"http://{self.host}"
        self.openai_base_url = f"{self.base_url}/v1"

        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(self.models_dir.parent / "ollama-home"),
            "OLLAMA_HOST": self.host,
            "OLLAMA_MODELS": str(self.models_dir),
            "OLLAMA_NO_CLOUD": "1",
            "OLLAMA_NUM_PARALLEL": "1",
            "OLLAMA_CONTEXT_LENGTH": str(self.context_length),
            "OLLAMA_MAX_LOADED_MODELS": "1",
        }
        Path(env["HOME"]).mkdir(parents=True, exist_ok=True)
        if self.kv_cache_type:
            env["OLLAMA_FLASH_ATTENTION"] = "1"
            env["OLLAMA_KV_CACHE_TYPE"] = self.kv_cache_type

        t0 = time.monotonic()
        self._log_handle = self.log_path.open("wb")
        self._proc = subprocess.Popen(
            [self.ollama_bin, "serve"],
            env=env,
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            self._wait_ready()
        except Exception:
            self.stop()
            raise
        self.start_duration_sec = time.monotonic() - t0

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + self.ready_timeout_sec
        last_err = ""
        while time.monotonic() < deadline:
            if self._proc is not None and self._proc.poll() is not None:
                raise PreflightError(
                    f"Loopback ollama serve exited early (code={self._proc.returncode}). "
                    f"Log: {self._tail_log()}"
                )
            try:
                with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=2.0) as resp:
                    if resp.status == 200:
                        return
            except Exception as exc:
                last_err = str(exc)
            time.sleep(0.2)
        raise PreflightError(
            f"Loopback ollama serve did not become ready within {self.ready_timeout_sec}s "
            f"at {self.base_url}: {last_err}. Log: {self._tail_log()}"
        )

    def _tail_log(self, max_chars: int = 1000) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
            return text[-max_chars:]
        except OSError:
            return ""

    def list_models(self) -> list[dict[str, Any]]:
        with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=10.0) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        models = payload.get("models")
        return list(models) if isinstance(models, list) else []

    def ensure_model(
        self,
        model_name: str,
        *,
        skip_pull: bool = False,
        pull_timeout_sec: float = 300.0,
    ) -> OllamaModelInfo:
        """Verify model exists locally (or pull from official Ollama registry) and return digest."""
        entry = self._find_model_entry(model_name)
        pulled = False
        pull_dur = 0.0
        if entry is None:
            if skip_pull:
                raise PreflightError(
                    f"Ollama model {model_name!r} not found in {self.models_dir} and "
                    "--skip-pull was set."
                )
            t0 = time.monotonic()
            pull_env = {
                "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                "HOME": str(self.models_dir.parent / "ollama-home"),
                "OLLAMA_HOST": self.host,
                "OLLAMA_MODELS": str(self.models_dir),
                "OLLAMA_NO_CLOUD": "1",
            }
            try:
                proc = subprocess.run(
                    [self.ollama_bin, "pull", model_name],
                    env=pull_env,
                    capture_output=True,
                    text=True,
                    timeout=pull_timeout_sec,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise PreflightError(
                    f"Timed out pulling Ollama model {model_name!r} after {pull_timeout_sec}s"
                ) from exc
            pull_dur = time.monotonic() - t0
            if proc.returncode != 0:
                raise PreflightError(
                    f"Failed to pull Ollama model {model_name!r} (exit={proc.returncode}): "
                    f"{(proc.stderr or proc.stdout).strip()[-400:]}"
                )
            pulled = True
            entry = self._find_model_entry(model_name)
            if entry is None:
                raise PreflightError(
                    f"Ollama pull succeeded for {model_name!r}, but model not listed in /api/tags"
                )

        details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
        return OllamaModelInfo(
            name=str(entry.get("name") or model_name),
            digest=str(entry.get("digest") or ""),
            size_bytes=int(entry.get("size") or 0),
            parameter_size=str(details.get("parameter_size") or ""),
            quantization_level=str(details.get("quantization_level") or ""),
            family=str(details.get("family") or ""),
            pulled=pulled,
            pull_duration_sec=pull_dur,
        )

    def _find_model_entry(self, model_name: str) -> dict[str, Any] | None:
        wanted = model_name.strip()
        wanted_alt = f"{wanted}:latest" if ":" not in wanted else wanted
        for item in self.list_models():
            name = str(item.get("name") or "")
            if name in {wanted, wanted_alt}:
                return item
        return None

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
                proc.wait(timeout=8.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError:
                    proc.kill()
                proc.wait(timeout=5.0)
        if self._log_handle is not None:
            with suppress(OSError):
                self._log_handle.close()
            self._log_handle = None

    def __enter__(self) -> LoopbackOllamaServer:
        self.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.stop()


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


@dataclass
class EvidenceRecorder:
    """Collects structured per-test pytest outcomes separately from supplemental evidence."""

    hermes_src: str
    hermes_python: str
    hermes_commit: str
    hermes_tag: str
    ollama_model: dict[str, Any] = field(default_factory=dict)
    preflight_error: str = ""
    tests: dict[str, dict[str, Any]] = field(default_factory=dict)
    supplemental_evidence: dict[str, dict[str, Any]] = field(default_factory=dict)
    notes: dict[str, Any] = field(default_factory=dict)

    def record(self, name: str, data: dict[str, Any]) -> None:
        """Record supplemental per-scenario telemetry without polluting pytest test counts."""
        self.supplemental_evidence[name] = data

    def record_phase(
        self,
        nodeid: str,
        when: str,
        outcome: str,
        *,
        duration_sec: float | None = None,
        failure_kind: str = "",
        error_summary: str = "",
    ) -> None:
        """Record a pytest ``setup``, ``call``, or ``teardown`` report for ``nodeid``."""
        entry = self.tests.setdefault(nodeid, {"phases": {}})
        phases: dict[str, dict[str, Any]] = entry.setdefault("phases", {})
        phase_data: dict[str, Any] = {"outcome": outcome}
        if duration_sec is not None:
            phase_data["duration_sec"] = round(float(duration_sec), 3)
        if failure_kind:
            phase_data["failure_kind"] = failure_kind
        if error_summary:
            phase_data["error_summary"] = error_summary
        phases[when] = phase_data

        # Compute authoritative overall test outcome across all observed phases.
        setup_out = phases.get("setup", {}).get("outcome")
        call_out = phases.get("call", {}).get("outcome")
        teardown_out = phases.get("teardown", {}).get("outcome")

        if setup_out == "failed" or teardown_out == "failed":
            entry["outcome"] = "error"
        elif call_out == "failed":
            entry["outcome"] = "failed"
        elif setup_out == "skipped" or call_out == "skipped":
            entry["outcome"] = "skipped"
        elif call_out == "passed" or (setup_out == "passed" and "outcome" not in entry):
            entry["outcome"] = "passed"

        if failure_kind and (outcome == "failed" or "failure_kind" not in entry):
            entry["failure_kind"] = failure_kind
        if error_summary and (outcome == "failed" or "error_summary" not in entry):
            entry["error_summary"] = error_summary

        phase_durations = [
            float(p["duration_sec"])
            for p in phases.values()
            if isinstance(p.get("duration_sec"), (int, float))
        ]
        if phase_durations:
            entry["duration_sec"] = round(sum(phase_durations), 3)

    def summary(self) -> dict[str, int]:
        counts = {"total": 0, "passed": 0, "failed": 0, "error": 0, "skipped": 0}
        for entry in self.tests.values():
            counts["total"] += 1
            out = str(entry.get("outcome") or "")
            if out in counts:
                counts[out] += 1
        return counts

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "hermes_src": self.hermes_src,
            "hermes_python": self.hermes_python,
            "hermes_commit": self.hermes_commit,
            "hermes_tag": self.hermes_tag,
            "ollama_model": self.ollama_model,
            "preflight_error": self.preflight_error,
            "summary": self.summary(),
            "tests": self.tests,
            "supplemental_evidence": self.supplemental_evidence,
            "notes": self.notes,
        }
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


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
        hc = sys.modules["hermes_constants"]
        if hasattr(hc, "_PINNED_PROCESS_HERMES_HOME"):
            hc._PINNED_PROCESS_HERMES_HOME = None
    if "hermes_cli.plugins" in sys.modules:
        pm = sys.modules["hermes_cli.plugins"]
        mgr = getattr(pm, "_plugin_manager", None)
        if mgr is not None:
            with suppress(Exception):
                mgr.unload(None)
        pm._plugin_manager = None
    if "gateway.session_context" in sys.modules:
        sys.modules["gateway.session_context"].reset_session_vars()
    if "agent.secret_scope" in sys.modules:
        ss = sys.modules["agent.secret_scope"]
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
