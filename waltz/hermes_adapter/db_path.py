"""Helpers for recording and locating the active Waltz SQLite database path."""

from __future__ import annotations

import logging
import os
import tempfile
from contextlib import suppress
from pathlib import Path

logger = logging.getLogger(__name__)


def _resolve_hermes_home(hermes_home: Path | None = None) -> Path:
    if hermes_home is not None:
        return Path(hermes_home)
    env_home = os.environ.get("HERMES_HOME")
    if env_home:
        return Path(env_home)
    return Path.home() / ".hermes"


def pointer_file_path(hermes_home: Path | None = None) -> Path:
    """Return the pointer file path storing the active waltz.db location."""
    return _resolve_hermes_home(hermes_home) / "plugin-data" / "hermes-waltz-db-path.txt"


def record_active_db_path(db_path: Path, hermes_home: Path | None = None) -> None:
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


def resolve_active_db_path(hermes_home: Path | None = None) -> Path | None:
    """Resolve the active waltz.db path from the pointer file or plugin-data scan."""
    base_home = _resolve_hermes_home(hermes_home)
    pointer = pointer_file_path(base_home)

    if pointer.is_file():
        try:
            text = pointer.read_text(encoding="utf-8").strip()
            if text:
                candidate = Path(text)
                if candidate.is_file():
                    return candidate
        except OSError as exc:
            logger.warning("Failed to read Waltz DB pointer file %s: %s", pointer, exc)

    plugin_data_dir = base_home / "plugin-data"
    if not plugin_data_dir.is_dir():
        return None

    hashed_candidates: list[tuple[float, Path]] = []
    for candidate in plugin_data_dir.glob("agent-plugin-hermes-waltz-*/waltz.db"):
        try:
            if candidate.is_file():
                hashed_candidates.append((candidate.stat().st_mtime, candidate))
        except OSError:
            continue

    if hashed_candidates:
        hashed_candidates.sort(key=lambda entry: entry[0], reverse=True)
        return hashed_candidates[0][1]

    direct_candidate = plugin_data_dir / "hermes-waltz" / "waltz.db"
    if direct_candidate.is_file():
        return direct_candidate

    return None
