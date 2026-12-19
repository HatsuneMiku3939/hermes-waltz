"""Hermes source checkout hygiene and Python interpreter preflight checks."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from compat.harness.config import _SEMVER_RELEASE_TAG_RE, WALTZ_REPO_ROOT, PreflightError
from compat.harness.profile import build_clean_env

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
