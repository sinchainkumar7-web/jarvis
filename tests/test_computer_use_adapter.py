"""Unit tests for the isolated ComputerUseAdapter (preview, test mode, confirm, cancel, timeout, FileGuard)."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from core.computer_use_adapter import (
    ComputerUseAdapter,
    ComputerUseTask,
    WindowInfo,
    detect_backend_availability,
)
from core.database import Database
from core.skill_router import build_default_skill_router
from core.file_manager import ReadOnlyFileManager
from security.audit_log import AuditLogger
from security.file_guard import FileGuard


class ComputerUseAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = Database(self.root / "cu.db")
        self.audit = AuditLogger(self.db.db_path)
        self.guard = FileGuard(self.db)
        self.focused: list[int] = []
        self.mock_windows = [
            WindowInfo(hwnd=101, title="Untitled - Notepad", rect=(10, 10, 600, 400)),
            WindowInfo(hwnd=202, title="JARVIS - Voice AI", rect=(50, 50, 1100, 720)),
        ]
        self.adapter = ComputerUseAdapter(
            file_guard=self.guard,
            audit_logger=self.audit,
            window_lister=lambda: self.mock_windows,
            window_focuser=lambda hwnd: (self.focused.append(hwnd) or True),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_test_mode_previews_without_touching_os(self) -> None:
        task = ComputerUseTask("focus_window", {"title": "Notepad"})
        res = self.adapter.execute(task, test_mode=True)
        self.assertTrue(res.ok)
        self.assertEqual(res.status, "test_mode")
        self.assertTrue(res.test_mode)
        self.assertEqual(self.focused, [])

    def test_focus_window_requires_confirmation_then_executes(self) -> None:
        task = ComputerUseTask("focus_window", {"title": "Notepad"})
        denied = self.adapter.execute(task, confirmed=False)
        self.assertFalse(denied.ok)
        self.assertEqual(denied.status, "confirmation_required")
        self.assertEqual(self.focused, [])

        ok = self.adapter.execute(task, confirmed=True)
        self.assertTrue(ok.ok)
        self.assertEqual(ok.status, "executed")
        self.assertEqual(self.focused, [101])
        self.assertIn("Untitled - Notepad", ok.message)

    def test_cancellation_and_timeout_guards(self) -> None:
        ev = threading.Event()
        ev.set()
        cancelled = self.adapter.execute(ComputerUseTask("list_windows"), stop_event=ev)
        self.assertFalse(cancelled.ok)
        self.assertEqual(cancelled.status, "cancelled")

        def _slow_list():
            time.sleep(1.5)
            return []

        slow_adapter = ComputerUseAdapter(window_lister=_slow_list, audit_logger=self.audit)
        timed_out = slow_adapter.execute(ComputerUseTask("list_windows", timeout_sec=0.25))
        self.assertFalse(timed_out.ok)
        self.assertEqual(timed_out.status, "timeout")

    def test_filesystem_guard_and_terminal_block(self) -> None:
        blocked_task = ComputerUseTask("run_shell", {"cmd": "whoami"})
        res = self.adapter.execute(blocked_task, confirmed=True)
        self.assertFalse(res.ok)
        self.assertEqual(res.status, "blocked")

        # Unapproved OS folder MUST be blocked by FileGuard
        blocked_path = self.adapter.execute(
            ComputerUseTask("check_approved_path", {"path": r"C:\Windows\System32"}),
            confirmed=True,
        )
        self.assertFalse(blocked_path.ok)
        self.assertEqual(blocked_path.status, "blocked")

    def test_connected_to_skill_router_and_real_backend_check(self) -> None:
        fm = ReadOnlyFileManager(self.guard, self.audit)
        router = build_default_skill_router(self.db, fm, self.audit)
        ids = [a.action_id for a in router.list_actions()]
        self.assertIn("windows.list_windows", ids)
        self.assertIn("windows.focus_window", ids)
        self.assertIn("apps.open", ids)
        self.assertIn("browser.open_url", ids)

        avail = detect_backend_availability()
        self.assertIn("win32_ctypes_stdlib", avail)
        self.assertIn("pywinauto", avail)
        self.assertIn("playwright", avail)


if __name__ == "__main__":
    unittest.main()
