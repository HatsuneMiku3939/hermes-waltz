"""Helpers for recording and locating the active Waltz SQLite database path."""

from __future__ import annotations

import logging
import os
import tempfile
from contextlib import suppress
from pathlib import Path

from waltz.hermes_adapter.profile_scope import resolve_hermes_home

logger = logging.getLogger(__name__)


def _resolve_hermes_home(hermes_home: Path | str | None = None) -> Path:
    return resolve_hermes_home(hermes_home)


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


def pointer_file_path(hermes_home: Path | str | None = None) -> Path:
    """Return the pointer file path storing the active waltz.db location."""
    return plugin_data_dir(hermes_home) / "hermes-waltz-db-path.txt"


def record_active_db_path(db_path: Path, hermes_home: Path | str | None = None) -> None:
    """Atomically record the resolved active waltz.db path in the pointer file."""
    pointer = pointer_file_path(hermes_home)
    tmp_path: Path | None = None
    try:
        pointer.parent.mkdir(parents=True, exist_ok=True)
        resolved = str(Path(db_path).resolve())
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=pointer.parent,
            prefix=f".{pointer.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(resolved + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, pointer)
        tmp_path = None
    except OSError as exc:
        logger.warning("Failed to record active Waltz DB path at %s: %s", pointer, exc)
    finally:
        if tmp_path is not None:
            with suppress(OSError):
                tmp_path.unlink(missing_ok=True)


def resolve_active_db_path(
    hermes_home: Path | str | None = None,
    *,
    allow_custom_pointer: bool = False,
) -> Path | None:
    """Resolve the active waltz.db path from the pointer file or plugin-data scan.

    When *allow_custom_pointer* is ``False`` (the default used by automatic
    dashboard discovery), both the pointer file/target and every scanned
    candidate must canonically reside inside the selected profile's
    ``<owner_home>/plugin-data`` root. Relative pointer targets and symlink
    escapes are always rejected. Set *allow_custom_pointer=True* only for
    explicitly trusted standalone custom database resolution outside
    ``plugin-data``.
    """
    base_home = _resolve_hermes_home(hermes_home)
    canonical_root = canonical_plugin_data_dir(base_home)
    pointer = pointer_file_path(base_home)

    pointer_allowed = True
    try:
        if pointer.exists() or pointer.is_symlink():
            resolved_pointer = pointer.resolve()
            if not allow_custom_pointer and not resolved_pointer.is_relative_to(canonical_root):
                logger.warning(
                    "Ignoring Waltz DB pointer outside profile plugin-data root: %s",
                    pointer,
                )
                pointer_allowed = False
    except (OSError, RuntimeError, ValueError) as exc:
        logger.warning("Failed to inspect Waltz DB pointer file %s: %s", pointer, exc)
        pointer_allowed = False

    if pointer_allowed and pointer.is_file():
        try:
            text = pointer.read_text(encoding="utf-8").strip()
            if text:
                candidate = Path(text)
                if not candidate.is_absolute():
                    logger.warning(
                        "Ignoring relative Waltz DB pointer target in %s: %r",
                        pointer,
                        text,
                    )
                else:
                    resolved_candidate = candidate.resolve()
                    if allow_custom_pointer or (
                        resolved_candidate.is_relative_to(canonical_root)
                        and resolved_candidate != canonical_root
                    ):
                        if resolved_candidate.is_file():
                            return resolved_candidate
                    else:
                        logger.warning(
                            "Ignoring Waltz DB pointer target outside profile plugin-data root %s: %s",
                            canonical_root,
                            candidate,
                        )
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning("Failed to read Waltz DB pointer file %s: %s", pointer, exc)

    plugin_data = base_home / "plugin-data"
    try:
        if not plugin_data.is_dir():
            return None
        if plugin_data.resolve() != canonical_root:
            logger.warning(
                "Ignoring symlinked plugin-data directory outside profile root: %s",
                plugin_data,
            )
            return None
    except (OSError, RuntimeError):
        return None

    hashed_candidates: list[tuple[float, Path]] = []
    for candidate in plugin_data.glob("agent-plugin-hermes-waltz-*/waltz.db"):
        try:
            resolved_candidate = candidate.resolve()
            if (
                not resolved_candidate.is_relative_to(canonical_root)
                or resolved_candidate == canonical_root
            ):
                logger.warning(
                    "Ignoring Waltz DB scan candidate escaping profile plugin-data root: %s",
                    candidate,
                )
                continue
            if resolved_candidate.is_file():
                hashed_candidates.append((resolved_candidate.stat().st_mtime, resolved_candidate))
        except (OSError, RuntimeError, ValueError):
            continue

    if hashed_candidates:
        hashed_candidates.sort(key=lambda entry: entry[0], reverse=True)
        return hashed_candidates[0][1]

    direct_candidate = plugin_data / "hermes-waltz" / "waltz.db"
    try:
        resolved_direct = direct_candidate.resolve()
        if (
            resolved_direct.is_relative_to(canonical_root)
            and resolved_direct != canonical_root
            and resolved_direct.is_file()
        ):
            return resolved_direct
    except (OSError, RuntimeError, ValueError):
        return None

    return None
