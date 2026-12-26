"""Automated unit tests for JARVIS Milestone 8 (Windows Hello check, scrypt PIN & review)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.database import Database
from security.audit_log import AuditLogger
from security.auth_manager import (
    MAX_PIN_ATTEMPTS,
    AuthError,
    AuthManager,
    run_security_review,
)
from security.secret_store import SecretStore


class _FakeVault:
    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, user: str):
        return self._data.get((service, user))

    def set_password(self, service: str, user: str, val: str) -> None:
        self._data[(service, user)] = val

    def delete_password(self, service: str, user: str) -> None:
        self._data.pop((service, user), None)


class Milestone8Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "m8.db"
        self.db = Database(self.db_path)
        self.audit = AuditLogger(self.db_path)
        self.vault = _FakeVault()
        self.store = SecretStore(backend=self.vault)
        self._now = 100.0
        self.auth = AuthManager(
            db=self.db,
            secret_store=self.store,
            audit=self.audit,
            hello_checker=lambda: "DeviceNotPresent",
            clock=lambda: self._now,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_pin_is_hashed_with_scrypt_and_never_plaintext(self) -> None:
        with self.assertRaises(AuthError):
            self.auth.set_pin("12")  # too short
        with self.assertRaises(AuthError):
            self.auth.set_pin("abcd")  # non-numeric

        self.auth.set_pin("4826")
        self.assertTrue(self.auth.has_pin())

        # Stored value in vault MUST be scrypt hash, never '4826'
        stored = next(iter(self.vault._data.values()))
        self.assertTrue(stored.startswith("scrypt$"))
        self.assertNotIn("4826", stored)

        # Verify right/wrong PIN
        self.assertTrue(self.auth.verify_pin("4826", "TEST"))
        self.assertFalse(self.auth.verify_pin("0000", "TEST"))

        # Audit log must never contain PIN or hash
        for entry in self.audit.list_recent(20):
            self.assertNotIn("4826", entry.detail)
            self.assertNotIn("scrypt$", entry.detail)

    def test_pin_lockout_after_max_attempts(self) -> None:
        self.auth.set_pin("1357")
        for _ in range(MAX_PIN_ATTEMPTS - 1):
            self.assertFalse(self.auth.verify_pin("9999", "TEST"))
        with self.assertRaises(AuthError) as ctx:
            self.auth.verify_pin("9999", "TEST")
        self.assertIn("cooldown", str(ctx.exception))
        self.assertGreater(self.auth.remaining_lockout_seconds(), 0)

        # After 61 seconds cooldown clears
        self._now += 61.0
        self.assertEqual(self.auth.remaining_lockout_seconds(), 0)
        self.assertTrue(self.auth.verify_pin("1357", "TEST"))

    def test_camera_off_by_default_and_security_review(self) -> None:
        self.assertFalse(self.auth.is_camera_enabled())
        report = run_security_review(self.db, self.store, self.auth, approved_folder_count=1)
        labels = {item.label: item for item in report}
        self.assertEqual(labels["Camera Privacy"].status, "PASS")
        self.assertEqual(labels["Windows Hello"].status, "INFO")
        self.assertEqual(labels["High-Risk Action PIN"].status, "WARN")

        self.auth.set_pin("2468")
        report2 = run_security_review(self.db, self.store, self.auth, approved_folder_count=1)
        labels2 = {item.label: item for item in report2}
        self.assertEqual(labels2["High-Risk Action PIN"].status, "PASS")


if __name__ == "__main__":
    unittest.main()
