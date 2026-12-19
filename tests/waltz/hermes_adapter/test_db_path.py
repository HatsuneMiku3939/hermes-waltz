"""Offline unit tests for waltz.hermes_adapter.db_path."""

from __future__ import annotations

import contextvars
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from waltz.hermes_adapter import (
    migrate_legacy_db_if_needed,
    resolve_active_db_path,
    resolve_plugin_storage_dir,
)


class TestDbPathHelper(unittest.TestCase):
    def test_resolve_active_db_path_uses_public_storage_layout_and_ignores_legacy(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            hermes_home = Path(tmpdir) / "hermes-home"
            self.assertIsNone(resolve_active_db_path(hermes_home=hermes_home))

            # Legacy hashed directory and pointer file are ignored.
            legacy_db = hermes_home / "plugin-data" / "agent-plugin-hermes-waltz-aaaa" / "waltz.db"
            legacy_db.parent.mkdir(parents=True, exist_ok=True)
            legacy_db.write_bytes(b"")
            pointer = hermes_home / "plugin-data" / "hermes-waltz-db-path.txt"
            pointer.write_text(str(legacy_db.resolve()) + "\n", encoding="utf-8")
            self.assertIsNone(resolve_active_db_path(hermes_home=hermes_home))

            # Public storage location: plugin-data/hermes-waltz/waltz.db.
            direct_db = hermes_home / "plugin-data" / "hermes-waltz" / "waltz.db"
            direct_db.parent.mkdir(parents=True, exist_ok=True)
            direct_db.write_bytes(b"")
            self.assertEqual(
                resolve_active_db_path(hermes_home=hermes_home),
                direct_db.resolve(),
            )

    def test_resolve_uses_hermes_plugin_storage_api_and_handles_missing_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            profile_a = root / "profile-a"
            profile_b = profile_a / "profiles" / "work"

            a_db = profile_a / "plugin-data" / "hermes-waltz" / "waltz.db"
            a_db.parent.mkdir(parents=True, exist_ok=True)
            a_db.write_bytes(b"")

            home_var: contextvars.ContextVar[str] = contextvars.ContextVar(
                "test_plugin_storage_home", default=str(profile_a)
            )
            hermes_constants = types.ModuleType("hermes_constants")
            hermes_constants.get_hermes_home = lambda: home_var.get()
            hermes_constants.set_hermes_home_override = lambda val: home_var.set(str(val))
            hermes_constants.reset_hermes_home_override = lambda tok: home_var.reset(tok)

            plugins_pkg = types.ModuleType("plugins")
            plugin_storage = types.ModuleType("plugins.plugin_storage")
            calls: list[tuple[str, str]] = []

            def fake_plugin_data_dir(name: str) -> Path:
                active = Path(home_var.get())
                calls.append((name, str(active)))
                if active.name == "deleted":
                    raise FileNotFoundError(f"profile deleted: {active}")
                target = active / "plugin-data" / name
                target.mkdir(parents=True, exist_ok=True)
                return target

            plugin_storage.plugin_data_dir = fake_plugin_data_dir
            plugins_pkg.plugin_storage = plugin_storage

            modules = {
                "hermes_constants": hermes_constants,
                "plugins": plugins_pkg,
                "plugins.plugin_storage": plugin_storage,
            }
            with (
                mock.patch.dict(sys.modules, modules),
                mock.patch.dict(os.environ, {"HERMES_HOME": str(profile_a)}, clear=False),
            ):
                self.assertEqual(resolve_active_db_path(), a_db.resolve())
                self.assertEqual(calls[-1], ("hermes-waltz", str(profile_a)))

                # Switching active profile via ContextVar resolves B (no DB yet -> None).
                tok = home_var.set(str(profile_b))
                try:
                    self.assertIsNone(resolve_active_db_path())
                    self.assertEqual(calls[-1], ("hermes-waltz", str(profile_b)))
                finally:
                    home_var.reset(tok)

                # Explicit hermes_home matching active_home calls plugin_data_dir directly
                # without invoking set_hermes_home_override (safe inside hosted scopes).
                override_spy = mock.Mock(side_effect=lambda val: home_var.set(str(val)))
                hermes_constants.set_hermes_home_override = override_spy
                self.assertEqual(
                    resolve_plugin_storage_dir(hermes_home=profile_a),
                    (profile_a / "plugin-data" / "hermes-waltz").resolve(),
                )
                override_spy.assert_not_called()

                # Explicit hermes_home differing from active_home overrides temporarily.
                self.assertEqual(
                    resolve_plugin_storage_dir(hermes_home=profile_b),
                    (profile_b / "plugin-data" / "hermes-waltz").resolve(),
                )
                override_spy.assert_called_once_with(str(profile_b))
                self.assertEqual(home_var.get(), str(profile_a))

                # Symlinked plugin-data/hermes-waltz (escaping or circular) is rejected
                # before plugin_data_dir is invoked.
                evil_profile = profile_a / "profiles" / "evil"
                evil_plugin_data = evil_profile / "plugin-data"
                evil_plugin_data.mkdir(parents=True, exist_ok=True)
                (evil_plugin_data / "hermes-waltz").symlink_to(
                    a_db.parent, target_is_directory=True
                )
                calls_before = len(calls)
                self.assertIsNone(resolve_plugin_storage_dir(hermes_home=evil_profile))
                self.assertEqual(len(calls), calls_before)
                (evil_plugin_data / "hermes-waltz").unlink()

                loop_x = evil_plugin_data / "hermes-waltz"
                loop_y = evil_plugin_data / "hermes-waltz-loop"
                loop_x.symlink_to(loop_y)
                loop_y.symlink_to(loop_x)
                self.assertIsNone(resolve_plugin_storage_dir(hermes_home=evil_profile))
                self.assertEqual(len(calls), calls_before)

                # Deleted named profile (FileNotFoundError from plugin_data_dir) returns None.
                deleted_profile = profile_a / "profiles" / "deleted"
                tok_del = home_var.set(str(deleted_profile))
                try:
                    self.assertIsNone(resolve_plugin_storage_dir())
                    self.assertIsNone(resolve_active_db_path())
                finally:
                    home_var.reset(tok_del)

                # Unexpected resolver errors propagate instead of falling back.
                hermes_constants.get_hermes_home = mock.Mock(
                    side_effect=RuntimeError("profile routing failed")
                )
                with self.assertRaisesRegex(RuntimeError, "profile routing failed"):
                    resolve_active_db_path()

    def test_resolve_active_db_path_rejects_escapes_and_symlink_loops(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            profile_a = root / "profile-a"
            profile_b = profile_a / "profiles" / "b"

            a_db = profile_a / "plugin-data" / "hermes-waltz" / "waltz.db"
            a_db.parent.mkdir(parents=True, exist_ok=True)
            a_db.write_bytes(b"")

            b_plugin_data = profile_b / "plugin-data"
            b_plugin_data.mkdir(parents=True, exist_ok=True)

            # Symlinked storage dir escaping B/plugin-data into A is rejected.
            evil_dir = b_plugin_data / "hermes-waltz"
            evil_dir.symlink_to(a_db.parent, target_is_directory=True)
            self.assertIsNone(resolve_plugin_storage_dir(hermes_home=profile_b))
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))
            evil_dir.unlink()

            # Symlinked waltz.db escaping B/plugin-data into A is rejected.
            evil_dir.mkdir(parents=True, exist_ok=True)
            (evil_dir / "waltz.db").symlink_to(a_db)
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))
            (evil_dir / "waltz.db").unlink()

            # Circular symlink waltz.db returns None cleanly.
            loop_a = evil_dir / "waltz.db"
            loop_b = evil_dir / "waltz-loop.db"
            loop_a.symlink_to(loop_b)
            loop_b.symlink_to(loop_a)
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))
            loop_a.unlink()
            loop_b.unlink()
            evil_dir.rmdir()

            # Symlinked plugin-data directory itself escaping to A/plugin-data is rejected.
            profile_c = root / "profile-c"
            profile_c.mkdir(parents=True, exist_ok=True)
            (profile_c / "plugin-data").symlink_to(
                profile_a / "plugin-data", target_is_directory=True
            )
            self.assertIsNone(resolve_plugin_storage_dir(hermes_home=profile_c))
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_c))

            # Valid intra-profile symlink inside <owner_home>/plugin-data returns canonical path.
            profile_d = root / "profile-d"
            d_plugin_data = profile_d / "plugin-data"
            real_store_db = d_plugin_data / "real-direct-store" / "waltz.db"
            real_store_db.parent.mkdir(parents=True, exist_ok=True)
            real_store_db.write_bytes(b"")
            alias_dir = d_plugin_data / "hermes-waltz"
            alias_dir.mkdir(parents=True, exist_ok=True)
            (alias_dir / "waltz.db").symlink_to(real_store_db)
            self.assertEqual(
                resolve_active_db_path(hermes_home=profile_d),
                real_store_db.resolve(),
            )

    def test_migrate_legacy_db_preserves_wal_data_and_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            legacy_db = root / "agent-plugin-hermes-waltz-23f35c25" / "waltz.db"
            target_db = root / "hermes-waltz" / "waltz.db"
            legacy_db.parent.mkdir(parents=True, exist_ok=True)

            # Seed a WAL-mode DB and leave an open writer connection so uncheckpointed
            # WAL frames exist while migration runs.
            src = sqlite3.connect(str(legacy_db))
            try:
                src.execute("PRAGMA journal_mode=WAL")
                src.execute("PRAGMA wal_autocheckpoint=0")
                src.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, body TEXT)")
                src.execute("INSERT INTO items (id, body) VALUES (1, 'from-wal')")
                src.commit()

                migrated = migrate_legacy_db_if_needed(legacy_db, target_db)
                self.assertTrue(migrated)
            finally:
                src.close()

            self.assertTrue(legacy_db.is_file())
            self.assertTrue(target_db.is_file())
            dst = sqlite3.connect(str(target_db))
            try:
                rows = dst.execute("SELECT id, body FROM items").fetchall()
                self.assertEqual(rows, [(1, "from-wal")])
                dst.execute("INSERT INTO items (id, body) VALUES (2, 'target-only')")
                dst.commit()
            finally:
                dst.close()

            # Second call is a no-op and never overwrites target_db.
            self.assertFalse(migrate_legacy_db_if_needed(legacy_db, target_db))
            dst = sqlite3.connect(str(target_db))
            try:
                rows = dst.execute("SELECT id, body FROM items ORDER BY id").fetchall()
                self.assertEqual(rows, [(1, "from-wal"), (2, "target-only")])
            finally:
                dst.close()

            # Same-path and missing-source calls are no-ops.
            self.assertFalse(migrate_legacy_db_if_needed(target_db, target_db))
            self.assertFalse(
                migrate_legacy_db_if_needed(root / "missing.db", root / "other" / "waltz.db")
            )

            # Concurrent creation of target_db before publish must not overwrite it
            # and must clean up temporary migration files.
            race_target = root / "race" / "waltz.db"
            real_link = os.link

            def _racing_link(src_path: Path | str, dst_path: Path | str) -> None:
                Path(dst_path).write_bytes(b"winner")
                real_link(src_path, dst_path)

            with mock.patch("waltz.hermes_adapter.db_path.os.link", side_effect=_racing_link):
                self.assertFalse(migrate_legacy_db_if_needed(legacy_db, race_target))
            self.assertEqual(race_target.read_bytes(), b"winner")
            self.assertEqual(list(race_target.parent.glob("*.migrate.tmp")), [])

            # Corrupt non-SQLite legacy DB fails cleanly and leaves no temp file behind.
            corrupt_legacy = root / "corrupt-legacy" / "waltz.db"
            corrupt_legacy.parent.mkdir(parents=True, exist_ok=True)
            corrupt_legacy.write_bytes(b"not a sqlite database")
            corrupt_target = root / "corrupt-target" / "waltz.db"
            with self.assertRaises(sqlite3.DatabaseError):
                migrate_legacy_db_if_needed(corrupt_legacy, corrupt_target)
            self.assertFalse(corrupt_target.exists())
            self.assertEqual(list(corrupt_target.parent.glob("*.migrate.tmp")), [])


if __name__ == "__main__":
    unittest.main()
