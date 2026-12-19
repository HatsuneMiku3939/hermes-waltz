"""Hermes session context lookup and profile/storage ownership isolation guards."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from waltz.hermes_adapter.db_path import (
    canonical_plugin_data_dir,
    infer_plugin_data_owner_home,
    is_within_plugin_data,
    pointer_file_path,
    record_active_db_path,
)

logger = logging.getLogger("waltz.hermes_adapter.plugin")


def _resolve_bound_session_key() -> str | None:
    try:
        from gateway.session_context import get_session_env
    except Exception:
        return None
    try:
        key = get_session_env("HERMES_SESSION_KEY", "")
    except Exception:
        return None
    if isinstance(key, str) and key.strip():
        return key.strip()
    return None


def _normalize_explicit_owner_home(raw: Any) -> Path | None:
    if raw is None:
        return None
    if isinstance(raw, Path):
        cleaned = str(raw).strip()
        return raw if cleaned else None
    cleaned = str(raw).strip()
    return Path(cleaned) if cleaned else None


def _is_hermes_multiplex_active() -> bool:
    try:
        import agent.secret_scope as secret_scope
    except ImportError as exc:
        if isinstance(exc, ModuleNotFoundError) and exc.name in (
            None,
            "agent",
            "agent.secret_scope",
        ):
            return False
        raise
    is_active = getattr(secret_scope, "is_multiplex_active", None)
    return bool(is_active()) if callable(is_active) else False


def _active_hermes_context_state() -> tuple[bool, Path | None]:
    """Return ``(is_strict_profile_context, active_home)`` when Hermes is present.

    Returns ``(True, active_home)`` when multiplexing is active, when the active
    home differs from the launch/routing process home, or when ``hermes_constants``
    is installed without ``get_routing_process_hermes_home`` (failing closed
    because routing identity cannot be confirmed). Returns ``(False, None)`` only
    in standalone mode when ``hermes_constants`` is genuinely absent and
    multiplexing is inactive.
    """
    multiplex_active = _is_hermes_multiplex_active()
    try:
        import hermes_constants
    except ImportError as exc:
        if isinstance(exc, ModuleNotFoundError) and exc.name in (None, "hermes_constants"):
            return multiplex_active, None
        raise

    get_hermes_home = getattr(hermes_constants, "get_hermes_home", None)
    if not callable(get_hermes_home):
        return multiplex_active, None

    active_home = _normalize_explicit_owner_home(get_hermes_home())
    if active_home is None:
        return multiplex_active, None
    if multiplex_active:
        return True, active_home

    get_process_home = getattr(hermes_constants, "get_routing_process_hermes_home", None)
    home_key = getattr(hermes_constants, "hermes_home_key", None)
    if callable(get_process_home):
        process_home = _normalize_explicit_owner_home(get_process_home())
        if process_home is None:
            return True, active_home
        if callable(home_key):
            override_active = home_key(active_home) != home_key(process_home)
        else:
            override_active = active_home.resolve() != process_home.resolve()
        return override_active, active_home
    return True, active_home


def _owner_is_foreign_home(owner_home: Path) -> bool:
    """Return True when Hermes is installed and *owner_home* is not the process home."""
    try:
        import hermes_constants
    except ImportError as exc:
        if isinstance(exc, ModuleNotFoundError) and exc.name in (None, "hermes_constants"):
            return False
        raise

    get_process_home = getattr(hermes_constants, "get_routing_process_hermes_home", None)
    if not callable(get_process_home):
        return False
    process_home = _normalize_explicit_owner_home(get_process_home())
    if process_home is None:
        return False
    home_key = getattr(hermes_constants, "hermes_home_key", None)
    if callable(home_key):
        return bool(home_key(owner_home) != home_key(process_home))
    return owner_home.resolve() != process_home.resolve()


def _requires_task_multiplex(owner_home: Path) -> bool:
    """Return True when background ticks for *owner_home* require task-local multiplexing."""
    return _is_hermes_multiplex_active() or _owner_is_foreign_home(owner_home)


class _ContextGuardMixin:
    db_path: Path
    _owner_home: Path

    @staticmethod
    def _validate_storage_ownership(
        *,
        data_dir: Path,
        db_path: Path,
        owner_home: Path,
        explicit_owner_home: Path | None,
    ) -> None:
        """Validate owner/context/storage agreement before creating or opening storage."""
        multiplex_or_override, active_hermes_home = _active_hermes_context_state()
        if multiplex_or_override and active_hermes_home is None:
            raise ValueError(
                "Multiplexed Hermes context is active, but hermes_constants.get_hermes_home() "
                "is unavailable to confirm the active profile owner"
            )
        canonical_owner = owner_home.resolve()
        canonical_plugin_data = canonical_plugin_data_dir(owner_home)
        canonical_data_dir = data_dir.resolve()
        canonical_db_path = db_path.resolve()

        if (
            multiplex_or_override
            and explicit_owner_home is not None
            and active_hermes_home is not None
            and explicit_owner_home.resolve() != active_hermes_home.resolve()
        ):
            raise ValueError(
                f"Configured owner_home ({explicit_owner_home}) conflicts with active "
                f"Hermes profile home ({active_hermes_home})"
            )

        data_in_owner_plugin_data = canonical_data_dir.is_relative_to(canonical_plugin_data)
        db_in_owner_plugin_data = (
            canonical_db_path.is_relative_to(canonical_plugin_data)
            and canonical_db_path != canonical_plugin_data
        )

        if multiplex_or_override and not (data_in_owner_plugin_data and db_in_owner_plugin_data):
            raise ValueError(
                f"Plugin data_dir ({data_dir}) does not canonically reside under "
                f"owner plugin-data root ({canonical_plugin_data}) during multiplexed execution"
            )

        nested_profiles_root = canonical_owner / "profiles"
        if canonical_data_dir.is_relative_to(
            nested_profiles_root
        ) or canonical_db_path.is_relative_to(nested_profiles_root):
            raise ValueError(
                f"Plugin storage ({data_dir}) resides inside a nested profile directory "
                f"under {canonical_owner} rather than {canonical_plugin_data}"
            )

        lexical_data_owner = infer_plugin_data_owner_home(data_dir, follow_symlinks=False)
        if lexical_data_owner is not None:
            if not (data_in_owner_plugin_data and db_in_owner_plugin_data):
                raise ValueError(
                    f"Plugin data_dir ({data_dir}) resolves outside owner plugin-data root "
                    f"({canonical_plugin_data})"
                )
            if lexical_data_owner.resolve() != canonical_owner:
                raise ValueError(
                    f"Plugin data_dir ({data_dir}) belongs to Hermes home "
                    f"({lexical_data_owner}), which conflicts with owner_home ({owner_home})"
                )

        for label, target in (("data_dir", canonical_data_dir), ("db_path", canonical_db_path)):
            resolved_owner = infer_plugin_data_owner_home(target, follow_symlinks=True)
            if resolved_owner is not None and resolved_owner != canonical_owner:
                raise ValueError(
                    f"Resolved {label} ({target}) belongs to Hermes home ({resolved_owner}), "
                    f"which conflicts with owner_home ({owner_home})"
                )

    def _maybe_record_active_db_path(
        self,
        *,
        data_dir: Path,
        owner_home: Path,
    ) -> None:
        pointer = pointer_file_path(owner_home)
        if (
            is_within_plugin_data(data_dir, owner_home)
            and is_within_plugin_data(self.db_path, owner_home)
            and is_within_plugin_data(pointer, owner_home)
        ):
            record_active_db_path(self.db_path, hermes_home=owner_home)
