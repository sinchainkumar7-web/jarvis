"""Unit tests for the optional local Ollama backend, hardware checks & readiness report."""

from __future__ import annotations

import json
import unittest

import httpx

from core.config import PRESET_BY_ID, ProviderConfig
from core.offline_manager import (
    OLLAMA_OPENAI_URL,
    OllamaStatus,
    build_pull_command,
    check_model_hardware_fit,
    detect_ollama_status,
    verify_offline_readiness,
)
from core.provider_client import send_chat


class LocalBackendTests(unittest.TestCase):
    def test_ollama_preset_requires_no_api_key_and_gemini_preserved(self) -> None:
        ollama = PRESET_BY_ID["ollama_local"]
        self.assertFalse(ollama.requires_api_key)
        self.assertEqual(ollama.base_url, OLLAMA_OPENAI_URL)
        self.assertEqual(ollama.default_model, "qwen2.5:0.5b")

        gemini = PRESET_BY_ID["gemini"]
        self.assertTrue(gemini.requires_api_key)
        self.assertEqual(gemini.default_model, "gemini-3.1-flash-lite")

    def test_detect_missing_runtime_and_empty_models_gracefully(self) -> None:
        def _fail(_req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused")

        with httpx.Client(transport=httpx.MockTransport(_fail)) as client:
            st = detect_ollama_status(http_client=client)
        self.assertFalse(st.server_running)
        self.assertEqual(st.models, [])
        rep = verify_offline_readiness(st, vosk_ready=True, tts_ready=True)
        self.assertFalse(rep.overall_full_offline_verified)

        def _empty(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"models": []})

        with httpx.Client(transport=httpx.MockTransport(_empty)) as client:
            st2 = detect_ollama_status(http_client=client)
        self.assertTrue(st2.server_running)
        self.assertEqual(st2.models, [])
        rep2 = verify_offline_readiness(st2, vosk_ready=True, tts_ready=True)
        self.assertFalse(rep2.overall_full_offline_verified)

    def test_local_inference_works_without_api_key(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            self.assertNotIn("authorization", {k.lower() for k in request.headers})
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "Local Namaste!"}}]},
            )

        cfg = ProviderConfig("ollama_local", "Ollama", OLLAMA_OPENAI_URL, "qwen2.5:0.5b", False)
        with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
            resp = send_chat(cfg, [{"role": "user", "content": "hi"}], api_key=None, http_client=client)
        self.assertEqual(resp.mode, "LOCAL")
        self.assertEqual(resp.text, "Local Namaste!")

    def test_hardware_fit_and_pull_command_validation(self) -> None:
        ok, _ = check_model_hardware_fit("qwen2.5:0.5b", free_ram_gb=2.2, free_disk_gb=420.0)
        self.assertTrue(ok)
        tight, msg = check_model_hardware_fit("qwen2.5:1.5b", free_ram_gb=1.1, free_disk_gb=420.0)
        self.assertFalse(tight)
        self.assertIn("tight", msg.lower())

        self.assertEqual(build_pull_command("qwen2.5:0.5b"), "ollama pull qwen2.5:0.5b")
        with self.assertRaises(ValueError):
            build_pull_command("qwen2.5:0.5b; rm -rf /")

    def test_full_offline_verified_only_when_every_component_ready(self) -> None:
        from core.offline_manager import LocalModelInfo

        ready_ollama = OllamaStatus(True, True, [LocalModelInfo("qwen2.5:0.5b", 390.0)], "OK")
        self.assertTrue(verify_offline_readiness(ready_ollama, vosk_ready=True, tts_ready=True).overall_full_offline_verified)
        self.assertFalse(verify_offline_readiness(ready_ollama, vosk_ready=False, tts_ready=True).overall_full_offline_verified)


if __name__ == "__main__":
    unittest.main()
