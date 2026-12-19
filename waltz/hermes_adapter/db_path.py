"""Helpers for locating and migrating the active Waltz SQLite database path."""

from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any

from waltz.hermes_adapter.profile_scope import resolve_hermes_home

logger = logging.getLogger(__name__)

PLUGIN_STORAGE_NAME = "hermes-waltz"
DB_FILENAME = "waltz.db"


def _resolve_hermes_home(hermes_home: Path | str | None = None) -> Path:
    return resolve_hermes_home(hermes_home)


def _is_module_missing(exc: ImportError, expected_module: str) -> bool:
    """Return True only when *exc* indicates *expected_module* itself is absent."""
    if not isinstance(exc, ModuleNotFoundError) or not exc.name:
        return False
    parts = expected_module.split(".")
    valid_names = {".".join(parts[:idx]) for idx in range(1, len(parts) + 1)}
    return exc.name in valid_names


def _import_hermes_plugin_storage() -> Any | None:
    try:
        import plugins.plugin_storage as plugin_storage
    except ImportError as exc:
        if _is_module_missing(exc, "plugins.plugin_storage"):
            return None
        raise
    return plugin_storage


def _import_hermes_constants() -> Any | None:
    try:
        import hermes_constants
    except ImportError as exc:
        if _is_module_missing(exc, "hermes_constants"):
            return None
        raise
    return hermes_constants


def plugin_data_dir(hermes_home: Path | str | None = None) -> Path:
    """Return the ``<owner_home>/plugin-data`` directory path for *hermes_home*."""
    return _resolve_hermes_home(hermes_home) / "plugin-data"


def canonical_plugin_data_dir(hermes_home: Path | str | None = None) -> Path:
    """Return the canonical ``<owner_home>/plugin-data`` root.

    Resolves *owner_home* rather than dereferencing a symlinked ``plugin-data``
    directory itself so symlinked ``plugin-data`` redirects are detected as
    escapes.
    """
    return _resolve_hermes_home(hermes_home).resolve() / "plugin-data"


def is_within_plugin_data(
    path: Path | str,
    hermes_home: Path | str | None = None,
) -> bool:
    """Return True when *path* canonically resides inside ``<owner_home>/plugin-data``."""
    try:
        canonical_root = canonical_plugin_data_dir(hermes_home)
        canonical_target = Path(path).resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    return canonical_target.is_relative_to(canonical_root)


def infer_plugin_data_owner_home(
    path: Path | str,
    *,
    follow_symlinks: bool = False,
) -> Path | None:
    """Return the profile home owning a ``<home>/plugin-data/...`` path, or ``None``.

    When *follow_symlinks* is ``False``, lexical normalization via
    ``os.path.abspath`` is used so symlinked ``plugin-data`` layouts still
    report their claimed profile home before dereferencing.
    """
    target = Path(path).resolve() if follow_symlinks else Path(os.path.abspath(path))
    for candidate in (target, *target.parents):
        if candidate.name == "plugin-data" and candidate.parent != candidate:
            return candidate.parent
    return None


def _call_hermes_plugin_data_dir(
    plugin_storage: Any,
    base_home: Path,
    *,
    explicit_home: bool,
) -> Path | None:
    """Invoke ``plugins.plugin_storage.plugin_data_dir`` for *base_home*."""
    fn = getattr(plugin_storage, "plugin_data_dir", None)
    if not callable(fn):
        raise RuntimeError(
            "Required Hermes storage API plugins.plugin_storage.plugin_data_dir is unavailable"
        )

    if not explicit_home:
        try:
            return Path(fn(PLUGIN_STORAGE_NAME))
        except FileNotFoundError:
            return None

    try:
        active_home = _resolve_hermes_home(None).resolve()
        if base_home.resolve() == active_home:
            try:
                return Path(fn(PLUGIN_STORAGE_NAME))
            except FileNotFoundError:
                return None
    except (OSError, RuntimeError, ValueError):
        pass

    hermes_constants = _import_hermes_constants()
    if hermes_constants is not None:
        set_override = getattr(hermes_constants, "set_hermes_home_override", None)
        reset_override = getattr(hermes_constants, "reset_hermes_home_override", None)
        if callable(set_override) and callable(reset_override):
            token = set_override(str(base_home))
            try:
                return Path(fn(PLUGIN_STORAGE_NAME))
            except FileNotFoundError:
                return None
            finally:
                reset_override(token)

    return base_home / "plugin-data" / PLUGIN_STORAGE_NAME


def resolve_plugin_storage_dir(hermes_home: Path | str | None = None) -> Path | None:
    """Resolve the canonical ``<owner_home>/plugin-data/hermes-waltz`` directory.

    Delegates to Hermes's public ``plugins.plugin_storage.plugin_data_dir`` when
    installed, falling back to ``<owner_home>/plugin-data/hermes-waltz`` in
    standalone environments. Rejects symlinked ``plugin-data`` roots and paths
    escaping the selected profile's canonical ``plugin-data`` root.
    """
    base_home = _resolve_hermes_home(hermes_home)
    canonical_root = canonical_plugin_data_dir(base_home)
    plugin_data = base_home / "plugin-data"

    try:
        if (plugin_data.exists() or plugin_data.is_symlink()) and plugin_data.resolve(
            strict=True
        ) != canonical_root:
            logger.warning(
                "Ignoring symlinked plugin-data directory outside profile root: %s",
                plugin_data,
            )
            return None
        candidate_dir = plugin_data / PLUGIN_STORAGE_NAME
        if candidate_dir.exists() or candidate_dir.is_symlink():
            resolved_candidate_dir = candidate_dir.resolve(strict=True)
            if (
                not resolved_candidate_dir.is_relative_to(canonical_root)
                or resolved_candidate_dir == canonical_root
            ):
                logger.warning(
                    "Ignoring symlinked plugin storage directory outside profile root %s: %s",
                    canonical_root,
                    candidate_dir,
                )
                return None
    except (OSError, RuntimeError, ValueError):
        return None

    plugin_storage = _import_hermes_plugin_storage()
    if plugin_storage is not None:
        storage_dir = _call_hermes_plugin_data_dir(
            plugin_storage,
            base_home,
            explicit_home=hermes_home is not None,
        )
        if storage_dir is None:
            return None
    else:
        storage_dir = plugin_data / PLUGIN_STORAGE_NAME

    try:
        resolved_dir = storage_dir.resolve()
        if not resolved_dir.is_relative_to(canonical_root) or resolved_dir == canonical_root:
            logger.warning(
                "Ignoring plugin storage directory outside profile plugin-data root %s: %s",
                canonical_root,
                storage_dir,
            )
            return None
    except (OSError, RuntimeError, ValueError):
        return None

    return resolved_dir


def resolve_active_db_path(hermes_home: Path | str | None = None) -> Path | None:
    """Resolve the active ``waltz.db`` path via Hermes's public plugin storage layout.

    Returns the canonical ``waltz.db`` path if it exists as a regular file inside
    the selected profile's ``<owner_home>/plugin-data`` root, or ``None`` otherwise.
    """
    storage_dir = resolve_plugin_storage_dir(hermes_home=hermes_home)
    if storage_dir is None:
        return None

    canonical_root = canonical_plugin_data_dir(hermes_home)
    candidate = storage_dir / DB_FILENAME
    try:
        if not (candidate.exists() or candidate.is_symlink()):
            return None
        resolved_candidate = candidate.resolve(strict=True)
        if (
            not resolved_candidate.is_relative_to(canonical_root)
            or resolved_candidate == canonical_root
        ):
            logger.warning(
                "Ignoring Waltz DB escaping profile plugin-data root %s: %s",
                canonical_root,
                candidate,
            )
            return None
        if resolved_candidate.is_file():
            return resolved_candidate
    except (OSError, RuntimeError, ValueError):
        return None

    return None


def migrate_legacy_db_if_needed(legacy_db_path: Path, target_db_path: Path) -> bool:
    """Safely migrate a legacy SQLite DB (including WAL state) to *target_db_path*.

    Performs a one-time SQLite online backup into a sibling temp file and
    atomically replaces *target_db_path* only when *target_db_path* does not
    already exist and *legacy_db_path* is a distinct existing file. The legacy
    database file is preserved on disk.
    """
    if target_db_path.exists() or target_db_path.is_symlink() or not legacy_db_path.is_file():
        return False

    try:
        if legacy_db_path.resolve() == target_db_path.resolve():
            return False
    except (OSError, RuntimeError):
        return False

    target_db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=target_db_path.parent,
            prefix=f".{target_db_path.name}.",
            suffix=".migrate.tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)

        src_conn = sqlite3.connect(str(legacy_db_path), timeout=30.0)
        dst_conn = sqlite3.connect(str(tmp_path))
        src_conn.backup(dst_conn)
        dst_conn.commit()
        dst_conn.close()
        dst_conn = None
        src_conn.close()
        src_conn = None

        with open(tmp_path, "rb") as synced:
            os.fsync(synced.fileno())

        try:
            os.link(tmp_path, target_db_path)
        except FileExistsError:
            return False
        logger.info("Migrated legacy Waltz DB from %s to %s", legacy_db_path, target_db_path)
        return True
    finally:
        if dst_conn is not None:
            with suppress(Exception):
                dst_conn.close()
        if src_conn is not None:
            with suppress(Exception):
                src_conn.close()
        if tmp_path is not None:
            with suppress(OSError):
                tmp_path.unlink(missing_ok=True)
