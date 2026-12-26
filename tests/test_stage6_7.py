"""Automated tests for Stage 6 (Web Search grounding) and Stage 7 (fine-tuning dataset prep)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import httpx

from core.feedback import FeedbackStore
from core.provider_client import ProviderError
from core.training_manager import (
    export_verified_jsonl,
    get_fine_tuning_eligibility_note,
    validate_training_example,
)
from core.web_search import search_with_gemini_grounding


class Stage6And7Tests(unittest.TestCase):
    def test_web_search_blocked_offline_and_parses_sources(self) -> None:
        with self.assertRaises(ProviderError):
            search_with_gemini_grounding("today news", api_key="AQ.test", offline_mode=True)

        def handler(req: httpx.Request) -> httpx.Response:
            self.assertEqual(req.headers.get("x-goog-api-key"), "AQ.fake")
            body = json.loads(req.content.decode("utf-8"))
            self.assertIn("google_search", body["tools"][0])
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {"parts": [{"text": "Latest update from web."}]},
                            "groundingMetadata": {
                                "groundingChunks": [
                                    {"web": {"uri": "https://example.com/news", "title": "Example News"}}
                                ]
                            },
                        }
                    ]
                },
            )

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            res = search_with_gemini_grounding("latest news", api_key="AQ.fake", http_client=client)
        self.assertEqual(len(res.sources), 1)
        display = res.format_display()
        self.assertIn("UNTRUSTED EXTERNAL DATA", display)
        self.assertIn("https://example.com/news", display)
        self.assertIn("NOT saved to permanent memory", display)

    def test_training_dataset_exports_only_approved_deduped_clean_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fb = FeedbackStore(root / "fb.db")

            # Pending (must NOT export)
            fb.add_feedback("Pending Q?", "Wrong", "down", correction="Pending Answer")

            # Approved #1 & duplicate
            e1 = fb.add_feedback("What is Python?", "Old", "down", correction="Python is a programming language.")
            fb.set_status(e1.id, "approved")
            e2 = fb.add_feedback("  what is   python? ", "Old", "down", correction="Duplicate answer")
            fb.set_status(e2.id, "approved")

            # Approved #2 (for eval split)
            e3 = fb.add_feedback("Say namaste", "hi", "down", correction="Namaste! Kaise madad karoon?")
            fb.set_status(e3.id, "approved")

            # Approved #3 containing leaked secret (bypassed? force-insert via raw sqlite)
            import sqlite3
            conn = sqlite3.connect(str(root / "fb.db"))
            try:
                conn.execute(
                    "INSERT INTO feedback_entries (question, answer, rating, correction, status, created_at, updated_at) "
                    "VALUES ('secret q', 'x', 'down', 'sk-1234567890abcdef', 'approved', 'now', 'now')"
                )
                conn.commit()
            finally:
                conn.close()

            report = export_verified_jsonl(fb, root / "out", eval_ratio=0.5)
            self.assertEqual(report.exported_train, 1)
            self.assertEqual(report.exported_eval, 1)
            self.assertEqual(report.skipped_duplicates, 1)
            self.assertEqual(report.skipped_secrets, 1)

            line = report.train_path.read_text(encoding="utf-8").strip()
            self.assertTrue(validate_training_example(json.loads(line)))
            self.assertIn("Vertex AI", get_fine_tuning_eligibility_note())


if __name__ == "__main__":
    unittest.main()
