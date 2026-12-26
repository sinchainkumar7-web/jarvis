"""Unit tests for the declarative SKILL.md Skill System."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.chat_service import ChatService
from core.config import ProviderConfig
from core.database import Database
from core.provider_client import ChatResponse
from core.skill_manager import SkillError, SkillManager
from security.audit_log import AuditLogger


class SkillSystemTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = Database(self.root / "test.db")
        self.audit = AuditLogger(self.db.db_path)
        self.skills_dir = self.root / "skills"
        self.manager = SkillManager(self.skills_dir, self.db, self.audit)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_save_match_toggle_and_delete_skill(self) -> None:
        sk = self.manager.save_skill(
            skill_id="gym_coach",
            name="Gym Coach",
            description="Workout plans",
            triggers=["gym", "workout", "diet"],
            instructions="Give short safe workout advice.",
            enable_immediately=False,
        )
        self.assertFalse(sk.enabled)
        self.assertEqual(self.manager.match_skills("mera workout plan banao"), [])

        enabled = self.manager.set_enabled("gym_coach", True)
        self.assertTrue(enabled.enabled)
        matched = self.manager.match_skills("mera workout plan banao")
        self.assertEqual([s.skill_id for s in matched], ["gym_coach"])

        # Persists across reopening SkillManager
        reloaded = SkillManager(self.skills_dir, self.db, self.audit)
        self.assertTrue(reloaded.get_skill("gym_coach").enabled)

        reloaded.delete_skill("gym_coach")
        self.assertEqual(reloaded.list_skills(), [])

    def test_blocks_path_traversal_and_secrets(self) -> None:
        with self.assertRaises(SkillError):
            self.manager.save_skill(
                skill_id="../evil",
                name="Evil",
                description="bad",
                triggers=["test"],
                instructions="bad",
            )
        with self.assertRaises(SkillError):
            self.manager.save_skill(
                skill_id="leaky_skill",
                name="Leaky",
                description="has key",
                triggers=["key"],
                instructions="Use api_key=sk-1234567890abcdef",
            )

    def test_max_two_skills_and_chat_service_injection(self) -> None:
        for i in range(3):
            self.manager.save_skill(
                skill_id=f"sk_{i}",
                name=f"Skill {i}",
                description="desc",
                triggers=["alpha"],
                instructions=f"RULE_{i}",
                enable_immediately=True,
            )
        block, names = self.manager.format_for_prompt("tell me about alpha")
        self.assertEqual(len(names), 2)
        self.assertIn("RULE_0", block)
        self.assertIn("RULE_1", block)

        captured: list[dict[str, str]] = []

        def fake_sender(**kwargs):
            captured.extend(kwargs["messages"])
            return ChatResponse(text="ok", provider="test", model="test", mode="LOCAL")

        svc = ChatService(self.db, sender=fake_sender, skill_manager=self.manager)
        conv = svc.ensure_conversation(None)
        _, payload = svc.prepare_user_turn(conv.id, "alpha help")
        cfg = ProviderConfig("local", "Local", "http://127.0.0.1:11434/v1", "m", False)
        svc.complete_assistant_turn(conv.id, payload, cfg)
        self.assertIn("ACTIVE JARVIS SKILLS", captured[0]["content"])
        self.assertIn("RULE_0", captured[0]["content"])


if __name__ == "__main__":
    unittest.main()
