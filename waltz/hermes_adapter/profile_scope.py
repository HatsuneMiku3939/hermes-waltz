"""Owner-scoped Hermes home, secret-scope, and subprocess environment contracts.

This module isolates Hermes multi-profile context binding inside
``waltz/hermes_adapter/`` while keeping all Hermes imports lazy so standalone
callers without Hermes installed can still import Waltz.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Collection, Iterator, Mapping
from pathlib import Path
from typing import Any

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

_BLOCKED_LAUNCH_CREDENTIAL_NAMES: frozenset[str] = frozenset(
    {
        "HERMES_HOME",
        "HERMES_PROFILE",
        "HERMES_REAL_HOME",
        "HERMES_SCRATCH_DIR",
        "HOME",
        "TMPDIR",
        "TMP",
        "TEMP",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PATH",
    }
)


def _normalize_owner_home(owner_home: Path | str | None) -> Path | None:
    if owner_home is None:
        return None
    raw = str(owner_home).strip()
    if not raw:
        return None
    return owner_home if isinstance(owner_home, Path) else Path(raw)


def _is_module_missing(exc: ImportError, expected_module: str) -> bool:
    """Return True only when *exc* indicates *expected_module* itself is absent."""
    if isinstance(exc, ModuleNotFoundError):
        root = expected_module.split(".", 1)[0]
        return exc.name in (None, expected_module, root)
    return True


def _import_hermes_constants() -> Any | None:
    try:
        import hermes_constants
    except ImportError as exc:
        if _is_module_missing(exc, "hermes_constants"):
            return None
        raise
    return hermes_constants


def _import_secret_scope() -> Any | None:
    try:
        import agent.secret_scope as secret_scope
    except ImportError as exc:
        if _is_module_missing(exc, "agent.secret_scope"):
            return None
        raise
    return secret_scope


def _require_callable(module: Any, attr_name: str) -> Callable[..., Any]:
    attr = getattr(module, attr_name, None)
    if not callable(attr):
        module_name = getattr(module, "__name__", repr(module))
        raise RuntimeError(f"Required Hermes binding API {module_name}.{attr_name} is unavailable")
    return attr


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
    return owner_secret_scope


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
    return launch_body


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

    hermes_constants = _import_hermes_constants()
    if hermes_constants is None:
        raw_env = os.environ.get("HERMES_HOME", "").strip()
        return Path(raw_env) if raw_env else Path.home() / ".hermes"

    get_hermes_home = _require_callable(hermes_constants, "get_hermes_home")
    return Path(get_hermes_home())


def _is_process_home(home: Path) -> bool:
    """Return True when *home* canonically matches the gateway's launch home."""
    hermes_constants = _import_hermes_constants()
    if hermes_constants is None:
        raise RuntimeError("hermes_constants is unavailable for process home comparison")
    get_routing_process_hermes_home = _require_callable(
        hermes_constants, "get_routing_process_hermes_home"
    )
    hermes_home_key = _require_callable(hermes_constants, "hermes_home_key")
    return hermes_home_key(Path(home)) == hermes_home_key(get_routing_process_hermes_home())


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
    hermes_constants = _import_hermes_constants()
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


def _normalize_launch_credential_names(names: Collection[str]) -> list[str]:
    normalized: list[str] = []
    for raw_name in names:
        name = str(raw_name).strip()
        if not name:
            continue
        if name.upper() in _BLOCKED_LAUNCH_CREDENTIAL_NAMES:
            raise ValueError(
                f"Refusing to forward reserved environment variable {name!r} as a launch credential"
            )
        normalized.append(name)
    return normalized


def build_subprocess_env(
    owner_home: Path | str,
    *,
    launch_credential_names: Collection[str] = (),
) -> dict[str, str]:
    """Construct an allowlisted child-process environment for *owner_home*.

    Starts from an empty dictionary (never copying ``os.environ``), populates
    only safe platform/runtime variables plus ``HERMES_HOME``, applies
    ``hermes_constants.apply_subprocess_home_env`` under ``bind_profile_scope``,
    and optionally forwards individually named launch credentials strictly for a
    verified launch/process home.
    """
    normalized_owner = _normalize_owner_home(owner_home)
    if normalized_owner is None:
        raise ValueError("owner_home must be a non-empty path")

    requested_credentials = _normalize_launch_credential_names(launch_credential_names)

    env: dict[str, str] = {}
    for key in _subprocess_env_allowlist():
        val = os.environ.get(key)
        if val is not None:
            env[key] = val

    expected_home = str(normalized_owner)
    env["HERMES_HOME"] = expected_home

    with bind_profile_scope(normalized_owner):
        hermes_constants = _import_hermes_constants()
        if hermes_constants is None:
            return env
        apply_subprocess_home_env = _require_callable(hermes_constants, "apply_subprocess_home_env")
        apply_subprocess_home_env(env)
        if env.get("HERMES_HOME") != expected_home:
            raise RuntimeError(
                f"apply_subprocess_home_env altered HERMES_HOME: expected {expected_home!r}, "
                f"got {env.get('HERMES_HOME')!r}"
            )
        if "HOME" not in env and env.get("HERMES_REAL_HOME"):
            env["HOME"] = env["HERMES_REAL_HOME"]

        if requested_credentials and _is_process_home(normalized_owner):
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
                if hermes_home_key(active_owner) != hermes_home_key(normalized_owner):
                    raise RuntimeError(
                        "Active secret scope home does not match requested launch owner home"
                    )
                verified_scope: Mapping[str, str] = active_scope
            else:
                owner_secret_scope = _load_launch_owner_secret_scope()
                verified_scope = _build_validated_scope(
                    owner_secret_scope,
                    normalized_owner,
                    label="owner_secret_scope",
                )

            for cred_name in requested_credentials:
                cred_value = verified_scope.get(cred_name)
                if isinstance(cred_value, str) and cred_value:
                    env[cred_name] = cred_value

    return env


def resolve_cli_profile_args(owner_home: Path | str) -> list[str]:
    """Return ``['-p', name]`` when *owner_home* maps to a Hermes profile, else ``[]``."""
    normalized_owner = _normalize_owner_home(owner_home)
    if normalized_owner is None:
        raise ValueError("owner_home must be a non-empty path")

    hermes_constants = _import_hermes_constants()
    if hermes_constants is None:
        return []

    profile_name_for_home = getattr(hermes_constants, "profile_name_for_home", None)
    if not callable(profile_name_for_home):
        return []

    profile_name = profile_name_for_home(normalized_owner)
    if profile_name is None:
        return []
    cleaned = str(profile_name).strip()
    return ["-p", cleaned] if cleaned else []


__all__ = [
    "bind_profile_scope",
    "build_subprocess_env",
    "resolve_cli_profile_args",
    "resolve_hermes_home",
]
