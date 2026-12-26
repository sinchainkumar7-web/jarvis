"""One-command health check for JARVIS v1.0 (never prints or leaks secrets)."""

from __future__ import annotations

import importlib
import shutil
import sqlite3
import sys
from pathlib import Path

from core.offline_manager import detect_ollama_status
from core.voice_service import RECOMMENDED_VOSK_DIR, discover_vosk_models
from security.auth_manager import check_windows_hello_availability
from security.secret_store import SecretStore, SecretStoreError

REQUIRED_PACKAGES = (
    "PySide6",
    "httpx",
    "keyring",
    "send2trash",
    "pyttsx3",
    "sounddevice",
    "vosk",
    "pypdf",
)


def main() -> int:
    print("=== JARVIS v1.0 HEALTH CHECK ===")
    print(f"Python: {sys.version.split()[0]} ({sys.executable})")
    failures = 0

    # 1. Required packages
    for pkg in REQUIRED_PACKAGES:
        try:
            importlib.import_module(pkg)
            print(f"[PASS] Package '{pkg}' OK")
        except ImportError:
            print(f"[FAIL] Package '{pkg}' MISSING")
            failures += 1

    # 2. Disk space
    for drive in ("C:\\", "D:\\"):
        if Path(drive).exists():
            free_gb = shutil.disk_usage(drive).free / (1024 ** 3)
            print(f"[INFO] Disk {drive} Free: {free_gb:.2f} GB")

    # 3. Windows Credential Manager
    try:
        store = SecretStore()
        print(f"[PASS] Secret Vault: {store.backend_name()}")
    except SecretStoreError as exc:
        print(f"[FAIL] Secret Vault: {exc}")
        failures += 1

    # 4. SQLite DB integrity
    db_path = Path(__file__).resolve().parent / "data" / "jarvis.db"
    if db_path.exists():
        try:
            with sqlite3.connect(str(db_path)) as conn:
                res = conn.execute("PRAGMA integrity_check;").fetchone()
            ok = bool(res and res[0] == "ok")
            print(f"[{'PASS' if ok else 'FAIL'}] SQLite DB integrity ({db_path.name}): {res[0] if res else 'unknown'}")
            if not ok:
                failures += 1
        except sqlite3.Error as exc:
            print(f"[FAIL] SQLite DB error: {exc.__class__.__name__}")
            failures += 1
    else:
        print("[INFO] SQLite DB not created yet (created on first launch).")

    # 5. Offline voice models
    vosk_models = discover_vosk_models(RECOMMENDED_VOSK_DIR)
    if vosk_models:
        print(f"[PASS] Offline Vosk STT model(s): {[m.name for m in vosk_models]}")
    else:
        print(f"[WARN] No Vosk model found in {RECOMMENDED_VOSK_DIR}")

    # 6. Local TTS voices & mic
    try:
        import pyttsx3

        voices = pyttsx3.init().getProperty("voices") or []
        print(f"[PASS] Windows SAPI5 TTS voices: {len(voices)}")
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] SAPI5 TTS check failed: {exc.__class__.__name__}")

    # 7. Ollama local LLM (optional)
    ollama = detect_ollama_status()
    print(f"[INFO] Local Ollama: {ollama.summary}")

    # 8. Windows Hello
    print(f"[INFO] Windows Hello: {check_windows_hello_availability()}")

    print("=== SUMMARY ===")
    if failures == 0:
        print("RESULT: ALL CORE CHECKS PASSED")
        return 0
    print(f"RESULT: {failures} ISSUE(S) FOUND")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
