"""Optional Google Search grounding via native Gemini API (Stage 6).

SECURITY & PRIVACY RULES:
- Strictly OPTIONAL (OFF by default) and BLOCKED when Offline Mode is ON.
- Clearly labels web-derived answers separately from local documents & memory.
- Displays source URLs from Gemini groundingMetadata whenever returned.
- Treats ALL web content as UNTRUSTED DATA (never executed, never auto-saved to memory).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import httpx

from core.provider_client import ProviderError, _extract_gemini_text
from security.error_logger import log_safe_error, redact_secrets


@dataclass(frozen=True)
class WebSource:
    title: str
    url: str


@dataclass(frozen=True)
class GroundedWebResult:
    answer_text: str
    sources: list[WebSource]
    model: str

    def format_display(self) -> str:
        lines = [
            f"[WEB SEARCH — {self.model} | UNTRUSTED EXTERNAL DATA]",
            self.answer_text,
        ]
        if self.sources:
            lines.append("")
            lines.append("Sources:")
            for src in self.sources[:8]:
                title = src.title or src.url
                lines.append(f"• {title}: {src.url}")
        else:
            lines.append("")
            lines.append("(No explicit grounding URLs returned by provider.)")
        lines.append("")
        lines.append("Note: Web content is NOT saved to permanent memory automatically.")
        return "\n".join(lines)


def search_with_gemini_grounding(
    query: str,
    api_key: Optional[str],
    model: str = "gemini-3.1-flash-lite",
    offline_mode: bool = False,
    timeout: float = 20.0,
    http_client: Optional[httpx.Client] = None,
) -> GroundedWebResult:
    """Run a grounded web query through Gemini native Google Search tool."""
    if offline_mode:
        raise ProviderError("Offline Mode ON hai — Web Search blocked hai.")

    clean_q = (query or "").strip()
    if not clean_q:
        raise ProviderError("Search query khaali hai.")

    clean_key = (api_key or "").strip()
    if not clean_key:
        raise ProviderError(
            "Web Search grounding ke liye Google Gemini API key zaroori hai "
            "('⚙ Settings' me Gemini select karke key save karein)."
        )

    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": clean_key,
    }
    payload = {
        "contents": [{"role": "user", "parts": [{"text": clean_q}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 512},
    }

    owns_client = http_client is None
    client = http_client or httpx.Client(
        timeout=httpx.Timeout(connect=5.0, read=timeout, write=8.0, pool=3.0),
        follow_redirects=False,
    )
    try:
        resp = client.post(endpoint, headers=headers, json=payload)
    except httpx.ConnectError as exc:
        raise ProviderError("Internet connected nahi hai — Web Search fail hua.") from exc
    except httpx.TimeoutException as exc:
        raise ProviderError("Web Search request timeout ho gaya.") from exc
    except httpx.HTTPError as exc:
        safe = redact_secrets(str(exc), extra_secret=clean_key)
        log_safe_error("web_search", safe, clean_key)
        raise ProviderError(f"Web Search network error: {safe}") from exc
    finally:
        if owns_client:
            client.close()

    if resp.status_code in {401, 403}:
        raise ProviderError(f"Gemini API key unauthorized (HTTP {resp.status_code}).")
    if resp.status_code == 429:
        raise ProviderError("Web Search rate/quota limit hit (HTTP 429).")
    if resp.status_code >= 400:
        detail = redact_secrets(resp.text, extra_secret=clean_key)[:300]
        log_safe_error("web_search", f"HTTP {resp.status_code}: {detail}", clean_key)
        raise ProviderError(f"Web Search unsupported ya error (HTTP {resp.status_code}): {detail}")

    try:
        data = resp.json()
    except ValueError as exc:
        raise ProviderError("Web Search ne valid JSON nahi bheja.") from exc

    text = _extract_gemini_text(data)
    if not text:
        raise ProviderError("Web Search se koi answer nahi mila.")

    sources: list[WebSource] = []
    seen_urls: set[str] = set()
    candidates = data.get("candidates") or []
    if candidates:
        meta = candidates[0].get("groundingMetadata") or {}
        for chunk in meta.get("groundingChunks") or []:
            web = chunk.get("web") if isinstance(chunk, dict) else None
            if not isinstance(web, dict):
                continue
            url = str(web.get("uri") or "").strip()
            title = str(web.get("title") or "").strip()
            if url and url.startswith(("http://", "https://")) and url not in seen_urls:
                seen_urls.add(url)
                sources.append(WebSource(title=title, url=url))

    return GroundedWebResult(answer_text=text, sources=sources, model=model)
