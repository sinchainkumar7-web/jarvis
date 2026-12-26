"""Automated unit tests for JARVIS Milestone 2 (no real credentials or internet needed)."""

from __future__ import annotations

import unittest

import httpx

from core.config import ProviderConfig
from core.provider_client import fetch_available_models, test_provider_connection
from security.secret_store import SecretStore, SecretStoreError, mask_key_preview


class _FakeVaultBackend:
    """In-memory test double for Windows Credential Manager."""

    def __init__(self) -> None:
        self._store: dict[tuple[str, str], str] = {}

    def get_password(self, service_name: str, username: str):
        return self._store.get((service_name, username))

    def set_password(self, service_name: str, username: str, password: str) -> None:
        self._store[(service_name, username)] = password

    def delete_password(self, service_name: str, username: str) -> None:
        self._store.pop((service_name, username), None)


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


class Milestone2Tests(unittest.TestCase):
    def test_mask_key_preview(self) -> None:
        self.assertEqual(mask_key_preview(""), "")
        self.assertEqual(mask_key_preview("short"), "••••••••")
        self.assertEqual(mask_key_preview("sk-or-v1-abcdef1234"), "sk-••••1234")

    def test_secret_store_crud_and_validation(self) -> None:
        backend = _FakeVaultBackend()
        store = SecretStore(backend=backend)

        self.assertFalse(store.has_api_key("openrouter"))
        masked = store.save_api_key("openrouter", "  sk-demo-key-9876  ")
        self.assertEqual(masked, "sk-••••9876")
        self.assertTrue(store.has_api_key("openrouter"))
        self.assertEqual(store.get_api_key("openrouter"), "sk-demo-key-9876")
        self.assertEqual(store.get_masked_preview("openrouter"), "sk-••••9876")

        # Separate providers stay isolated
        self.assertFalse(store.has_api_key("groq"))

        # Empty or invalid provider id rejected
        with self.assertRaises(SecretStoreError):
            store.save_api_key("openrouter", "   ")
        with self.assertRaises(SecretStoreError):
            store.save_api_key("bad/id", "sk-123456789")
        with self.assertRaises(SecretStoreError):
            store.save_api_key("openrouter", "sk-line1\nline2")

        # Delete returns True once, False afterwards
        self.assertTrue(store.delete_api_key("openrouter"))
        self.assertFalse(store.delete_api_key("openrouter"))
        self.assertIsNone(store.get_api_key("openrouter"))

    def test_connection_test_ok_and_errors(self) -> None:
        cfg = ProviderConfig(
            provider_id="openrouter",
            name="OpenRouter",
            base_url="https://openrouter.ai/api/v1",
            model="meta-llama/llama-3.2-3b-instruct:free",
            requires_api_key=True,
        )
        secret = "sk-secret-test-key-4321"

        # Missing key
        res_missing = test_provider_connection(cfg, api_key=None)
        self.assertFalse(res_missing.ok)
        self.assertEqual(res_missing.status, "AUTH_ERROR")

        # OK
        with _mock_client(
            lambda _r: httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
        ) as c_ok:
            res_ok = test_provider_connection(cfg, api_key=secret, http_client=c_ok)
        self.assertTrue(res_ok.ok)
        self.assertEqual(res_ok.status, "OK")
        self.assertIn("ONLINE", res_ok.summary)

        # 401 invalid key
        with _mock_client(lambda _r: httpx.Response(401, text="Unauthorized")) as c_401:
            res_401 = test_provider_connection(cfg, api_key=secret, http_client=c_401)
        self.assertEqual(res_401.status, "AUTH_ERROR")

        # 404 bad model
        with _mock_client(lambda _r: httpx.Response(404, text="Not found")) as c_404:
            res_404 = test_provider_connection(cfg, api_key=secret, http_client=c_404)
        self.assertEqual(res_404.status, "MODEL_NOT_FOUND")

        # 429 rate limit
        with _mock_client(lambda _r: httpx.Response(429, text="Rate limit")) as c_429:
            res_429 = test_provider_connection(cfg, api_key=secret, http_client=c_429)
        self.assertEqual(res_429.status, "RATE_LIMITED")

        # 400 error redacts API key
        with _mock_client(lambda _r: httpx.Response(400, text=f"bad {secret}")) as c_400:
            res_400 = test_provider_connection(cfg, api_key=secret, http_client=c_400)
        self.assertEqual(res_400.status, "ERROR")
        self.assertNotIn(secret, res_400.summary)
        self.assertIn("[REDACTED]", res_400.summary)

        # Connect error reported as OFFLINE
        def _offline(_req):
            raise httpx.ConnectError("no internet")

        with _mock_client(_offline) as c_off:
            res_off = test_provider_connection(cfg, api_key=secret, http_client=c_off)
        self.assertEqual(res_off.status, "OFFLINE")

    def test_fetch_available_models_sorts_free_and_strips_prefix(self) -> None:
        cfg = ProviderConfig(
            provider_id="gemini",
            name="Gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            model="gemini-2.5-flash",
            requires_api_key=True,
        )

        def handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "models/z-pro"},
                        {"id": "models/gemini-flash-latest"},
                        {"id": "meta/demo:free"},
                    ]
                },
            )

        with _mock_client(handler) as client:
            models = fetch_available_models(cfg, api_key="sk-demo", http_client=client)
        self.assertEqual(models[0], "meta/demo:free")
        self.assertEqual(models[1], "gemini-flash-latest")
        self.assertEqual(models[2], "z-pro")

    def test_gemini_native_uses_x_goog_api_key_header(self) -> None:
        cfg = ProviderConfig(
            provider_id="gemini",
            name="Gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            model="gemini-2.5-flash",
            requires_api_key=True,
        )

        def handler(req: httpx.Request) -> httpx.Response:
            self.assertEqual(req.headers.get("x-goog-api-key"), "AQ.fake-test-key")
            self.assertIsNone(req.headers.get("authorization"))
            self.assertIn(":generateContent", str(req.url))
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]},
            )

        with _mock_client(handler) as client:
            res = test_provider_connection(cfg, api_key="AQ.fake-test-key", http_client=client)
        self.assertTrue(res.ok)
        self.assertEqual(res.status, "OK")


if __name__ == "__main__":
    unittest.main()
