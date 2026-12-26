"""Offline mode manager & local Ollama runtime detector (Milestone 5).

HONESTY & PRIVACY GUARANTEES:
- Never pretends an online AI model is running offline.
- Never silently downloads gigabytes of models to C: drive.
- Recommends storing local models on D:\\ drive when available (C: stays lean).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from typing import Optional

import httpx

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
OLLAMA_OPENAI_URL = "http://127.0.0.1:11434/v1"
RECOMMENDED_MODELS_DIR = r"D:\JARVIS_Models\ollama"

# Tailored realistically to i3-4030U (2C/4T) + 8 GB RAM + no dedicated GPU.
RECOMMENDED_LOCAL_MODELS: tuple[tuple[str, str, str], ...] = (
    ("qwen2.5:0.5b", "~400 MB", "Fastest on i3 CPU / 8 GB RAM (basic Hinglish & English)"),
    ("qwen2.5:1.5b", "~1.0 GB", "Better quality, still usable when heavy apps are closed"),
    ("smollm2:360m", "~270 MB", "Ultra-light fallback for low free RAM"),
)


@dataclass(frozen=True)
class LocalModelSpec:
    name: str
    download_size: str
    min_free_ram_gb: float
    min_disk_gb: float
    notes: str


# Tailored realistically to i3-4030U (2C/4T) + 7.92 GB RAM + no dedicated GPU.
RECOMMENDED_MODEL_SPECS: tuple[LocalModelSpec, ...] = (
    LocalModelSpec("smollm2:360m", "~270 MB", 1.0, 0.8, "Ultra-light fallback when free RAM is tight"),
    LocalModelSpec("qwen2.5:0.5b", "~400 MB", 1.2, 1.0, "Fastest on i3 CPU / 8 GB RAM (basic Hinglish & English)"),
    LocalModelSpec("qwen2.5:1.5b", "~1.0 GB", 2.4, 2.0, "Better quality; close browser/heavy apps first"),
)

RECOMMENDED_LOCAL_MODELS: tuple[tuple[str, str, str], ...] = tuple(
    (s.name, s.download_size, s.notes) for s in RECOMMENDED_MODEL_SPECS
)


@dataclass(frozen=True)
class LocalModelInfo:
    name: str
    size_mb: float


@dataclass(frozen=True)
class OllamaStatus:
    cli_installed: bool
    server_running: bool
    models: list[LocalModelInfo]
    summary: str


@dataclass(frozen=True)
class OfflineReadinessReport:
    components: dict[str, bool]
    overall_full_offline_verified: bool
    summary: str


OFFLINE_CAPABILITIES: tuple[str, ...] = (
    "Local file listing & search (approved folders only)",
    "Offline extractive summarization (English / Hinglish / Hindi)",
    "Confirmed create, rename, move, organize, Recycle Bin & Undo",
    "Local SQLite chat history, memory & Security Audit Logs",
    "Built-in offline commands ('help', 'list files', 'search ...', 'summarize ...')",
    "Offline STT (Vosk en-in on D:) & TTS (Windows SAPI5)",
    "Local LLM chat (ONLY when Ollama/local server is running with a downloaded model)",
)

ONLINE_ONLY_FEATURES: tuple[str, ...] = (
    "OpenRouter / Groq / Google Gemini cloud AI models",
    "Camera Vision image analysis (Gemini multimodal API)",
    "Optional Web Search grounding (Gemini Google Search tool)",
    "Remote endpoint reachability & connection tests",
)


def check_model_hardware_fit(
    model_name: str,
    free_ram_gb: float,
    free_disk_gb: float,
) -> tuple[bool, str]:
    """Check whether a recommended local model fits comfortably in available RAM & disk."""
    spec = next((s for s in RECOMMENDED_MODEL_SPECS if s.name == model_name), None)
    if spec is None:
        return True, f"Custom model '{model_name}': verify RAM/disk requirements manually before downloading."
    issues: list[str] = []
    if free_ram_gb < spec.min_free_ram_gb:
        issues.append(f"free RAM {free_ram_gb:.1f} GB < recommended {spec.min_free_ram_gb:.1f} GB")
    if free_disk_gb < spec.min_disk_gb:
        issues.append(f"free disk {free_disk_gb:.1f} GB < required {spec.min_disk_gb:.1f} GB")
    if issues:
        return False, f"'{spec.name}' may be tight ({'; '.join(issues)}). Consider 'smollm2:360m' or free RAM."
    return True, f"'{spec.name}' ({spec.download_size}) fits current hardware ({free_ram_gb:.1f} GB RAM, {free_disk_gb:.1f} GB disk free)."


def build_pull_command(model_name: str) -> str:
    """Return the explicit user-run pull command (JARVIS NEVER downloads models silently!)."""
    clean = (model_name or "").strip()
    if not clean or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:-/" for ch in clean):
        raise ValueError("Invalid model name for pull command.")
    return f"ollama pull {clean}"


def verify_offline_readiness(
    ollama_status: OllamaStatus,
    *,
    vosk_ready: bool,
    tts_ready: bool,
    db_ready: bool = True,
) -> OfflineReadinessReport:
    """Honestly report per-component offline readiness — never fake 100% offline!"""
    comps = {
        "local_sqlite_db": bool(db_ready),
        "offline_stt_vosk": bool(vosk_ready),
        "offline_tts_sapi5": bool(tts_ready),
        "ollama_runtime_running": bool(ollama_status.server_running),
        "local_llm_model_downloaded": bool(ollama_status.models),
    }
    all_ready = all(comps.values())
    if all_ready:
        summary = "ALL core offline components verified (including local Ollama LLM)."
    else:
        missing = [k for k, v in comps.items() if not v]
        summary = (
            "Partial offline only — missing: " + ", ".join(missing) + ". "
            "Cloud AI remains optional until local model is installed & verified."
        )
    return OfflineReadinessReport(
        components=comps,
        overall_full_offline_verified=all_ready,
        summary=summary,
    )


def detect_ollama_status(
    base_url: str = OLLAMA_BASE_URL,
    timeout: float = 2.0,
    http_client: Optional[httpx.Client] = None,
) -> OllamaStatus:
    """Honestly inspect whether Ollama CLI is installed and local server is serving models."""
    cli_installed = shutil.which("ollama") is not None
    tags_url = f"{base_url.rstrip('/')}/api/tags"

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        resp = client.get(tags_url)
    except (httpx.ConnectError, httpx.TimeoutException, httpx.HTTPError):
        if cli_installed:
            summary = "Ollama installed hai, par local server abhi band hai ('ollama serve' chalayein)."
        else:
            summary = "Local AI server (Ollama) abhi install nahi hai. Built-in offline file tools phir bhi kaam karte hain!"
        return OllamaStatus(cli_installed=cli_installed, server_running=False, models=[], summary=summary)
    finally:
        if owns_client:
            client.close()

    if resp.status_code != 200:
        return OllamaStatus(
            cli_installed=cli_installed,
            server_running=True,
            models=[],
            summary=f"Local server mila (HTTP {resp.status_code}), par model list nahi mili.",
        )

    models: list[LocalModelInfo] = []
    try:
        data = resp.json()
        for item in data.get("models") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            size_bytes = float(item.get("size") or 0.0)
            models.append(LocalModelInfo(name=name, size_mb=round(size_bytes / (1024 * 1024), 1)))
    except (ValueError, TypeError):
        pass

    if models:
        summary = f"Local Ollama chal raha hai — {len(models)} offline model(s) ready!"
    else:
        summary = "Ollama chal raha hai, par koi local model download nahi hai (D: drive setup commands dekhein)."

    return OllamaStatus(
        cli_installed=cli_installed,
        server_running=True,
        models=models,
        summary=summary,
    )


def get_d_drive_setup_instructions() -> str:
    """Return copy-ready beginner-friendly PowerShell steps keeping C: drive lean."""
    return (
        "1) D: drive par models folder set karein (taaki C: full na ho):\n"
        f'   setx OLLAMA_MODELS "{RECOMMENDED_MODELS_DIR}"\n\n'
        "2) Ollama install karein (free & open-source, winget se):\n"
        "   winget install Ollama.Ollama\n\n"
        "3) Naya PowerShell kholkar chhota model download karein (i3 / 8GB RAM friendly):\n"
        "   ollama pull qwen2.5:0.5b   # ~400 MB (fastest)\n"
        "   # OR\n"
        "   ollama pull qwen2.5:1.5b   # ~1.0 GB (smarter, apps band rakhkar use karein)\n\n"
        "4) Phir JARVIS me 'Refresh Local Models' dabayein aur model select karein!"
    )
