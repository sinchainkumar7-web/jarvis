"""Automated tests for JARVIS Milestone 4 (confirmed file ops, Recycle Bin & Undo)."""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from core.database import Database
from core.file_ops import FileOperationError, SafeFileOperations
from security.audit_log import AuditLogger
from security.file_guard import FileAccessDeniedError, FileGuard


class Milestone4Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "m4_test.db"
        self.db = Database(self.db_path)
        self.audit = AuditLogger(self.db_path)
        self.guard = FileGuard(self.db)

        self.dir_a = self.root / "folder_a"
        self.dir_b = self.root / "folder_b"
        self.outside = self.root / "outside"
        self.dir_a.mkdir()
        self.dir_b.mkdir()
        self.outside.mkdir()

        self.guard.approve_folder(self.dir_a)
        self.guard.approve_folder(self.dir_b)

        self.trashed: list[str] = []

        def fake_trash(path: str) -> None:
            p = Path(path)
            self.trashed.append(str(p))
            if p.exists():
                p.unlink()

        self.ops = SafeFileOperations(self.guard, self.audit, db_path=self.db_path, trash_fn=fake_trash)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_create_blocks_overwrite_and_sensitive_names_and_undo(self) -> None:
        created = self.ops.create_file(self.dir_a, "notes.txt", "SECRET_BODY_123")
        self.assertTrue(created.exists())

        # Overwrite blocked
        with self.assertRaises(FileOperationError):
            self.ops.create_file(self.dir_a, "notes.txt", "overwrite")

        # Sensitive filename blocked
        with self.assertRaises(FileAccessDeniedError):
            self.ops.create_file(self.dir_a, ".env", "KEY=123")

        # Traversal filename blocked
        with self.assertRaises(FileOperationError):
            self.ops.create_file(self.dir_a, "../evil.txt", "nope")

        # Undo moves created file to Recycle Bin
        msg = self.ops.undo_last()
        self.assertIn("Undo complete", msg)
        self.assertFalse(created.exists())
        self.assertEqual(len(self.trashed), 1)

        # Audit log must never contain file body text
        for entry in self.audit.list_recent(20):
            self.assertNotIn("SECRET_BODY_123", entry.detail)

    def test_rename_move_and_undo_chain(self) -> None:
        src = self.ops.create_file(self.dir_a, "draft.txt", "hello")
        renamed = self.ops.rename_file(src, "final.txt")
        self.assertEqual(renamed.name, "final.txt")
        self.assertFalse(src.exists())

        moved = self.ops.move_file(renamed, self.dir_b)
        self.assertEqual(moved.parent.resolve(), self.dir_b.resolve())

        # Moving outside approved folders is strictly blocked
        with self.assertRaises(FileAccessDeniedError):
            self.ops.move_file(moved, self.outside)

        # Undo MOVE -> back to dir_a/final.txt
        self.ops.undo_last()
        self.assertTrue(renamed.exists())
        # Undo RENAME -> back to dir_a/draft.txt
        self.ops.undo_last()
        self.assertTrue(src.exists())

    def test_delete_uses_recycle_bin_and_is_audited(self) -> None:
        target = self.ops.create_file(self.dir_a, "old.txt", "bye")
        self.ops.delete_to_recycle_bin(target)
        self.assertFalse(target.exists())
        self.assertEqual(len(self.trashed), 1)
        logs = self.audit.list_recent(10)
        self.assertTrue(any(e.action == "DELETE_FILE" and e.status == "OK" for e in logs))

    def test_organize_by_type_plan_execute_and_stop(self) -> None:
        (self.dir_a / "photo.png").write_bytes(b"img")
        (self.dir_a / "script.py").write_text("print(1)", encoding="utf-8")
        (self.dir_a / ".env").write_text("SECRET=1", encoding="utf-8")

        plans = self.ops.plan_organize_by_type(self.dir_a)
        names = [Path(p.source_path).name for p in plans]
        self.assertIn("photo.png", names)
        self.assertIn("script.py", names)
        self.assertNotIn(".env", names)  # Sensitive file untouched!

        # Stop event stops before moving anything
        stop_event = threading.Event()
        stop_event.set()
        moved_zero = self.ops.execute_organize_plan(plans, stop_event=stop_event)
        self.assertEqual(moved_zero, 0)
        self.assertTrue((self.dir_a / "photo.png").exists())

        # Execute normally
        moved = self.ops.execute_organize_plan(plans)
        self.assertEqual(moved, 2)
        self.assertTrue((self.dir_a / "Images" / "photo.png").exists())
        self.assertTrue((self.dir_a / "Code" / "script.py").exists())
        self.assertTrue((self.dir_a / ".env").exists())


if __name__ == "__main__":
    unittest.main()
