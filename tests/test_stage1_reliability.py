"""Stage 1 reliability tests: secret-safe logging, timeouts, and stale-signal guard."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from security.error_logger import redact_secrets


class Stage1ReliabilityTests(unittest.TestCase):
    def test_redact_secrets_masks_all_known_key_formats(self) -> None:
        raw = (
            "Authorization: Bearer abcdef1234567890 | "
            "gemini=AQ.Ab8FAKEKEY1234567890 | "
            "old=AIzaSyFAKEKEY123456789012345 | "
            "or=sk-or-v1-FAKEKEY1234567890 | "
            "groq=gsk_FAKEKEY1234567890"
        )
        safe = redact_secrets(raw)
        self.assertNotIn("AQ.Ab8FAKEKEY", safe)
        self.assertNotIn("AIzaSyFAKEKEY", safe)
        self.assertNotIn("sk-or-v1-FAKEKEY", safe)
        self.assertNotIn("gsk_FAKEKEY", safe)
        self.assertNotIn("abcdef1234567890", safe)
        self.assertIn("[REDACTED]", safe)

    def test_extra_secret_redaction_works_for_custom_tokens(self) -> None:
        safe = redact_secrets("failed with my-custom-secret-token", extra_secret="my-custom-secret-token")
        self.assertNotIn("my-custom-secret-token", safe)
        self.assertIn("[REDACTED]", safe)


if __name__ == "__main__":
    unittest.main()
