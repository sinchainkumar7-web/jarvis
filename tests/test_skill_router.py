"""Unit tests for the reusable SkillRouter (valid, invalid, ambiguous, dry-run, permissions)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.chat_service import ChatService
from core.config import ProviderConfig
from core.database import Database
from core.file_manager import ReadOnlyFileManager
from core.memory import MemoryStore
from core.provider_client import ChatResponse
from core.skill_router import (
    ActionSpec,
    ParamSpec,
    SkillRouter,
    SkillRouterError,
    build_default_skill_router,
)
from security.audit_log import AuditLogger
from security.file_guard import FileGuard


def _mock_llm(payload_obj: dict):
    def _sender(**_kwargs):
        return ChatResponse(
            text=json.dumps(payload_obj),
            provider="mock",
            model="mock-llm",
            mode="ONLINE",
        )

    return _sender


class SkillRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = Database(self.root / "jarvis.db")
        self.audit = AuditLogger(self.db.db_path)
        self.guard = FileGuard(self.db)
        self.files = ReadOnlyFileManager(self.guard, self.audit)
        self.memory = MemoryStore(self.db.db_path)
        self.cfg = ProviderConfig("gemini", "Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.1-flash-lite", True)

        self.calls: list[tuple[str, dict]] = []
        self.router = SkillRouter(db_path=self.db.db_path)
        self.router.register(
            ActionSpec(
                action_id="files.search",
                skill_id="files",
                description="Search approved files",
                params=(
                    ParamSpec("query", "str", required=True),
                    ParamSpec("limit", "int", required=False),
                ),
                permission="SAFE_READ",
                handler=lambda **kw: (self.calls.append(("files.search", kw)) or f"found:{kw['query']}"),
            )
        )
        self.router.register(
            ActionSpec(
                action_id="app.open",
                skill_id="apps",
                description="Open allowlisted app",
                params=(ParamSpec("app_name", "str", required=True, choices=("notepad", "calc")),),
                permission="CONFIRM",
                handler=lambda **kw: (self.calls.append(("app.open", kw)) or f"opened:{kw['app_name']}"),
            )
        )
        self.router.register(
            ActionSpec(
                action_id="vault.unlock",
                skill_id="security",
                description="Unlock private admin vault",
                permission="PIN_REQUIRED",
                handler=lambda: (self.calls.append(("vault.unlock", {})) or "unlocked"),
            )
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_different_phrases_map_to_same_action_via_provider(self) -> None:
        llm = _mock_llm({"status": "matched", "action_id": "files.search", "params": {"query": "invoice", "limit": 5}})
        for phrase in ("invoice dhoondho", "can you find my invoice file", "mere invoice search karo"):
            decision = self.router.route(phrase, config=self.cfg, api_key="dummy", llm_sender=llm)
            self.assertEqual(decision.status, "matched")
            self.assertEqual(decision.action_id, "files.search")
            self.assertEqual(decision.source, "llm")
            res = self.router.execute(decision, audit=self.audit)
            self.assertTrue(res.ok)
            self.assertEqual(res.status, "executed")
            self.assertEqual(res.message, "found:invoice")
        self.assertEqual(len(self.calls), 3)

    def test_dry_run_previews_without_executing(self) -> None:
        llm = _mock_llm({"status": "matched", "action_id": "app.open", "params": {"app_name": "notepad"}})
        decision = self.router.route("notepad kholo", config=self.cfg, llm_sender=llm)
        preview = self.router.execute(decision, dry_run=True, audit=self.audit)
        self.assertTrue(preview.ok)
        self.assertEqual(preview.status, "dry_run")
        self.assertTrue(preview.dry_run)
        self.assertIn("app.open", preview.message)
        self.assertEqual(len(self.calls), 0)

    def test_invalid_params_bool_as_int_and_unknown_arg_rejected(self) -> None:
        # Missing required param
        d1 = self.router.route("find", config=self.cfg, llm_sender=_mock_llm({"status": "matched", "action_id": "files.search", "params": {}}))
        self.assertEqual(d1.status, "invalid_args")

        # Bool passed for int param MUST be rejected
        d2 = self.router.route("find", config=self.cfg, llm_sender=_mock_llm({"status": "matched", "action_id": "files.search", "params": {"query": "a", "limit": True}}))
        self.assertEqual(d2.status, "invalid_args")

        # Unknown extra param rejected
        d3 = self.router.route("find", config=self.cfg, llm_sender=_mock_llm({"status": "matched", "action_id": "files.search", "params": {"query": "a", "shell": "whoami"}}))
        self.assertEqual(d3.status, "invalid_args")

        # Invalid choice rejected
        d4 = self.router.route("open cmd", config=self.cfg, llm_sender=_mock_llm({"status": "matched", "action_id": "app.open", "params": {"app_name": "cmd"}}))
        self.assertEqual(d4.status, "invalid_args")
        self.assertEqual(len(self.calls), 0)

    def test_unsupported_and_ambiguous_rejected_honestly(self) -> None:
        d_unsup = self.router.route(
            "shutdown my laptop",
            config=self.cfg,
            llm_sender=_mock_llm({"status": "matched", "action_id": "system.shutdown", "params": {}}),
        )
        self.assertEqual(d_unsup.status, "unsupported")
        r_unsup = self.router.execute(d_unsup)
        self.assertFalse(r_unsup.ok)
        self.assertEqual(r_unsup.status, "unsupported")

        d_amb = self.router.route(
            "do something",
            config=self.cfg,
            llm_sender=_mock_llm({"status": "ambiguous", "candidates": ["files.search", "app.open"], "reason": "Unclear"}),
        )
        self.assertEqual(d_amb.status, "ambiguous")
        self.assertEqual(d_amb.candidates, ("files.search", "app.open"))
        r_amb = self.router.execute(d_amb)
        self.assertFalse(r_amb.ok)
        self.assertEqual(r_amb.status, "ambiguous")

    def test_permissions_enforced_before_execution(self) -> None:
        d_confirm = self.router.route("open notepad", config=self.cfg, llm_sender=_mock_llm({"status": "matched", "action_id": "app.open", "params": {"app_name": "notepad"}}))
        blocked = self.router.execute(d_confirm, confirmed=False, audit=self.audit)
        self.assertFalse(blocked.ok)
        self.assertEqual(blocked.status, "permission_required")
        self.assertEqual(len(self.calls), 0)

        allowed = self.router.execute(d_confirm, confirmed=True, audit=self.audit)
        self.assertTrue(allowed.ok)
        self.assertEqual(allowed.status, "executed")

        d_pin = self.router.route("mere info do", config=self.cfg, llm_sender=_mock_llm({"status": "matched", "action_id": "vault.unlock", "params": {}}))
        self.assertFalse(self.router.execute(d_pin, confirmed=True, pin_verified=False).ok)
        self.assertTrue(self.router.execute(d_pin, confirmed=True, pin_verified=True).ok)

    def test_malformed_llm_json_handled_safely(self) -> None:
        def _bad_llm(**_kwargs):
            return ChatResponse(text="not json at all!!!", provider="mock", model="m", mode="ONLINE")

        d = self.router.route("random", config=self.cfg, llm_sender=_bad_llm)
        self.assertEqual(d.status, "error")

    def test_local_aliases_persist_offline_and_integrate_with_chat_service(self) -> None:
        default_router = build_default_skill_router(self.db, self.files, self.audit, self.memory)
        default_router.add_alias("samay batao", "system.get_time")
        with self.assertRaises(SkillRouterError):
            default_router.add_alias("bad", "shell.exec")

        reloaded = build_default_skill_router(self.db, self.files, self.audit, self.memory)
        self.assertEqual([a.phrase for a in reloaded.list_aliases()], ["samay batao"])

        svc = ChatService(self.db, skill_router=reloaded)
        conv = svc.ensure_conversation(None)
        _, payload = svc.prepare_user_turn(conv.id, "samay batao")
        msg = svc.complete_assistant_turn(conv.id, payload, self.cfg, offline_mode=True)
        self.assertEqual(msg.provider, "Skill Router (Alias)")
        self.assertEqual(msg.model, "system.get_time")
        self.assertIn("Abhi time hai", msg.content)

        # Dry-run via ChatService helper
        dry = svc.route_and_run_action("samay batao", offline_mode=True, dry_run=True)
        self.assertIsNotNone(dry)
        self.assertTrue(dry.dry_run)
        self.assertEqual(dry.status, "dry_run")

        self.assertTrue(reloaded.remove_alias("samay batao"))
        self.assertEqual(reloaded.list_aliases(), [])


if __name__ == "__main__":
    unittest.main()
