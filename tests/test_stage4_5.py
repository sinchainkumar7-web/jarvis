"""Automated tests for Stage 4 (chunked document RAG) and Stage 5 (feedback workflow)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.chat_service import ChatService
from core.database import Database
from core.document_search import DocumentIndex, chunk_text
from core.feedback import FeedbackError, FeedbackStore
from security.audit_log import AuditLogger
from security.file_guard import FileAccessDeniedError, FileGuard


class Stage4And5Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "s45.db"
        self.db = Database(self.db_path)
        self.audit = AuditLogger(self.db_path)
        self.guard = FileGuard(self.db)
        self.docs_dir = self.root / "docs"
        self.docs_dir.mkdir()
        self.guard.approve_folder(self.docs_dir)

        self.doc_index = DocumentIndex(self.guard, self.audit, db_path=self.db_path)
        self.feedback = FeedbackStore(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_chunk_text_overlap_and_retrieval_with_citation(self) -> None:
        long_text = ("Solar panels convert sunlight into electricity cleanly. " * 25) + (
            "The secret project codename is Aurora Borealis."
        )
        chunks = chunk_text(long_text, chunk_size=250, overlap=50)
        self.assertGreater(len(chunks), 3)

        guide = self.docs_dir / "energy.md"
        guide.write_text(long_text, encoding="utf-8")
        indexed = self.doc_index.index_file(guide)
        self.assertGreaterEqual(indexed.chunk_count, 3)

        hits = self.doc_index.retrieve_passages("project codename Aurora", top_k=2)
        self.assertTrue(hits)
        self.assertEqual(hits[0].file_name, "energy.md")
        self.assertIn("Aurora Borealis", hits[0].text)
        self.assertIn("Chunk #", hits[0].citation())

        # Not found clearly stated
        missing = self.doc_index.answer_local("zebra submarine volcano")
        self.assertIn("NOT FOUND", missing)

        # Sensitive .env blocked
        env_file = self.docs_dir / ".env"
        env_file.write_text("KEY=123", encoding="utf-8")
        with self.assertRaises(FileAccessDeniedError):
            self.doc_index.index_file(env_file)

    def test_feedback_approval_isolation_and_secret_block(self) -> None:
        with self.assertRaises(FeedbackError):
            self.feedback.add_feedback("q", "a", "down", correction="api_key: sk-1234567890abcdef")

        e = self.feedback.add_feedback(
            "Capital of India?",
            "Mumbai",
            "down",
            correction="The capital of India is New Delhi.",
        )
        self.assertEqual(e.status, "pending")
        # Pending feedback MUST NOT appear in prompt context!
        self.assertEqual(self.feedback.format_approved_for_prompt("Capital of India"), "")

        self.feedback.set_status(e.id, "approved")
        ctx = self.feedback.format_approved_for_prompt("What is the capital of India?")
        self.assertIn("New Delhi", ctx)
        self.assertIn("does NOT alter model weights", ctx)

        service = ChatService(self.db, feedback_store=self.feedback)
        conv = service.ensure_conversation(None)
        _u, payload = service.prepare_user_turn(conv.id, "capital of India?")
        self.assertIn("New Delhi", payload[0]["content"])


if __name__ == "__main__":
    unittest.main()
