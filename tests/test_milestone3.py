"""Automated tests for JARVIS Milestone 3 (read-only guard, search, summarizer & audit log)."""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path

from core.database import Database
from core.file_manager import ReadOnlyFileManager
from core.file_summarizer import summarize_text_offline
from security.audit_log import AuditLogger
from security.file_guard import FileAccessDeniedError, FileGuard, is_sensitive_file, is_sensitive_path


class Milestone3Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "jarvis_test.db"
        self.db = Database(self.db_path)
        self.audit = AuditLogger(self.db_path)

        self.approved_dir = self.root / "my_notes"
        self.approved_dir.mkdir()
        self.outside_dir = self.root / "private_outside"
        self.outside_dir.mkdir()

        self.secret_file = self.outside_dir / "outside.txt"
        self.secret_file.write_text("TOP SECRET OUTSIDE", encoding="utf-8")

        self.env_file = self.approved_dir / ".env"
        self.env_file.write_text("API_KEY=do_not_read", encoding="utf-8")

        self.sample_doc = self.approved_dir / "plan.txt"
        self.sample_doc.write_text(
            "JARVIS ek personal AI assistant hai jo Windows par chalta hai. "
            "Security hamari sabse badi priority hai aur sab files read-only khulti hain. "
            "Offline summary bina kisi internet upload ke laptop par hi banti hai. "
            "Aaj ka weather accha hai aur chai peene ka mann hai. "
            "Approved folders ke bahar kisi file ka access strictly blocked hai.",
            encoding="utf-8",
        )

        self.guard = FileGuard(self.db)
        self.manager = ReadOnlyFileManager(self.guard, self.audit)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_blocks_system_paths_and_drive_roots(self) -> None:
        blocked, _ = is_sensitive_path(Path(os.environ.get("WINDIR", r"C:\Windows")))
        self.assertTrue(blocked)
        blocked_root, _ = is_sensitive_path(Path("C:\\"))
        self.assertTrue(blocked_root)
        blocked_browser, _ = is_sensitive_path(
            Path(r"C:\Users\Demo\AppData\Local\Google\Chrome\User Data\Default")
        )
        self.assertTrue(blocked_browser)
        blocked_ssh, _ = is_sensitive_path(Path(r"C:\Users\Demo\.ssh"))
        self.assertTrue(blocked_ssh)

        with self.assertRaises(FileAccessDeniedError):
            self.manager.approve_folder(os.environ.get("WINDIR", r"C:\Windows"))

    def test_blocks_sensitive_files_inside_approved_folder(self) -> None:
        self.manager.approve_folder(self.approved_dir)
        blocked, _ = is_sensitive_file(self.env_file)
        self.assertTrue(blocked)

        with self.assertRaises(FileAccessDeniedError):
            self.manager.read_preview(self.env_file)

        # Ensure .env never appears in file listing/search
        entries = self.manager.search_files(query="", search_content=True)
        names = [e.name for e in entries]
        self.assertIn("plan.txt", names)
        self.assertNotIn(".env", names)

    def test_blocks_path_traversal_outside_approved_folder(self) -> None:
        self.manager.approve_folder(self.approved_dir)
        traversal = self.approved_dir / ".." / "private_outside" / "outside.txt"
        with self.assertRaises(FileAccessDeniedError):
            self.manager.read_preview(traversal)

        logs = self.audit.list_recent(10)
        self.assertTrue(any(entry.status == "BLOCKED" and entry.action == "PREVIEW_FILE" for entry in logs))

    def test_content_search_and_stop_cancellation(self) -> None:
        self.manager.approve_folder(self.approved_dir)
        hits = self.manager.search_files(query="priority", search_content=True)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].name, "plan.txt")
        self.assertIn("priority", hits[0].match_snippet.lower())

        # Emergency stop cancels search immediately
        stop_event = threading.Event()
        stop_event.set()
        stopped_hits = self.manager.search_files(query="plan", stop_event=stop_event)
        self.assertEqual(stopped_hits, [])

    def test_offline_summarizer_and_audit_privacy(self) -> None:
        self.manager.approve_folder(self.approved_dir)
        preview, summary = self.manager.summarize_file_offline(self.sample_doc, max_sentences=3)
        self.assertTrue(preview.is_supported)
        self.assertEqual(summary.mode_label, "LOCAL OFFLINE (Extractive)")
        self.assertTrue(summary.summary_text.startswith("• "))
        self.assertGreater(summary.total_words, 20)

        # Verify Devanagari Hindi punctuation splits properly too
        hindi_sum = summarize_text_offline(
            "यह पहला वाक्य है। यह दूसरा महत्वपूर्ण वाक्य है। यह तीसरा वाक्य है।",
            max_sentences=2,
        )
        self.assertIn("• ", hindi_sum.summary_text)

        # Audit log must NOT store file body text
        logs = self.audit.list_recent(20)
        self.assertTrue(any(entry.action == "SUMMARIZE_FILE" and entry.status == "OK" for entry in logs))
        for entry in logs:
            self.assertNotIn("chai peene ka mann", entry.detail)
            self.assertNotIn("do_not_read", entry.detail)


if __name__ == "__main__":
    unittest.main()
