"""Automated tests for Stage 2 (.env/CLI helper) and Stage 3 (persistent SQLite memory)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.chat_service import ChatService
from core.database import Database
from core.memory import MemoryError, MemoryStore


class Stage2And3MemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "mem.db"
        self.store = MemoryStore(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_memory_blocks_secrets_and_duplicates(self) -> None:
        for bad in (
            "my api_key: AQ.FakeSecretKey12345",
            "openai sk-1234567890abcdef",
            "password = secret123",
            "otp: 998877",
        ):
            with self.assertRaises(MemoryError):
                self.store.add_memory(bad, approved=True)

        self.store.add_memory("Mujhe short Hinglish jawab pasand hain", approved=True)
        with self.assertRaises(MemoryError):
            self.store.add_memory("  mujhe short   hinglish jawab pasand hain  ", approved=True)

    def test_memory_persists_across_reopen_and_crud(self) -> None:
        item = self.store.add_memory("User learns Python on Windows", category="fact", approved=False)
        # Re-open SQLite DB simulating app restart
        reopened = MemoryStore(self.db_path)
        items = reopened.list_memories()
        self.assertEqual(len(items), 1)
        self.assertFalse(items[0].approved)

        # Pending memory must NOT appear in prompt context
        self.assertEqual(reopened.format_for_prompt("Python Windows"), "")

        reopened.set_approved(item.id, True)
        ctx = reopened.format_for_prompt("Tell me about Python")
        self.assertIn("User learns Python on Windows", ctx)

        reopened.update_memory(item.id, "User builds JARVIS with Python")
        self.assertIn("JARVIS", reopened.list_memories()[0].content)

        reopened.delete_memory(item.id)
        self.assertEqual(reopened.list_memories(), [])

        reopened.add_memory("Goal one", category="goal", approved=True)
        self.assertEqual(reopened.clear_all(), 1)
        self.assertEqual(reopened.list_memories(), [])

    def test_chat_service_injects_only_approved_memories(self) -> None:
        db = Database(self.db_path)
        self.store.add_memory("Secret unapproved note about mango", approved=False)
        self.store.add_memory("User loves cricket stats", category="preference", approved=True)

        service = ChatService(db, memory_store=self.store)
        conv = service.ensure_conversation(None)
        _u, payload = service.prepare_user_turn(conv.id, "Tell me about cricket and mango")
        system_prompt = payload[0]["content"]
        self.assertIn("User loves cricket stats", system_prompt)
        self.assertNotIn("Secret unapproved note about mango", system_prompt)


if __name__ == "__main__":
    unittest.main()
