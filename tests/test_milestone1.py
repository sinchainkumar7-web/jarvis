"""Automated unit tests for JARVIS Milestone 1 (no internet required)."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

import httpx

from core.chat_service import ChatService, build_title_from_text
from core.config import ProviderConfig, detect_is_local
from core.database import Database
from core.provider_client import (
    ChatResponse,
    ProviderError,
    RequestCancelledError,
    send_chat,
    validate_base_url,
)


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


class Milestone1Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test_jarvis.db"
        self.db = Database(self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_detect_is_local(self) -> None:
        self.assertTrue(detect_is_local("http://127.0.0.1:11434/v1"))
        self.assertTrue(detect_is_local("http://localhost:8000/v1"))
        self.assertFalse(detect_is_local("https://openrouter.ai/api/v1"))
        self.assertFalse(detect_is_local("http://example.com/v1"))
        self.assertFalse(detect_is_local(""))

    def test_database_blocks_secret_settings(self) -> None:
        for key in ("api_key", "openai_api_key", "user_secret", "auth_token", "password"):
            with self.assertRaises(ValueError):
                self.db.set_setting(key, "should-not-save")
        # Non-secret settings still work cleanly
        self.db.set_setting("provider_id", "openrouter")
        self.assertEqual(self.db.get_setting("provider_id"), "openrouter")

    def test_conversation_and_message_crud(self) -> None:
        conv = self.db.create_conversation("Test Chat")
        self.db.add_message(conv.id, "user", "Namaste JARVIS")
        self.db.add_message(conv.id, "assistant", "Namaste!", provider="Mock", model="m1", mode="LOCAL")
        msgs = self.db.get_messages(conv.id)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[1].mode, "LOCAL")

        self.db.delete_conversation(conv.id)
        self.assertEqual(self.db.list_conversations(), [])
        self.assertEqual(self.db.get_messages(conv.id), [])

    def test_validate_url_blocks_remote_http_with_api_key(self) -> None:
        with self.assertRaises(ProviderError):
            validate_base_url("http://remote-server.example.com/v1", has_api_key=True)
        # Local HTTP is allowed
        self.assertEqual(
            validate_base_url("http://127.0.0.1:11434/v1/", has_api_key=False),
            "http://127.0.0.1:11434/v1",
        )

    def test_send_chat_success_and_mode_labeling(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode("utf-8"))
            self.assertEqual(body["model"], "demo-model")
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Hello bhai!"}}]},
            )

        cfg = ProviderConfig(
            provider_id="openrouter",
            name="OpenRouter",
            base_url="https://openrouter.ai/api/v1",
            model="demo-model",
            requires_api_key=True,
        )
        with _mock_client(handler) as client:
            res = send_chat(
                config=cfg,
                messages=[{"role": "user", "content": "hi"}],
                api_key="sk-test-secret-1234",
                http_client=client,
            )
        self.assertEqual(res.text, "Hello bhai!")
        self.assertEqual(res.mode, "ONLINE")

    def test_send_chat_missing_key_for_online_provider(self) -> None:
        cfg = ProviderConfig(
            provider_id="groq",
            name="Groq",
            base_url="https://api.groq.com/openai/v1",
            model="llama-3.1-8b-instant",
            requires_api_key=True,
        )
        with self.assertRaises(ProviderError) as ctx:
            send_chat(config=cfg, messages=[{"role": "user", "content": "hi"}], api_key=None)
        self.assertIn("API key", str(ctx.exception))

    def test_send_chat_rate_limit_and_key_redaction(self) -> None:
        secret = "sk-super-secret-value-999"

        def handler_429(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, text="Too many requests")

        def handler_400(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(400, text=f"bad key {secret}")

        cfg = ProviderConfig("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "m", True)
        with _mock_client(handler_429) as c429:
            with self.assertRaises(ProviderError) as ctx1:
                send_chat(cfg, [{"role": "user", "content": "hi"}], api_key=secret, http_client=c429)
            self.assertIn("429", str(ctx1.exception))

        with _mock_client(handler_400) as c400:
            with self.assertRaises(ProviderError) as ctx2:
                send_chat(cfg, [{"role": "user", "content": "hi"}], api_key=secret, http_client=c400)
            self.assertNotIn(secret, str(ctx2.exception))
            self.assertIn("[REDACTED]", str(ctx2.exception))

    def test_emergency_stop_prevents_saving_reply(self) -> None:
        stop_event = threading.Event()
        stop_event.set()

        def fake_sender(**_kwargs) -> ChatResponse:
            return ChatResponse(text="Should not save", provider="Mock", model="m", mode="LOCAL")

        service = ChatService(self.db, sender=fake_sender)
        conv = service.ensure_conversation(None)
        _user_msg, payload = service.prepare_user_turn(conv.id, "Test stop button behavior")
        cfg = ProviderConfig("ollama_local", "Ollama", "http://127.0.0.1:11434/v1", "m", False)

        with self.assertRaises(RequestCancelledError):
            service.complete_assistant_turn(conv.id, payload, cfg, stop_event=stop_event)

        msgs = self.db.get_messages(conv.id)
        self.assertEqual(len(msgs), 1)  # Only user message saved
        self.assertEqual(build_title_from_text("   Namaste   dost   "), "Namaste dost")


if __name__ == "__main__":
    unittest.main()
