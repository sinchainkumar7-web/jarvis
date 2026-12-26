"""Provider configuration helpers for JARVIS.

IMPORTANT SECURITY RULE:
No API keys, tokens, or passwords are ever stored in this module,
in SQLite settings, or in source code. Milestone 2 adds secure
storage via Windows Credential Manager (keyring).
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True)
class ProviderPreset:
    provider_id: str
    name: str
    base_url: str
    default_model: str
    requires_api_key: bool
    notes: str


@dataclass
class ProviderConfig:
    provider_id: str
    name: str
    base_url: str
    model: str
    requires_api_key: bool = True

    @property
    def is_local(self) -> bool:
        return detect_is_local(self.base_url)

    @property
    def mode_label(self) -> str:
        return "LOCAL" if self.is_local else "ONLINE"


PRESET_PROVIDERS: tuple[ProviderPreset, ...] = (
    ProviderPreset(
        provider_id="openrouter",
        name="OpenRouter (Free Models)",
        base_url="https://openrouter.ai/api/v1",
        default_model="liquid/lfm-3-1.7b:free",
        requires_api_key=True,
        notes="Free account key needed (saved securely in Windows Credential Manager).",
    ),
    ProviderPreset(
        provider_id="groq",
        name="Groq (Free Tier)",
        base_url="https://api.groq.com/openai/v1",
        default_model="llama-3.1-8b-instant",
        requires_api_key=True,
        notes="Fast free-tier API key needed.",
    ),
    ProviderPreset(
        provider_id="gemini",
        name="Google Gemini (Native Fast)",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_model="gemini-3.1-flash-lite",
        requires_api_key=True,
        notes="Google AI Studio free-tier key needed. Click 'Fetch Models' for exact active model IDs.",
    ),
    ProviderPreset(
        provider_id="ollama_local",
        name="Ollama (Local Offline — No API Key)",
        base_url="http://127.0.0.1:11434/v1",
        default_model="qwen2.5:0.5b",
        requires_api_key=False,
        notes="Zero API key needed. Store models on D:\\JARVIS_Models\\ollama (~400 MB for qwen2.5:0.5b).",
    ),
    ProviderPreset(
        provider_id="custom",
        name="Custom OpenAI-Compatible",
        base_url="",
        default_model="",
        requires_api_key=True,
        notes="Works with FreeLLMAPI, LM Studio, or any /chat/completions endpoint.",
    ),
)

PRESET_BY_ID: dict[str, ProviderPreset] = {p.provider_id: p for p in PRESET_PROVIDERS}


def detect_is_local(base_url: str) -> bool:
    """Return True only when base_url explicitly points to localhost/loopback."""
    cleaned = (base_url or "").strip()
    if not cleaned:
        return False
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    return parsed.scheme in {"http", "https"} and host in LOCAL_HOSTS


def get_default_provider_config() -> ProviderConfig:
    preset = PRESET_BY_ID["openrouter"]
    return ProviderConfig(
        provider_id=preset.provider_id,
        name=preset.name,
        base_url=preset.base_url,
        model=preset.default_model,
        requires_api_key=preset.requires_api_key,
    )
