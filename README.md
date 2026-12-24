# J.A.R.V.I.S. v1.0 — Secure Personal AI Assistant (₹0 Setup)

Windows par chalne wala modular, privacy-first, ₹0 personal AI assistant — simple Hinglish me ready-to-use guide.

> **Tested Environment:** Windows 10 Pro (Build 19045, 64-bit) · Intel Core i3-4030U · 8 GB RAM · Python `3.10.11` · `D:\` drive used for heavy voice/AI models.

---

## Quick Start (Double-Click!)

1. **`Launch_JARVIS.bat`** par double-click karein (bina console window ke launch hota hai).
2. Ya PowerShell me:
   ```powershell
   .\.venv\Scripts\python.exe main.py
   ```
3. Health check chalane ke liye:
   ```powershell
   .\.venv\Scripts\python.exe verify_health.py
   ```
4. Automated tests chalane ke liye (36 tests):
   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s tests -v
   ```

---

## Features (All 10 Milestones Complete)

| Feature | Kaise Use Karein | Offline / Online |
|---|---|---|
| **Holographic Dark Chat** | Clean pure-black UI + rotating **`JARVIS`** HUD ring + typing dots | Online AI / Offline Tools |
| **Secure API Key Vault** | Top bar **`⚙ Settings`** → key daalein → **`Save Key`** (Windows Credential Manager) | Local OS Vault |
| **Files & Confirmed Actions** | Sidebar **`Files & Actions`** → **`+ Approve Folder`** → Search, Preview, Offline Summarize, Create, Rename, Move, Organize, Recycle Bin (`send2trash`), Undo | **100% Offline** |
| **Offline Mode Toggle** | Top bar **`Offline Mode`** ON = **hard network block (`0 bytes uploaded`)** + built-in commands (`madad`, `status`, `list files`, `search <word>`, `summarize <file>`) | **100% Offline** |
| **Voice Command Center** | Composer bar **`Speak`** → full-screen AI Core Sphere + live waveform! Voice aate rehne tak chalta hai; **30 sec silence par auto Chat** par wapas aata hai | **100% Offline** (Vosk `D:` + SAPI5) |
| **2D Fictional Talking Avatar** | Bolte waqt auto-appear (Chat strip & Voice HUD **`2D Avatar`** toggle), hideable anytime | **100% Offline** |
| **Security & Auth** | Sidebar **`Security Logs`** → Windows Hello status, salted **`scrypt` PIN** (high-risk action lock), Camera **OFF** by default, **`Run Security Review`**, Audit Log | **100% Offline** |
| **Sandboxed Plugins** | Sidebar **`Extensions`** → default `DISABLED`, source/permission viewer, subprocess isolation (`5s` timeout, scrubbed env). Built-in: **`Quick Math & Unit Converter`** | **100% Offline** |

---

## Folder Structure

```text
AI/
├── Launch_JARVIS.bat        # Double-click launcher
├── main.py                  # Entry point
├── verify_health.py         # Safe health diagnostics
├── requirements.txt         # Free open-source dependencies
├── README.md                # This guide
├── RECOVERY.md              # Backup, PIN reset & troubleshooting
├── core/                    # Chat, SQLite, provider client, files, offline, voice, lip-sync, plugins
├── security/                # Windows Credential Manager, FileGuard, AuditLogger, AuthManager
├── ui/                      # Pure-black QSS theme, HUD widgets, Voice HUD, 2D Avatar, panels
├── plugins/quick_math/      # Safe offline AST demo plugin (0 permissions)
├── data/                    # Private local SQLite DB (ignored by .gitignore)
└── tests/                   # 36 automated unit tests (M1–M9)
```

---

## Free AI Models & Storage Tips (₹0)

- **Online Free Models (OpenRouter):**
  - Default live model: **`google/gemma-4-26b-a4b-it:free`**
  - Backups (agar 404/429 aaye): `google/gemma-4-31b-it:free`, `nvidia/nemotron-3.5-lightning:free`, `liquid/lfm-3-1.7b:free`
- **Offline Speech Model (already installed on D:):**
  - `D:\JARVIS_Models\vosk\vosk-model-small-en-in-0.4` (~36 MB Indian English / Hinglish)
- **Optional Local LLM (Ollama on D: drive):**
  ```powershell
  setx OLLAMA_MODELS "D:\JARVIS_Models\ollama"
  winget install Ollama.Ollama
  # Naye PowerShell me:
  ollama pull qwen2.5:0.5b
  ```
  Phir JARVIS me **`⚙ Settings` → `Offline AI Setup (D:)`** dabayein!

---

## Security Rules Summary
- **No plaintext API keys** in code, SQLite, `.env`, or logs (stored ONLY in Windows Credential Manager).
- **Windows system dirs, drive roots (`C:\`, `D:\`), browser profiles, `.ssh`, `.env`, keys** are strictly blocked.
- **No overwrite without blocking** & deletions go to **Windows Recycle Bin** (`send2trash`).
- **No hidden mic or camera recording** (Camera OFF by default; Push-to-Talk only).
- **File contents are treated as UNTRUSTED DATA** — never executed automatically.
- **Plugins** run in a separate subprocess with scrubbed env & 5s timeout (review source before enabling!).
