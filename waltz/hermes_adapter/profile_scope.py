"""Owner-scoped Hermes home, secret-scope, and subprocess environment contracts.

This module isolates Hermes multi-profile context binding inside
``waltz/hermes_adapter/`` while keeping all Hermes imports lazy so standalone
callers without Hermes installed can still import Waltz.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Callable, Collection, Iterator, Mapping
from pathlib import Path
from typing import Any, cast

_BASE_SUBPROCESS_ENV_ALLOWLIST: tuple[str, ...] = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TERM",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)

_WINDOWS_SUBPROCESS_ENV_ALLOWLIST: tuple[str, ...] = (
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "WINDIR",
)

_SUBPROCESS_TEMP_ENV_VARS: tuple[str, ...] = (
    "TMPDIR",
    "TMP",
    "TEMP",
    "HERMES_SCRATCH_DIR",
)

_BLOCKED_LAUNCH_CREDENTIAL_NAMES: frozenset[str] = frozenset(
    {
        "HERMES_HOME",
        "HERMES_PROFILE",
        "HERMES_REAL_HOME",
        "HERMES_SCRATCH_DIR",
        "NODE_OPTIONS",
        "HOME",
        "TMPDIR",
        "TMP",
        "TEMP",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PATH",
        "SHELL",
        "USER",
        "LOGNAME",
        "PWD",
        "ENV",
        "BASH_ENV",
        "VIRTUAL_ENV",
        "IFS",
        "CDPATH",
        "GLOBIGNORE",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "SYSTEMROOT",
        "COMSPEC",
        "PATHEXT",
        "WINDIR",
        "LOCALAPPDATA",
        "APPDATA",
    }
)

_BLOCKED_LAUNCH_CREDENTIAL_PREFIXES: tuple[str, ...] = (
    "_HERMES_",
    "HERMES_SESSION_",
    "HERMES_PLUGIN_",
    "HERMES_GATEWAY_",
    "GATEWAY_",
    "PYTHON",
    "LD_",
    "DYLD_",
    "BASH_",
    "SSH_",
    "XDG_",
    "UV_",
    "PIP_",
    "VIRTUAL_ENV",
)

_APPROVED_LAUNCH_CREDENTIAL_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")

_APPROVED_LAUNCH_CREDENTIAL_SUFFIXES: tuple[str, ...] = (
    "_API_KEY",
    "_TOKEN",
    "_SECRET",
    "_PASSWORD",
    "_CREDENTIAL",
    "_CREDENTIALS",
    "_KEY",
)


def _normalize_owner_home(owner_home: Path | str | None) -> Path | None:
    if owner_home is None:
        return None
    raw = str(owner_home).strip()
    if not raw:
        return None
    return owner_home if isinstance(owner_home, Path) else Path(raw)


def is_module_missing(exc: ImportError, expected_module: str) -> bool:
    """Return True only when *exc* indicates *expected_module* itself is absent."""
    if not isinstance(exc, ModuleNotFoundError) or not exc.name:
        return False
    parts = expected_module.split(".")
    valid_names = {".".join(parts[:idx]) for idx in range(1, len(parts) + 1)}
    return exc.name in valid_names


def import_hermes_constants() -> Any | None:
    try:
        import hermes_constants
    except ImportError as exc:
        if is_module_missing(exc, "hermes_constants"):
            return None
        raise
    return hermes_constants


def _import_secret_scope() -> Any | None:
    try:
        import agent.secret_scope as secret_scope
    except ImportError as exc:
        if is_module_missing(exc, "agent.secret_scope"):
            return None
        raise
    return secret_scope


def _require_callable(module: Any, attr_name: str) -> Callable[..., Any]:
    attr = getattr(module, attr_name, None)
    if not callable(attr):
        module_name = getattr(module, "__name__", repr(module))
        raise RuntimeError(f"Required Hermes binding API {module_name}.{attr_name} is unavailable")
    return cast(Callable[..., Any], attr)


def _load_launch_owner_secret_scope() -> Callable[[Path | str], Mapping[str, str]]:
    try:
        from tui_gateway.launch_profile_policy import owner_secret_scope
    except ImportError as exc:
        raise RuntimeError(
            "Hermes launch policy (tui_gateway.launch_profile_policy.owner_secret_scope) "
            "is unavailable; refusing to dispatch launch profile unscoped"
        ) from exc
    if not callable(owner_secret_scope):
        raise RuntimeError(
            "Required Hermes launch policy API "
            "tui_gateway.launch_profile_policy.owner_secret_scope is unavailable"
        )
    return cast(Callable[[Path | str], Mapping[str, str]], owner_secret_scope)


def _load_launch_body() -> Callable[[], contextlib.AbstractContextManager[None]]:
    try:
        from tui_gateway.launch_profile_policy import launch_body
    except ImportError as exc:
        raise RuntimeError(
            "Hermes launch policy (tui_gateway.launch_profile_policy.launch_body) "
            "is unavailable; refusing to enter unconflicted launch profile scope"
        ) from exc
    if not callable(launch_body):
        raise RuntimeError(
            "Required Hermes launch policy API "
            "tui_gateway.launch_profile_policy.launch_body is unavailable"
        )
    return cast(Callable[[], contextlib.AbstractContextManager[None]], launch_body)


def _build_validated_scope(
    builder: Callable[..., Any],
    target_home: Path,
    *,
    label: str,
) -> Mapping[str, str]:
    scope = builder(target_home)
    if not isinstance(scope, Mapping):
        raise RuntimeError(
            f"{label} returned {type(scope).__name__} instead of a credential mapping"
        )
    return scope


def resolve_hermes_home(owner_home: Path | str | None = None) -> Path:
    """Resolve the effective Hermes home for an operation.

    Prefers an explicit non-blank *owner_home*, then public
    ``hermes_constants.get_hermes_home()``. Only when ``hermes_constants`` is
    genuinely absent (standalone mode without Hermes) does this fall back to
    ``HERMES_HOME`` and finally ``~/.hermes``. Exceptions raised by an
    installed ``get_hermes_home()`` propagate rather than falling back.
    """
    explicit = _normalize_owner_home(owner_home)
    if explicit is not None:
        return explicit

    hermes_constants = import_hermes_constants()
    if hermes_constants is None:
        raw_env = os.environ.get("HERMES_HOME", "").strip()
        return Path(raw_env) if raw_env else Path.home() / ".hermes"

    get_hermes_home = _require_callable(hermes_constants, "get_hermes_home")
    return Path(get_hermes_home())


def _is_process_home(home: Path) -> bool:
    """Return True when *home* canonically matches the gateway's launch home."""
    hermes_constants = import_hermes_constants()
    if hermes_constants is None:
        raise RuntimeError("hermes_constants is unavailable for process home comparison")
    get_routing_process_hermes_home = _require_callable(
        hermes_constants, "get_routing_process_hermes_home"
    )
    hermes_home_key = _require_callable(hermes_constants, "hermes_home_key")
    return bool(hermes_home_key(Path(home)) == hermes_home_key(get_routing_process_hermes_home()))


@contextlib.contextmanager
def bind_profile_scope(
    owner_home: Path | str | None = None,
    *,
    multiplex: bool = False,
) -> Iterator[None]:
    """Bind context-local Hermes home, multiplex policy, and secret scope.

    Yields ``None`` only after all required bindings succeed and unwinds every
    acquired token in reverse order via ``ExitStack``, even on partial setup
    failure or body exception. Never mutates ``os.environ`` or caller mappings.
    """
    hermes_constants = import_hermes_constants()
    secret_scope = _import_secret_scope()

    if hermes_constants is None and secret_scope is None:
        yield
        return
    if hermes_constants is None or secret_scope is None:
        missing = "hermes_constants" if hermes_constants is None else "agent.secret_scope"
        raise RuntimeError(
            f"Hermes profile scope binding unavailable: {missing} could not be imported"
        )

    get_hermes_home = _require_callable(hermes_constants, "get_hermes_home")
    get_routing_process_hermes_home = _require_callable(
        hermes_constants, "get_routing_process_hermes_home"
    )
    hermes_home_key = _require_callable(hermes_constants, "hermes_home_key")
    set_hermes_home_override = _require_callable(hermes_constants, "set_hermes_home_override")
    reset_hermes_home_override = _require_callable(hermes_constants, "reset_hermes_home_override")

    is_multiplex_active = _require_callable(secret_scope, "is_multiplex_active")
    set_multiplex_context = _require_callable(secret_scope, "set_multiplex_context")
    reset_multiplex_context = _require_callable(secret_scope, "reset_multiplex_context")
    current_secret_scope = _require_callable(secret_scope, "current_secret_scope")
    current_secret_scope_home = _require_callable(secret_scope, "current_secret_scope_home")
    set_secret_scope = _require_callable(secret_scope, "set_secret_scope")
    reset_secret_scope = _require_callable(secret_scope, "reset_secret_scope")
    build_profile_secret_scope = _require_callable(secret_scope, "build_profile_secret_scope")

    explicit_owner = _normalize_owner_home(owner_home)

    # Capture any pre-existing secret scope before modifying the home override so
    # an active Hermes runtime_scope legacy switch cannot mask a foreign-to-launch
    # owner transition before we install the launch policy scope.
    prior_scope = current_secret_scope()
    prior_scope_home = current_secret_scope_home()

    with contextlib.ExitStack() as stack:
        if explicit_owner is not None:
            home_token = set_hermes_home_override(str(explicit_owner))
            stack.callback(reset_hermes_home_override, home_token)
            target_home = explicit_owner
        else:
            target_home = Path(get_hermes_home())

        if multiplex and not is_multiplex_active():
            mux_token = set_multiplex_context(True)
            stack.callback(reset_multiplex_context, mux_token)

        target_is_process_home = _is_process_home(target_home)

        if prior_scope is not None:
            prior_owner = _normalize_owner_home(prior_scope_home) or Path(
                get_routing_process_hermes_home()
            )
            if hermes_home_key(prior_owner) != hermes_home_key(target_home):
                if target_is_process_home:
                    owner_secret_scope = _load_launch_owner_secret_scope()
                    scope = _build_validated_scope(
                        owner_secret_scope,
                        target_home,
                        label="owner_secret_scope",
                    )
                else:
                    scope = _build_validated_scope(
                        build_profile_secret_scope,
                        target_home,
                        label="build_profile_secret_scope",
                    )
                secret_token = set_secret_scope(scope, profile_home=str(target_home))
                stack.callback(reset_secret_scope, secret_token)
        else:
            if not target_is_process_home:
                scope = _build_validated_scope(
                    build_profile_secret_scope,
                    target_home,
                    label="build_profile_secret_scope",
                )
                secret_token = set_secret_scope(scope, profile_home=str(target_home))
                stack.callback(reset_secret_scope, secret_token)
            elif is_multiplex_active():
                owner_secret_scope = _load_launch_owner_secret_scope()
                scope = _build_validated_scope(
                    owner_secret_scope,
                    target_home,
                    label="owner_secret_scope",
                )
                secret_token = set_secret_scope(scope, profile_home=str(target_home))
                stack.callback(reset_secret_scope, secret_token)
            else:
                launch_body = _load_launch_body()
                stack.enter_context(launch_body())

        yield


def _subprocess_env_allowlist() -> tuple[str, ...]:
    if os.name == "nt":
        return _BASE_SUBPROCESS_ENV_ALLOWLIST + _WINDOWS_SUBPROCESS_ENV_ALLOWLIST
    return _BASE_SUBPROCESS_ENV_ALLOWLIST


def _is_blocked_launch_credential_name(name: str) -> bool:
    upper = name.upper()
    return upper in _BLOCKED_LAUNCH_CREDENTIAL_NAMES or upper.startswith(
        _BLOCKED_LAUNCH_CREDENTIAL_PREFIXES
    )


def _is_approved_launch_credential_name(name: str) -> bool:
    return bool(
        _APPROVED_LAUNCH_CREDENTIAL_RE.fullmatch(name)
        and name.endswith(_APPROVED_LAUNCH_CREDENTIAL_SUFFIXES)
    )


def _normalize_launch_credential_names(names: Collection[str]) -> list[str]:
    normalized: list[str] = []
    for raw_name in names:
        name = str(raw_name).strip()
        if not name:
            continue
        if _is_blocked_launch_credential_name(name):
            raise ValueError(
                f"Refusing to forward reserved environment variable {name!r} as a launch credential"
            )
        if not _is_approved_launch_credential_name(name):
            raise ValueError(
                f"Refusing to forward non-credential environment variable {name!r} "
                "as a launch credential"
            )
        normalized.append(name)
    return normalized


def _resolve_canonical(path: Path) -> Path:
    return path.expanduser().resolve(strict=False)


def _is_path_within(candidate: Path, base: Path) -> bool:
    try:
        candidate.relative_to(base)
        return True
    except ValueError:
        return False


def _is_strictly_inside_owner(candidate: Path, owner_resolved: Path) -> bool:
    """Return True when *candidate* resolves strictly inside *owner_resolved*."""
    resolved = _resolve_canonical(candidate)
    if resolved == owner_resolved or not _is_path_within(resolved, owner_resolved):
        return False
    profiles_dir = owner_resolved / "profiles"
    return not (resolved != profiles_dir and _is_path_within(resolved, profiles_dir))


def _is_foreign_profile_home(
    candidate: Path,
    owner_home: Path,
    hermes_constants: Any,
) -> bool:
    """Return True if *candidate* lies inside a Hermes profile home other than *owner_home*."""
    cand_resolved = _resolve_canonical(candidate)
    owner_resolved = _resolve_canonical(owner_home)

    if _is_path_within(cand_resolved, owner_resolved):
        # A named profile under the default root (e.g. ~/.hermes/profiles/work)
        # is a distinct profile from the root itself.
        profiles_dir = owner_resolved / "profiles"
        return cand_resolved != profiles_dir and _is_path_within(cand_resolved, profiles_dir)

    forbidden_roots: list[Path] = []
    get_process_home = getattr(hermes_constants, "get_routing_process_hermes_home", None)
    if callable(get_process_home):
        forbidden_roots.append(_resolve_canonical(Path(get_process_home())))
    get_default_root = getattr(hermes_constants, "get_default_hermes_root", None)
    if callable(get_default_root):
        forbidden_roots.append(_resolve_canonical(Path(get_default_root())))
    profile_layout_root = getattr(hermes_constants, "profile_layout_root", None)
    if callable(profile_layout_root):
        layout_root = _resolve_canonical(Path(profile_layout_root(owner_home)))
        if layout_root != owner_resolved:
            forbidden_roots.append(layout_root)

    for root in forbidden_roots:
        if _is_path_within(cand_resolved, root):
            return True

    profile_name_for_home = getattr(hermes_constants, "profile_name_for_home", None)
    if callable(profile_name_for_home):
        try:
            if profile_name_for_home(cand_resolved) is not None:
                return True
        except Exception:
            pass

    return False


def _resolve_trusted_os_home(owner_home: Path, hermes_constants: Any) -> str:
    """Resolve a trusted OS user home that does not point into another profile's home."""
    candidates: list[str] = []
    if os.name != "nt":
        try:
            import pwd

            pw_dir = pwd.getpwuid(os.getuid()).pw_dir.strip()
            if pw_dir:
                candidates.append(pw_dir)
        except (ImportError, KeyError, OSError, AttributeError):
            pass
    try:
        path_home = str(Path.home()).strip()
        if path_home:
            candidates.append(path_home)
    except (RuntimeError, OSError):
        pass

    owner_resolved = _resolve_canonical(owner_home)
    for candidate in candidates:
        cand_path = Path(candidate)
        if _is_foreign_profile_home(cand_path, owner_home, hermes_constants):
            continue
        if _is_path_within(_resolve_canonical(cand_path), owner_resolved):
            continue
        return candidate

    return str(owner_home)


def _validate_owner_scratch_before_apply(owner_home: Path) -> None:
    """Reject symlinked or escaping scratch paths before Hermes creates/uses them."""
    owner_resolved = _resolve_canonical(owner_home)
    cache_dir = owner_home / "cache"
    scratch_dir = cache_dir / "scratch"
    for candidate in (cache_dir, scratch_dir):
        if candidate.is_symlink():
            raise RuntimeError(
                f"Refusing symlinked scratch path {candidate} for owner home {owner_resolved}"
            )
        if not _is_strictly_inside_owner(candidate, owner_resolved):
            raise RuntimeError(
                f"Candidate scratch path {candidate} resolves outside owner home {owner_resolved}"
            )


def _is_allowed_subprocess_home(
    candidate: Path,
    canonical_owner_home: Path,
    trusted_os_home_resolved: Path,
) -> bool:
    """Return True only when *candidate* resolves to trusted OS home or inside *canonical_owner_home*."""
    resolved = _resolve_canonical(candidate)
    if resolved == trusted_os_home_resolved:
        return True
    if not resolved.is_relative_to(canonical_owner_home):
        return False
    profiles_dir = canonical_owner_home / "profiles"
    return not (resolved != profiles_dir and resolved.is_relative_to(profiles_dir))


def _validate_subprocess_paths_after_apply(
    env: Mapping[str, str],
    canonical_owner_home: Path,
    trusted_os_home_resolved: Path,
    hermes_constants: Any,
) -> None:
    """Verify HOME, HERMES_REAL_HOME, and all set temp/scratch vars stay properly isolated."""
    home_val = env.get("HOME", "").strip()
    if not home_val:
        raise RuntimeError("apply_subprocess_home_env cleared HOME")
    if not _is_allowed_subprocess_home(
        Path(home_val), canonical_owner_home, trusted_os_home_resolved
    ):
        raise RuntimeError(
            f"apply_subprocess_home_env set HOME={home_val!r} outside trusted OS home "
            f"{trusted_os_home_resolved} or owner home {canonical_owner_home}"
        )

    real_home_val = env.get("HERMES_REAL_HOME", "").strip()
    if real_home_val and not _is_allowed_subprocess_home(
        Path(real_home_val), canonical_owner_home, trusted_os_home_resolved
    ):
        raise RuntimeError(
            f"apply_subprocess_home_env set HERMES_REAL_HOME={real_home_val!r} outside "
            f"trusted OS home {trusted_os_home_resolved} or owner home {canonical_owner_home}"
        )

    temp_vars = set(_SUBPROCESS_TEMP_ENV_VARS)
    extra_tmp = getattr(hermes_constants, "SCRATCH_TMP_ENV_VARS", None)
    if isinstance(extra_tmp, (tuple, list, set, frozenset)):
        temp_vars.update(str(v) for v in extra_tmp if isinstance(v, str) and v.strip())
    marker_var = getattr(hermes_constants, "SCRATCH_DIR_MARKER_ENV", None)
    if isinstance(marker_var, str) and marker_var.strip():
        temp_vars.add(marker_var)

    for var_name in sorted(temp_vars):
        if var_name not in env:
            continue
        raw_val = env[var_name].strip()
        if not raw_val:
            raise RuntimeError(
                f"apply_subprocess_home_env set empty temp/scratch variable {var_name!r}"
            )
        candidate = Path(raw_val)
        if candidate.is_symlink() or not _is_strictly_inside_owner(candidate, canonical_owner_home):
            raise RuntimeError(
                f"apply_subprocess_home_env set {var_name}={raw_val!r} outside owner home "
                f"{canonical_owner_home}"
            )


def build_subprocess_env(
    owner_home: Path | str,
    *,
    launch_credential_names: Collection[str] = (),
) -> dict[str, str]:
    """Construct an allowlisted child-process environment for *owner_home*.

    Starts from an empty dictionary (never copying ``os.environ``), populates
    only safe platform/runtime variables plus ``HERMES_HOME``, applies
    ``hermes_constants.apply_subprocess_home_env`` under ``bind_profile_scope``,
    validates that ``HOME``, ``HERMES_REAL_HOME``, and temp/scratch paths stay
    isolated from other profiles, and optionally forwards individually named
    launch credentials strictly for a verified launch/process home.
    """
    normalized_owner = _normalize_owner_home(owner_home)
    if normalized_owner is None:
        raise ValueError("owner_home must be a non-empty path")

    raw_owner = str(normalized_owner)
    if "$" in raw_owner or (os.name == "nt" and "%" in raw_owner):
        raise ValueError(f"owner_home must not contain environment expansion syntax: {raw_owner!r}")

    requested_credentials = _normalize_launch_credential_names(launch_credential_names)
    canonical_owner_home = _resolve_canonical(normalized_owner)

    env: dict[str, str] = {}
    for key in _subprocess_env_allowlist():
        val = os.environ.get(key)
        if val is not None:
            env[key] = val

    expected_home = str(canonical_owner_home)
    env["HERMES_HOME"] = expected_home

    with bind_profile_scope(canonical_owner_home):
        hermes_constants = import_hermes_constants()
        if hermes_constants is None:
            return env
        apply_subprocess_home_env = _require_callable(hermes_constants, "apply_subprocess_home_env")
        _validate_owner_scratch_before_apply(canonical_owner_home)

        # Populate HOME and HERMES_REAL_HOME explicitly from a trusted OS home
        # before calling apply_subprocess_home_env so a parent process whose
        # HOME/HERMES_REAL_HOME points inside another profile cannot leak into
        # this child environment.
        trusted_home = _resolve_trusted_os_home(canonical_owner_home, hermes_constants)
        trusted_home_resolved = _resolve_canonical(Path(trusted_home))
        env["HOME"] = trusted_home
        env["HERMES_REAL_HOME"] = trusted_home

        apply_subprocess_home_env(env)
        if env.get("HERMES_HOME") != expected_home:
            raise RuntimeError(
                f"apply_subprocess_home_env altered HERMES_HOME: expected {expected_home!r}, "
                f"got {env.get('HERMES_HOME')!r}"
            )
        if "HOME" not in env and env.get("HERMES_REAL_HOME"):
            env["HOME"] = env["HERMES_REAL_HOME"]
        _validate_subprocess_paths_after_apply(
            env,
            canonical_owner_home,
            trusted_home_resolved,
            hermes_constants,
        )

        if requested_credentials and _is_process_home(canonical_owner_home):
            secret_scope = _import_secret_scope()
            if secret_scope is None:
                raise RuntimeError(
                    "Hermes secret_scope is unavailable while forwarding launch credentials"
                )
            current_secret_scope = _require_callable(secret_scope, "current_secret_scope")
            current_secret_scope_home = _require_callable(secret_scope, "current_secret_scope_home")
            get_routing_process_hermes_home = _require_callable(
                hermes_constants, "get_routing_process_hermes_home"
            )
            hermes_home_key = _require_callable(hermes_constants, "hermes_home_key")

            active_scope = current_secret_scope()
            if active_scope is not None:
                active_owner = _normalize_owner_home(current_secret_scope_home()) or Path(
                    get_routing_process_hermes_home()
                )
                if hermes_home_key(active_owner) != hermes_home_key(canonical_owner_home):
                    raise RuntimeError(
                        "Active secret scope home does not match requested launch owner home"
                    )
                verified_scope: Mapping[str, str] = active_scope
            else:
                owner_secret_scope = _load_launch_owner_secret_scope()
                verified_scope = _build_validated_scope(
                    owner_secret_scope,
                    canonical_owner_home,
                    label="owner_secret_scope",
                )

            for cred_name in requested_credentials:
                cred_value = verified_scope.get(cred_name)
                if isinstance(cred_value, str) and cred_value:
                    env[cred_name] = cred_value

    return env


def resolve_cli_profile_args(owner_home: Path | str) -> list[str]:
    """Return explicit ``['-p', name]`` flags preventing sticky ``active_profile`` hijacking.

    In standalone mode (``hermes_constants`` genuinely absent), returns ``[]``.
    When ``hermes_constants`` is installed, fails closed if required profile
    resolution APIs are missing and passes ``['-p', 'default']`` for custom
    root homes where bare ``HERMES_HOME`` would otherwise be overridden by a
    sticky ``active_profile`` file.
    """
    normalized_owner = _normalize_owner_home(owner_home)
    if normalized_owner is None:
        raise ValueError("owner_home must be a non-empty path")

    hermes_constants = import_hermes_constants()
    if hermes_constants is None:
        return []

    profile_name_for_home = _require_callable(hermes_constants, "profile_name_for_home")
    profile_name = profile_name_for_home(normalized_owner)
    if profile_name is not None:
        cleaned = str(profile_name).strip()
        if cleaned:
            return ["-p", cleaned]

    # When profile_name_for_home returns None, Hermes CLI's _apply_profile_override()
    # trusts bare HERMES_HOME only when profile_layout_root(owner_home) != owner_home.
    # For a custom root (where layout_root == owner_home), a sticky active_profile file
    # would hijack bare HERMES_HOME unless ['-p', 'default'] is passed explicitly.
    profile_layout_root = _require_callable(hermes_constants, "profile_layout_root")
    layout_root = Path(profile_layout_root(normalized_owner))
    if layout_root == normalized_owner:
        return ["-p", "default"]
    return []


__all__ = [
    "bind_profile_scope",
    "build_subprocess_env",
    "import_hermes_constants",
    "is_module_missing",
    "resolve_cli_profile_args",
    "resolve_hermes_home",
]
