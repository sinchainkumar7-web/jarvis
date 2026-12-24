"""Standalone Gemini connection test (reads GEMINI_API_KEY from env or Credential Manager).

NEVER prints, logs, or saves your real API key.
Usage:
  .\\.venv\\Scripts\\python.exe test_gemini_cli.py
"""

from __future__ import annotations

import os
import sys

from core.config import PRESET_BY_ID, ProviderConfig
from core.provider_client import fetch_available_models, test_provider_connection
from security.secret_store import SecretStore, SecretStoreError


def _load_key() -> tuple[str | None, str]:
    env_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if env_key:
        return env_key, "ENV:GEMINI_API_KEY"
    try:
        saved = SecretStore().get_api_key("gemini")
        if saved:
            return saved, "Windows Credential Manager"
    except SecretStoreError:
        pass
    return None, "NONE"


def main() -> int:
    key, source = _load_key()
    print(f"Key source: {source}")
    if not key:
        print("[ERROR] GEMINI_API_KEY not found in environment or Windows Credential Manager.")
        print("Fix: Set GEMINI_API_KEY in PowerShell OR save it inside JARVIS -> Settings -> Save Key.")
        return 1

    preset = PRESET_BY_ID["gemini"]
    model = (os.environ.get("GEMINI_MODEL") or preset.default_model).strip()
    cfg = ProviderConfig(
        provider_id="gemini",
        name=preset.name,
        base_url=preset.base_url,
        model=model,
        requires_api_key=True,
    )

    print(f"Testing Gemini model '{model}' via native x-goog-api-key...")
    res = test_provider_connection(cfg, api_key=key, timeout=15.0)
    print(f"Status: {res.status} | OK: {res.ok} | Latency: {res.latency_ms} ms")
    print(f"Summary: {res.summary}")

    if not res.ok and res.status == "MODEL_NOT_FOUND":
        try:
            models = fetch_available_models(cfg, api_key=key, timeout=10.0)
            print("Available chat models for this key:", ", ".join(models[:10]))
        except Exception as exc:  # noqa: BLE001
            print(f"Could not list models: {exc}")

    return 0 if res.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
