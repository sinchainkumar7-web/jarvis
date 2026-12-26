"""Automated tests for JARVIS Milestone 5 (Offline Mode, Ollama detector & local tools)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx

from core.chat_service import ChatService
from core.config import ProviderConfig
from core.database import Database
from core.file_manager import ReadOnlyFileManager
from core.local_commands import LocalCommandRouter
from core.offline_manager import detect_ollama_status
from core.provider_client import ProviderError
from security.audit_log import AuditLogger
from security.file_guard import FileGuard


class Milestone5Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "m5_test.db"
        self.db = Database(self.db_path)
        self.audit = AuditLogger(self.db_path)
        self.guard = FileGuard(self.db)
        self.fm = ReadOnlyFileManager(self.guard, self.audit)

        self.notes_dir = self.root / "notes"
        self.notes_dir.mkdir()
        (self.notes_dir / "budget.txt").write_text(
            "Monthly budget zero rupees rakha hai. "
            "Free open-source tools hi use karenge. "
            "Offline security hamari priority hai.",
            encoding="utf-8",
        )
        (self.notes_dir / ".env").write_text("SECRET=blocked", encoding="utf-8")
        self.guard.approve_folder(self.notes_dir)

        self.router = LocalCommandRouter(self.fm, self.audit)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_detect_ollama_status_running_and_offline(self) -> None:
        def ok_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"models": [{"name": "qwen2.5:0.5b", "size": 419430400}]},
            )

        with httpx.Client(transport=httpx.MockTransport(ok_handler)) as c_ok:
            st = detect_ollama_status(http_client=c_ok)
        self.assertTrue(st.server_running)
        self.assertEqual(len(st.models), 1)
        self.assertEqual(st.models[0].name, "qwen2.5:0.5b")
        self.assertEqual(st.models[0].size_mb, 400.0)

        def fail_handler(_req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        with httpx.Client(transport=httpx.MockTransport(fail_handler)) as c_off:
            st_off = detect_ollama_status(http_client=c_off)
        self.assertFalse(st_off.server_running)
        self.assertEqual(st_off.models, [])

    def test_local_command_router_offline_tools(self) -> None:
        help_res = self.router.try_handle("madad", offline_mode=True)
        self.assertIsNotNone(help_res)
        self.assertIn("OFFLINE MODE", help_res.text)

        list_res = self.router.try_handle("files dikhao", offline_mode=True)
        self.assertIsNotNone(list_res)
        self.assertIn("budget.txt", list_res.text)
        self.assertNotIn(".env", list_res.text)  # Secret stays hidden

        search_res = self.router.try_handle("dhundo open-source", offline_mode=True)
        self.assertIsNotNone(search_res)
        self.assertIn("budget.txt", search_res.text)

        sum_res = self.router.try_handle("summarize budget.txt", offline_mode=True)
        self.assertIsNotNone(sum_res)
        self.assertIn("LOCAL OFFLINE", sum_res.text)
        self.assertIn("0 bytes uploaded", sum_res.text)

        # Normal chat falls through to None
        self.assertIsNone(self.router.try_handle("kaise ho dost?", offline_mode=True))

    def test_offline_mode_blocks_online_provider_in_chat_service(self) -> None:
        called = False

        def remote_sender(**_kwargs):
            nonlocal called
            called = True
            raise AssertionError("Online sender MUST NOT be called in Offline Mode!")

        service = ChatService(self.db, sender=remote_sender)
        conv = service.ensure_conversation(None)
        _u, payload = service.prepare_user_turn(conv.id, "hello")
        online_cfg = ProviderConfig(
            provider_id="openrouter",
            name="OpenRouter",
            base_url="https://openrouter.ai/api/v1",
            model="meta-llama/llama-3.2-3b-instruct:free",
            requires_api_key=True,
        )
        with self.assertRaises(ProviderError) as ctx:
            service.complete_assistant_turn(
                conversation_id=conv.id,
                payload=payload,
                config=online_cfg,
                offline_mode=True,
            )
        self.assertFalse(called)
        self.assertIn("Offline Mode ON", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
