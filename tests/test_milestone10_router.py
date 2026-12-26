"""Automated tests for smart Auto Online/Offline Router & offline chat fallback."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.auto_router import try_offline_quick_reply
from core.chat_service import ChatService
from core.config import ProviderConfig
from core.database import Database
from core.provider_client import ChatResponse


class AutoRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self._tmp.name) / "router.db")
        self.online_cfg = ProviderConfig(
            provider_id="gemini",
            name="Gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            model="gemini-2.5-flash",
            requires_api_key=True,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_quick_offline_math_time_greeting(self) -> None:
        calc = try_offline_quick_reply("25 * 4 + 12")
        self.assertIsNotNone(calc)
        self.assertIn("112", calc.text)

        t_res = try_offline_quick_reply("time kya hua")
        self.assertIsNotNone(t_res)
        self.assertIn("LOCAL CLOCK", t_res.text)

        g_res = try_offline_quick_reply("Namaste JARVIS")
        self.assertIsNotNone(g_res)
        self.assertIn("OFFLINE", g_res.text)

    def test_auto_route_keeps_math_local_even_when_online(self) -> None:
        called_online = False

        def sender(**_kwargs):
            nonlocal called_online
            called_online = True
            return ChatResponse("cloud", "Gemini", "m", "ONLINE")

        service = ChatService(self.db, sender=sender)
        conv = service.ensure_conversation(None)
        _u, payload = service.prepare_user_turn(conv.id, "15 * 6")
        msg = service.complete_assistant_turn(
            conv.id,
            payload,
            self.online_cfg,
            auto_route=True,
            internet_check=lambda: True,
            ollama_model_finder=lambda: None,
        )
        self.assertFalse(called_online)
        self.assertEqual(msg.mode, "LOCAL")
        self.assertIn("90", msg.content)

    def test_auto_route_uses_ollama_when_internet_down(self) -> None:
        seen_urls: list[str] = []

        def sender(config, **_kwargs):
            seen_urls.append(config.base_url)
            return ChatResponse("Local reply!", config.name, config.model, "LOCAL")

        service = ChatService(self.db, sender=sender)
        conv = service.ensure_conversation(None)
        _u, payload = service.prepare_user_turn(conv.id, "mujhe ek joke sunao")
        msg = service.complete_assistant_turn(
            conv.id,
            payload,
            self.online_cfg,
            auto_route=True,
            internet_check=lambda: False,
            ollama_model_finder=lambda: "qwen2.5:0.5b",
        )
        self.assertEqual(msg.mode, "LOCAL")
        self.assertEqual(msg.model, "qwen2.5:0.5b")
        self.assertIn("127.0.0.1", seen_urls[0])

    def test_auto_route_honest_fallback_when_no_internet_and_no_ollama(self) -> None:
        service = ChatService(self.db, sender=lambda **_k: (_ for _ in ()).throw(AssertionError("no cloud!")))
        conv = service.ensure_conversation(None)
        _u, payload = service.prepare_user_turn(conv.id, "explain quantum physics")
        msg = service.complete_assistant_turn(
            conv.id,
            payload,
            self.online_cfg,
            auto_route=True,
            internet_check=lambda: False,
            ollama_model_finder=lambda: None,
        )
        self.assertEqual(msg.mode, "LOCAL")
        self.assertIn("Internet unavailable", msg.content)


if __name__ == "__main__":
    unittest.main()
