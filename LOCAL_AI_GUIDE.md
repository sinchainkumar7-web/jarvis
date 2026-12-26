# JARVIS Local AI Backend Guide (Optional Ollama — Zero API Key)

JARVIS supports **both** cloud AI providers (default: **Google Gemini `gemini-3.1-flash-lite`**) **and** an optional **local offline AI runtime (Ollama)** at `http://127.0.0.1:11434/v1` — **with zero API key required** for local inference.

> **Important:** JARVIS **never** downloads large models automatically. You choose if and when to install Ollama and download a model.

---

## Current Laptop Hardware (Verified)
- **RAM:** 7.92 GB total (~2.2 GB typically free while apps are open)
- **CPU / GPU:** Intel Core i3-4030U (2C/4T), integrated Intel HD Graphics (CPU inference only)
- **Free Disk:** `C:\` ~21.5 GB free, **`D:\` ~424.1 GB free** (always store models on `D:\`!)
- **Ollama Status:** Not installed yet

---

## Recommended Local Models

| Model | Download Size | Min Free RAM | Min Free Disk | Notes |
|---|---:|---:|---:|---|
| `smollm2:360m` | ~270 MB | 1.0 GB | 0.8 GB | Ultra-light fallback when free RAM is low |
| **`qwen2.5:0.5b`** | **~400 MB** | **1.2 GB** | **1.0 GB** | **Recommended default** — fastest on i3 CPU |
| `qwen2.5:1.5b` | ~1.0 GB | 2.4 GB | 2.0 GB | Better quality; close browser/heavy apps first |

*(Do NOT download 7B/8B+ models on this laptop — they will run out of RAM or freeze.)*

---

## Manual Setup Steps (D: Drive, ₹0)

1. Point Ollama's model cache to `D:\` so `C:\` stays lean:
   ```powershell
   setx OLLAMA_MODELS "D:\JARVIS_Models\ollama"
   ```
2. Install Ollama (free & open-source):
   ```powershell
   winget install Ollama.Ollama
   ```
3. Close and reopen PowerShell, then pull one small model explicitly:
   ```powershell
   ollama pull qwen2.5:0.5b
   ```
4. In **JARVIS**:
   - Say or type **`mere information do`** and enter your PIN.
   - Click **`⚙ Settings`** → **`Offline AI Setup (D:)`** to check readiness.
   - Select **`Ollama (Local Offline — No API Key)`** → **`Save Settings`** → **`Test Connection`**.
   - Notice: the API key field automatically disables because **no key is needed**.

---

## Offline vs Cloud-Optional Features (Honest Matrix)

| Feature | Works Offline? | Notes |
|---|---|---|
| SQLite Chat History, Memory, Feedback, Audit Logs | **Yes** | Verified locally |
| File Search, Preview, Extractive Summary, Safe Ops, Undo | **Yes** | Approved folders only |
| Offline Voice Input (`vosk-model-small-en-in-0.4` on `D:`) | **Yes** | Installed & verified |
| Offline Speech Output (Windows SAPI5 `pyttsx3`) | **Yes** | Built into Windows |
| Local LLM Chat | **Only after Ollama + model installed** | Currently **NOT READY** |
| Gemini / OpenRouter / Groq Cloud AI | **No (Cloud-optional)** | Requires internet + API key |
| Camera Vision Analysis (`Ask JARVIS (Snap)`) | **No (Cloud-optional)** | Uses Gemini multimodal API |
| Web Search Grounding | **No (Cloud-optional)** | Uses Gemini Google Search tool |
