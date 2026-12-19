"""Offline unit tests for waltz.hermes_adapter and root plugin entrypoint."""

from __future__ import annotations

import contextvars
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from waltz.hermes_adapter import (
    pointer_file_path,
    record_active_db_path,
    resolve_active_db_path,
)


class TestDbPathHelper(unittest.TestCase):
    def test_pointer_write_resolve_and_fallback_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            hermes_home = Path(tmpdir) / "hermes-home"
            self.assertIsNone(resolve_active_db_path(hermes_home=hermes_home))

            # Direct fallback: plugin-data/hermes-waltz/waltz.db
            direct_db = hermes_home / "plugin-data" / "hermes-waltz" / "waltz.db"
            direct_db.parent.mkdir(parents=True, exist_ok=True)
            direct_db.write_bytes(b"")
            self.assertEqual(resolve_active_db_path(hermes_home=hermes_home), direct_db)

            # Hashed dirs take precedence over direct fallback, newest mtime wins.
            older_db = hermes_home / "plugin-data" / "agent-plugin-hermes-waltz-aaaa" / "waltz.db"
            newer_db = hermes_home / "plugin-data" / "agent-plugin-hermes-waltz-bbbb" / "waltz.db"
            older_db.parent.mkdir(parents=True, exist_ok=True)
            newer_db.parent.mkdir(parents=True, exist_ok=True)
            older_db.write_bytes(b"")
            newer_db.write_bytes(b"")
            os.utime(older_db, (1_700_000_000, 1_700_000_000))
            os.utime(newer_db, (1_700_000_500, 1_700_000_500))
            self.assertEqual(resolve_active_db_path(hermes_home=hermes_home), newer_db)

            # In-profile pointer file takes top precedence for automatic discovery.
            in_profile_db = hermes_home / "plugin-data" / "custom-in-profile" / "waltz.db"
            in_profile_db.parent.mkdir(parents=True, exist_ok=True)
            in_profile_db.write_bytes(b"")
            record_active_db_path(in_profile_db, hermes_home=hermes_home)
            ptr = pointer_file_path(hermes_home=hermes_home)
            self.assertTrue(ptr.is_file())
            self.assertEqual(
                resolve_active_db_path(hermes_home=hermes_home),
                in_profile_db.resolve(),
            )

            # If in-profile pointed DB disappears, fall back to scan.
            in_profile_db.unlink()
            self.assertEqual(resolve_active_db_path(hermes_home=hermes_home), newer_db)

            # Custom pointer outside plugin-data is ignored by automatic discovery
            # (allow_custom_pointer=False) and accepted only for explicitly trusted
            # standalone resolution (allow_custom_pointer=True).
            pointed_db = Path(tmpdir) / "custom" / "waltz.db"
            pointed_db.parent.mkdir(parents=True, exist_ok=True)
            pointed_db.write_bytes(b"")
            record_active_db_path(pointed_db, hermes_home=hermes_home)
            self.assertTrue(ptr.is_file())
            self.assertEqual(resolve_active_db_path(hermes_home=hermes_home), newer_db)
            self.assertEqual(
                resolve_active_db_path(hermes_home=hermes_home, allow_custom_pointer=True),
                pointed_db.resolve(),
            )

            # If custom pointed DB disappears, fall back to scan.
            pointed_db.unlink()
            self.assertEqual(
                resolve_active_db_path(hermes_home=hermes_home, allow_custom_pointer=True),
                newer_db,
            )

    def test_resolve_active_db_path_uses_profile_scope_and_rejects_escapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            profile_a = root / "profile-a"
            profile_b = profile_a / "profiles" / "b"

            a_db = profile_a / "plugin-data" / "agent-plugin-hermes-waltz-aaa" / "waltz.db"
            a_db.parent.mkdir(parents=True, exist_ok=True)
            a_db.write_bytes(b"")
            record_active_db_path(a_db, hermes_home=profile_a)

            b_plugin_data = profile_b / "plugin-data"
            b_plugin_data.mkdir(parents=True, exist_ok=True)

            # Relative pointer target is rejected in both automatic and custom modes.
            b_ptr = pointer_file_path(profile_b)
            b_ptr.write_text("../../plugin-data/agent-plugin-hermes-waltz-aaa/waltz.db\n")
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))
            self.assertIsNone(
                resolve_active_db_path(hermes_home=profile_b, allow_custom_pointer=True)
            )

            # Absolute path traversal escaping B/plugin-data into A is rejected.
            traversal_target = (
                f"{b_plugin_data}/../../../plugin-data/agent-plugin-hermes-waltz-aaa/waltz.db"
            )
            b_ptr.write_text(traversal_target + "\n")
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))

            # Symlinked pointer file pointing to A's pointer file is rejected.
            b_ptr.unlink()
            b_ptr.symlink_to(pointer_file_path(profile_a))
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))
            b_ptr.unlink()

            # Symlinked pointer target inside B/plugin-data escaping to A is rejected.
            escape_dir = b_plugin_data / "escape-link"
            escape_dir.symlink_to(a_db.parent, target_is_directory=True)
            b_ptr.write_text(str(escape_dir / "waltz.db") + "\n")
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))
            b_ptr.unlink()
            escape_dir.unlink()

            # Symlinked hashed and direct scan candidates escaping to A are rejected.
            evil_hashed = b_plugin_data / "agent-plugin-hermes-waltz-evil"
            evil_hashed.symlink_to(a_db.parent, target_is_directory=True)
            evil_direct_dir = b_plugin_data / "hermes-waltz"
            evil_direct_dir.mkdir(parents=True, exist_ok=True)
            (evil_direct_dir / "waltz.db").symlink_to(a_db)
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))
            evil_hashed.unlink()
            (evil_direct_dir / "waltz.db").unlink()
            evil_direct_dir.rmdir()

            # Symlinked plugin-data directory itself escaping to A/plugin-data is rejected.
            profile_c = root / "profile-c"
            profile_c.mkdir(parents=True, exist_ok=True)
            (profile_c / "plugin-data").symlink_to(
                profile_a / "plugin-data", target_is_directory=True
            )
            self.assertIsNone(resolve_active_db_path(hermes_home=profile_c))

            # Delegation to hermes_constants.get_hermes_home via profile_scope:
            # 1) respects active ContextVar override instead of os.environ["HERMES_HOME"];
            # 2) propagates resolver exceptions instead of falling back to A.
            home_var: contextvars.ContextVar[str] = contextvars.ContextVar(
                "test_db_path_home", default=str(profile_a)
            )
            hermes_constants = types.ModuleType("hermes_constants")
            hermes_constants.get_hermes_home = lambda: home_var.get()

            with (
                mock.patch.dict(sys.modules, {"hermes_constants": hermes_constants}),
                mock.patch.dict(os.environ, {"HERMES_HOME": str(profile_a)}, clear=False),
            ):
                self.assertEqual(resolve_active_db_path(), a_db.resolve())
                tok = home_var.set(str(profile_b))
                try:
                    self.assertIsNone(resolve_active_db_path())
                finally:
                    home_var.reset(tok)

                hermes_constants.get_hermes_home = mock.Mock(
                    side_effect=RuntimeError("profile routing failed")
                )
                with self.assertRaisesRegex(RuntimeError, "profile routing failed"):
                    resolve_active_db_path()

    def test_resolve_active_db_path_handles_symlink_loops_and_returns_canonical_paths(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            # 1. Circular symlink pointer file falls back to a valid DB under plugin-data.
            profile_a = root / "profile-a"
            a_plugin_data = profile_a / "plugin-data"
            a_valid_db = a_plugin_data / "agent-plugin-hermes-waltz-good" / "waltz.db"
            a_valid_db.parent.mkdir(parents=True, exist_ok=True)
            a_valid_db.write_bytes(b"")

            a_ptr = pointer_file_path(profile_a)
            ptr_loop_b = a_plugin_data / "ptr-loop-b"
            a_ptr.symlink_to(ptr_loop_b)
            ptr_loop_b.symlink_to(a_ptr)
            self.assertEqual(
                resolve_active_db_path(hermes_home=profile_a),
                a_valid_db.resolve(),
            )

            # Circular symlink pointer target also falls back to a valid DB.
            a_ptr.unlink()
            target_loop_a = a_plugin_data / "target-loop-a"
            target_loop_b = a_plugin_data / "target-loop-b"
            target_loop_a.symlink_to(target_loop_b)
            target_loop_b.symlink_to(target_loop_a)
            a_ptr.write_text(str(target_loop_a) + "\n", encoding="utf-8")
            self.assertEqual(
                resolve_active_db_path(hermes_home=profile_a),
                a_valid_db.resolve(),
            )

            # 2. Circular symlink scan candidates with no valid DB return None cleanly.
            profile_b = root / "profile-b"
            b_plugin_data = profile_b / "plugin-data"
            hashed_loop_dir = b_plugin_data / "agent-plugin-hermes-waltz-loop"
            hashed_loop_dir.mkdir(parents=True, exist_ok=True)
            hashed_loop_a = hashed_loop_dir / "waltz.db"
            hashed_loop_b = hashed_loop_dir / "waltz-loop.db"
            hashed_loop_a.symlink_to(hashed_loop_b)
            hashed_loop_b.symlink_to(hashed_loop_a)

            direct_loop_dir = b_plugin_data / "hermes-waltz"
            direct_loop_dir.mkdir(parents=True, exist_ok=True)
            direct_loop_a = direct_loop_dir / "waltz.db"
            direct_loop_b = direct_loop_dir / "waltz-loop.db"
            direct_loop_a.symlink_to(direct_loop_b)
            direct_loop_b.symlink_to(direct_loop_a)

            self.assertIsNone(resolve_active_db_path(hermes_home=profile_b))

            # 3. Valid intra-profile symlink inside <owner_home>/plugin-data returns the
            #    canonical resolved target for both hashed and direct scans.
            profile_c = root / "profile-c"
            c_plugin_data = profile_c / "plugin-data"
            real_direct_db = c_plugin_data / "real-direct-store" / "waltz.db"
            real_direct_db.parent.mkdir(parents=True, exist_ok=True)
            real_direct_db.write_bytes(b"")
            direct_alias_dir = c_plugin_data / "hermes-waltz"
            direct_alias_dir.mkdir(parents=True, exist_ok=True)
            (direct_alias_dir / "waltz.db").symlink_to(real_direct_db)

            self.assertEqual(
                resolve_active_db_path(hermes_home=profile_c),
                real_direct_db.resolve(),
            )

            real_hashed_dir = c_plugin_data / "real-hashed-store"
            real_hashed_dir.mkdir(parents=True, exist_ok=True)
            real_hashed_db = real_hashed_dir / "waltz.db"
            real_hashed_db.write_bytes(b"")
            hashed_alias_dir = c_plugin_data / "agent-plugin-hermes-waltz-alias"
            hashed_alias_dir.symlink_to(real_hashed_dir, target_is_directory=True)

            self.assertEqual(
                resolve_active_db_path(hermes_home=profile_c),
                real_hashed_db.resolve(),
            )


if __name__ == "__main__":
    unittest.main()
