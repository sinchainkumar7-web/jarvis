"""OpenAI-compatible HTTP client with honest error handling & stop support.

Works with OpenRouter, Groq, Google Gemini OpenAI endpoint, FreeLLMAPI,
Ollama local server, LM Studio, and other /chat/completions providers.
"""

from __future__ import annotations

import atexit
import base64
import json
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import urlparse

import httpx

from core.config import ProviderConfig, detect_is_local
from security.error_logger import log_safe_error, redact_secrets

# Shared keep-alive HTTP client avoids repeating DNS + TLS handshakes on every message.
_SHARED_CLIENT_LOCK = threading.Lock()
_SHARED_HTTP_CLIENT: Optional[httpx.Client] = None


def _get_shared_client(timeout: float = 30.0) -> httpx.Client:
    global _SHARED_HTTP_CLIENT
    with _SHARED_CLIENT_LOCK:
        if _SHARED_HTTP_CLIENT is None or _SHARED_HTTP_CLIENT.is_closed:
            limits = httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=60.0)
            _SHARED_HTTP_CLIENT = httpx.Client(
                timeout=httpx.Timeout(connect=6.0, read=timeout, write=10.0, pool=5.0),
                limits=limits,
                follow_redirects=False,
            )
        return _SHARED_HTTP_CLIENT


def _close_shared_client() -> None:
    global _SHARED_HTTP_CLIENT
    with _SHARED_CLIENT_LOCK:
        if _SHARED_HTTP_CLIENT is not None and not _SHARED_HTTP_CLIENT.is_closed:
            try:
                _SHARED_HTTP_CLIENT.close()
            except Exception:  # noqa: BLE001
                pass
        _SHARED_HTTP_CLIENT = None


atexit.register(_close_shared_client)


@dataclass(frozen=True)
class ChatResponse:
    text: str
    provider: str
    model: str
    mode: str  # "LOCAL" or "ONLINE"


@dataclass(frozen=True)
class ReachabilityResult:
    reachable: bool
    is_local: bool
    summary: str


@dataclass(frozen=True)
class ConnectionTestResult:
    ok: bool
    status: str  # "OK", "AUTH_ERROR", "MODEL_NOT_FOUND", "RATE_LIMITED", "OFFLINE", "ERROR"
    is_local: bool
    latency_ms: int
    summary: str


class ProviderError(Exception):
    """Safe, user-friendly error message (never contains API keys)."""


class RequestCancelledError(Exception):
    """Raised when the user presses Emergency Stop."""


def _sanitize_error_text(text: str, api_key: Optional[str]) -> str:
    return redact_secrets(text or "", extra_secret=api_key)[:400]


def _is_gemini_host(base_url: str) -> bool:
    host = (urlparse((base_url or "").strip()).hostname or "").lower()
    return host == "generativelanguage.googleapis.com"


def _messages_to_gemini_payload(
    messages: list[dict[str, str]],
    temperature: float = 0.6,
    max_output_tokens: Optional[int] = 512,
    disable_thinking: bool = True,
) -> dict:
    system_parts: list[str] = []
    contents: list[dict] = []
    for msg in messages:
        role = msg.get("role", "user")
        text = str(msg.get("content") or "")
        if role == "system":
            if text.strip():
                system_parts.append(text)
        else:
            g_role = "model" if role == "assistant" else "user"
            contents.append({"role": g_role, "parts": [{"text": text}]})

    if not contents:
        contents.append({"role": "user", "parts": [{"text": "Hello"}]})

    gen_cfg: dict = {"temperature": temperature}
    if max_output_tokens is not None:
        gen_cfg["maxOutputTokens"] = max_output_tokens
    if disable_thinking:
        # Cuts multi-second hidden reasoning delay on Gemini Flash models.
        gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}

    payload: dict = {"contents": contents, "generationConfig": gen_cfg}
    if system_parts:
        payload["systemInstruction"] = {"parts": [{"text": "\n".join(system_parts)}]}
    return payload


def _extract_gemini_text(data: dict) -> str:
    candidates = data.get("candidates") or []
    if not candidates:
        return ""
    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    return "".join(str(part.get("text") or "") for part in parts if isinstance(part, dict)).strip()


def validate_base_url(base_url: str, has_api_key: bool = False) -> str:
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise ProviderError("Provider Base URL khali hai. Settings panel me URL daalein.")

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ProviderError("Base URL invalid hai. Example: https://openrouter.ai/api/v1")

    # Never send an API key over unencrypted HTTP to a remote server
    if has_api_key and parsed.scheme == "http" and not detect_is_local(url):
        raise ProviderError(
            "Security block: Remote server par API key plain HTTP se nahi bhej sakte. "
            "HTTPS URL use karein."
        )
    return url


def check_endpoint_reachable(base_url: str, timeout: float = 3.0) -> ReachabilityResult:
    """Quick honest reachability check against the provider host/models endpoint."""
    try:
        clean_url = validate_base_url(base_url, has_api_key=False)
    except ProviderError as exc:
        return ReachabilityResult(reachable=False, is_local=False, summary=str(exc))

    is_local = detect_is_local(clean_url)
    test_url = f"{clean_url}/models"
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            resp = client.get(test_url)
        # 200, 401, 403 all prove the endpoint is reachable over network/localhost.
        if resp.status_code in {200, 401, 403}:
            label = "Local server chal raha hai" if is_local else "Online endpoint reachable hai"
            if resp.status_code in {401, 403}:
                label += " (API key zaroori hogi)"
            return ReachabilityResult(reachable=True, is_local=is_local, summary=label)
        return ReachabilityResult(
            reachable=True,
            is_local=is_local,
            summary=f"Server mila (HTTP {resp.status_code}). Model path check karein.",
        )
    except httpx.ConnectError:
        msg = (
            "Local server band hai (e.g. Ollama abhi install/start nahi hai)."
            if is_local
            else "Internet ya server reachable nahi hai (Offline mode)."
        )
        return ReachabilityResult(reachable=False, is_local=is_local, summary=msg)
    except httpx.TimeoutException:
        return ReachabilityResult(
            reachable=False,
            is_local=is_local,
            summary="Server se response timeout ho gaya.",
        )
    except httpx.HTTPError:
        return ReachabilityResult(
            reachable=False,
            is_local=is_local,
            summary="Endpoint check karte waqt network error aaya.",
        )


def send_chat(
    config: ProviderConfig,
    messages: list[dict[str, str]],
    api_key: Optional[str] = None,
    stop_event: Optional[threading.Event] = None,
    timeout: float = 30.0,
    http_client: Optional[httpx.Client] = None,
    on_chunk: Optional[Callable[[str], None]] = None,
) -> ChatResponse:
    """Send chat messages with keep-alive pooling & optional live token streaming."""
    if stop_event is not None and stop_event.is_set():
        raise RequestCancelledError("Emergency Stop se request cancel ki gayi.")

    clean_key = (api_key or "").strip() or None
    base_url = validate_base_url(config.base_url, has_api_key=bool(clean_key))
    model = (config.model or "").strip()
    if not model:
        raise ProviderError("Model name khali hai. Settings panel me model name daalein.")

    is_local = detect_is_local(base_url)
    if config.requires_api_key and not is_local and not clean_key:
        raise ProviderError(
            "Online provider ke liye API key zaroori hai. "
            "Upar '⚙ Settings' me jakar API key 'Save Key' karein."
        )

    use_gemini_native = _is_gemini_host(base_url)
    client = http_client or _get_shared_client(timeout=timeout)
    mode = "LOCAL" if is_local else "ONLINE"

    # Fast live-streaming path when UI passes on_chunk callback (no injected mock issues).
    if on_chunk is not None and http_client is None:
        return _send_chat_streaming(
            client=client,
            config=config,
            messages=messages,
            model=model,
            base_url=base_url,
            clean_key=clean_key,
            use_gemini_native=use_gemini_native,
            is_local=is_local,
            mode=mode,
            stop_event=stop_event,
            on_chunk=on_chunk,
        )

    if use_gemini_native:
        headers = {"Content-Type": "application/json"}
        if clean_key:
            headers["x-goog-api-key"] = clean_key
        payload = _messages_to_gemini_payload(messages, temperature=0.6, max_output_tokens=512, disable_thinking=True)
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    else:
        headers = {"Content-Type": "application/json"}
        if clean_key:
            headers["Authorization"] = f"Bearer {clean_key}"
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0.6,
            "max_tokens": 512,
        }
        endpoint = f"{base_url}/chat/completions"

    try:
        resp = client.post(endpoint, headers=headers, json=payload)
        # Retry once without thinkingConfig if this specific Gemini model rejects it.
        if use_gemini_native and resp.status_code == 400 and "thinking" in resp.text.lower():
            payload = _messages_to_gemini_payload(
                messages, temperature=0.6, max_output_tokens=512, disable_thinking=False
            )
            resp = client.post(endpoint, headers=headers, json=payload)
    except httpx.RemoteProtocolError:
        # Stale keep-alive socket closed by server — retry once on a fresh client.
        if http_client is not None:
            raise ProviderError("Network connection toot gaya (RemoteProtocolError).")
        try:
            with httpx.Client(timeout=httpx.Timeout(connect=5.0, read=timeout, write=8.0, pool=3.0), follow_redirects=False) as fresh:
                resp = fresh.post(endpoint, headers=headers, json=payload)
        except httpx.HTTPError as retry_exc:
            safe = _sanitize_error_text(str(retry_exc), clean_key)
            raise ProviderError(f"Network error: {safe}") from retry_exc
    except httpx.ConnectError as exc:
        if is_local:
            raise ProviderError(
                "Local AI server connected nahi hai (Milestone 5 me Ollama setup karenge). "
                "Online free API use karne ke liye provider dropdown change karein."
            ) from exc
        raise ProviderError(
            "Online provider se connect nahi ho paaya. Internet check karein."
        ) from exc
    except httpx.TimeoutException as exc:
        raise ProviderError("AI provider ka response timeout ho gaya. Thodi der baad try karein.") from exc
    except httpx.HTTPError as exc:
        safe = _sanitize_error_text(str(exc), clean_key)
        raise ProviderError(f"Network error: {safe}") from exc

    if stop_event is not None and stop_event.is_set():
        raise RequestCancelledError("Emergency Stop se response ignore kiya gaya.")

    if resp.status_code == 401:
        raise ProviderError("API key galat ya unauthorized hai (HTTP 401).")
    if resp.status_code == 403:
        raise ProviderError("Access denied (HTTP 403). Provider permissions/key check karein.")
    if resp.status_code == 404:
        detail = _sanitize_error_text(resp.text, clean_key)
        raise ProviderError(
            f"Endpoint ya model nahi mila (HTTP 404). '⚙ Settings' me 'Fetch Models' dabayein. Detail: {detail}"
        )
    if resp.status_code == 429:
        raise ProviderError("Rate limit hit ho gaya (HTTP 429). Free tier limit — thoda rukkar try karein.")
    if resp.status_code >= 500:
        raise ProviderError(f"Provider server error (HTTP {resp.status_code}). Baad me try karein.")
    if resp.status_code >= 400:
        detail = _sanitize_error_text(resp.text, clean_key)
        raise ProviderError(f"Request fail hui (HTTP {resp.status_code}): {detail}")

    try:
        data = resp.json()
        if use_gemini_native:
            content = _extract_gemini_text(data)
        else:
            choices = data.get("choices") or []
            content = choices[0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ProviderError("Provider se unexpected response format mila.") from exc

    if isinstance(content, list):
        # Some OpenAI-compatible providers return structured content parts.
        text_parts = [part.get("text", "") for part in content if isinstance(part, dict)]
        content = "".join(text_parts)

    reply = str(content or "").strip()
    if not reply:
        raise ProviderError("AI provider ne khaali response bheja.")

    return ChatResponse(
        text=reply,
        provider=config.name or config.provider_id,
        model=model,
        mode=mode,
    )


_GEMINI_FAST_FALLBACKS: tuple[str, ...] = (
    "gemini-3.1-flash-lite",
    "gemini-3-flash-preview",
    "gemini-flash-latest",
)


def _send_chat_streaming(
    client: httpx.Client,
    config: ProviderConfig,
    messages: list[dict[str, str]],
    model: str,
    base_url: str,
    clean_key: Optional[str],
    use_gemini_native: bool,
    is_local: bool,
    mode: str,
    stop_event: Optional[threading.Event],
    on_chunk: Callable[[str], None],
) -> ChatResponse:
    """Stream SSE tokens live with strict timeouts, fast fallback & error logging."""
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if use_gemini_native:
        if clean_key:
            headers["x-goog-api-key"] = clean_key
        candidate_models: list[str] = [model]
        for fb in _GEMINI_FAST_FALLBACKS:
            if fb != model:
                candidate_models.append(fb)
    else:
        if clean_key:
            headers["Authorization"] = f"Bearer {clean_key}"
        candidate_models = [model]

    # Per-request client with tight read timeout so stalls/503s fail fast & fallback!
    stream_timeout = httpx.Timeout(connect=4.0, read=10.0, write=6.0, pool=3.0)
    parts: list[str] = []
    used_model = model
    last_error: Optional[ProviderError] = None

    for attempt_idx, cand_model in enumerate(candidate_models):
        if stop_event is not None and stop_event.is_set():
            raise RequestCancelledError("Emergency Stop se request cancel ki gayi.")
        used_model = cand_model
        if use_gemini_native:
            endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{cand_model}:streamGenerateContent?alt=sse"
            payload = _messages_to_gemini_payload(
                messages, temperature=0.6, max_output_tokens=420, disable_thinking=True
            )
        else:
            endpoint = f"{base_url}/chat/completions"
            payload = {
                "model": cand_model,
                "messages": messages,
                "temperature": 0.6,
                "max_tokens": 420,
                "stream": True,
            }

        retry_without_thinking = False
        try:
            with httpx.Client(timeout=stream_timeout, follow_redirects=False) as req_client:
                with req_client.stream("POST", endpoint, headers=headers, json=payload) as resp:
                    if resp.status_code == 400 and use_gemini_native:
                        body = resp.read().decode("utf-8", errors="ignore")
                        if "thinking" in body.lower():
                            retry_without_thinking = True
                        else:
                            msg = f"Request fail hui (HTTP 400): {_sanitize_error_text(body, clean_key)}"
                            log_safe_error("stream_chat", msg, clean_key)
                            raise ProviderError(msg)
                    elif resp.status_code in {404, 429, 500, 502, 503, 504} and attempt_idx < len(candidate_models) - 1 and not parts:
                        body = resp.read().decode("utf-8", errors="ignore")
                        safe_body = _sanitize_error_text(body, clean_key)
                        log_safe_error("stream_chat_fallback_next", f"HTTP {resp.status_code} model={cand_model} {safe_body}", clean_key)
                        last_error = ProviderError(f"Model '{cand_model}' busy/unavailable (HTTP {resp.status_code}).")
                        continue
                    elif resp.status_code >= 400:
                        body = resp.read().decode("utf-8", errors="ignore")
                        safe_body = _sanitize_error_text(body, clean_key)
                        log_safe_error("stream_chat", f"HTTP {resp.status_code} model={cand_model} {safe_body}", clean_key)
                        if resp.status_code == 401:
                            raise ProviderError("API key galat ya unauthorized hai (HTTP 401).")
                        if resp.status_code == 403:
                            raise ProviderError("Access denied (HTTP 403). Provider permissions/key check karein.")
                        if resp.status_code == 404:
                            raise ProviderError(f"Endpoint ya model nahi mila (HTTP 404). Detail: {safe_body}")
                        if resp.status_code == 429:
                            raise ProviderError("Rate limit/quota hit ho gaya (HTTP 429). Thoda rukkar try karein.")
                        raise ProviderError(f"Provider error (HTTP {resp.status_code}): {safe_body}")
                    else:
                        for line in resp.iter_lines():
                            if stop_event is not None and stop_event.is_set():
                                raise RequestCancelledError("Emergency Stop se streaming cancel ki gayi.")
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if not data_str or data_str == "[DONE]":
                                continue
                            try:
                                chunk_json = json.loads(data_str)
                            except ValueError:
                                continue
                            piece = ""
                            if use_gemini_native:
                                piece = _extract_gemini_text(chunk_json)
                            else:
                                choices = chunk_json.get("choices") or []
                                if choices:
                                    delta = choices[0].get("delta") or {}
                                    piece = str(delta.get("content") or "")
                            if piece:
                                parts.append(piece)
                                on_chunk(piece)
        except httpx.ConnectError as exc:
            log_safe_error("stream_chat", f"ConnectError model={cand_model}", clean_key)
            raise ProviderError(
                "Local AI server connected nahi hai." if is_local else "Online provider se connect nahi ho paaya."
            ) from exc
        except httpx.TimeoutException as exc:
            log_safe_error("stream_chat", f"TimeoutException model={cand_model}", clean_key)
            last_error = ProviderError("AI provider ka response timeout ho gaya.")
            if attempt_idx < len(candidate_models) - 1 and not parts:
                continue
            raise last_error from exc
        except httpx.HTTPError as exc:
            safe = _sanitize_error_text(str(exc), clean_key)
            log_safe_error("stream_chat", f"HTTPError model={cand_model}: {safe}", clean_key)
            raise ProviderError(f"Network error: {safe}") from exc

        if stop_event is not None and stop_event.is_set():
            raise RequestCancelledError("Emergency Stop se request cancel ki gayi.")

        if retry_without_thinking:
            fallback_payload = _messages_to_gemini_payload(
                messages, temperature=0.6, max_output_tokens=420, disable_thinking=False
            )
            non_stream_ep = f"https://generativelanguage.googleapis.com/v1beta/models/{cand_model}:generateContent"
            try:
                with httpx.Client(timeout=stream_timeout, follow_redirects=False) as fb_client:
                    resp = fb_client.post(non_stream_ep, headers=headers, json=fallback_payload)
            except httpx.TimeoutException as exc:
                log_safe_error("stream_chat_fallback", "TimeoutException", clean_key)
                if attempt_idx < len(candidate_models) - 1:
                    last_error = ProviderError("AI provider ka response timeout ho gaya.")
                    continue
                raise ProviderError("AI provider ka response timeout ho gaya.") from exc
            except httpx.HTTPError as exc:
                safe = _sanitize_error_text(str(exc), clean_key)
                log_safe_error("stream_chat_fallback", safe, clean_key)
                raise ProviderError(f"Network error: {safe}") from exc

            if resp.status_code >= 400:
                safe_body = _sanitize_error_text(resp.text, clean_key)
                log_safe_error("stream_chat_fallback", f"HTTP {resp.status_code}: {safe_body}", clean_key)
                if resp.status_code in {404, 429, 500, 502, 503, 504} and attempt_idx < len(candidate_models) - 1:
                    last_error = ProviderError(f"Provider error (HTTP {resp.status_code}): {safe_body}")
                    continue
                raise ProviderError(f"Provider error (HTTP {resp.status_code}): {safe_body}")
            try:
                text = _extract_gemini_text(resp.json())
            except ValueError as exc:
                raise ProviderError("Provider ne valid JSON response nahi bheja.") from exc
            if text:
                parts.append(text)
                on_chunk(text)

        if parts:
            break

    reply = "".join(parts).strip()
    if not reply:
        if last_error is not None:
            raise last_error
        raise ProviderError("AI provider ne khaali response bheja.")

    return ChatResponse(
        text=reply,
        provider=config.name or config.provider_id,
        model=used_model,
        mode=mode,
    )


def send_vision_question(
    config: ProviderConfig,
    image_jpeg_bytes: bytes,
    prompt: str = "Is photo me kya dikh raha hai? Short aur clear Hinglish me 1-3 sentences me batayein.",
    api_key: Optional[str] = None,
    stop_event: Optional[threading.Event] = None,
    timeout: float = 18.0,
) -> ChatResponse:
    """Analyze one user-captured JPEG snapshot in memory (never written to disk)."""
    if stop_event is not None and stop_event.is_set():
        raise RequestCancelledError("Emergency Stop se camera request cancel ki gayi.")
    if not image_jpeg_bytes:
        raise ProviderError("Camera snapshot khaali mila. Dobara try karein.")

    clean_key = (api_key or "").strip() or None
    base_url = validate_base_url(config.base_url, has_api_key=bool(clean_key))
    is_local = detect_is_local(base_url)
    model = (config.model or "").strip()
    if not model:
        raise ProviderError("Model name khali hai.")
    if config.requires_api_key and not is_local and not clean_key:
        raise ProviderError("Visual analysis ke liye online API key zaroori hai.")

    use_gemini_native = _is_gemini_host(base_url)
    b64_img = base64.b64encode(image_jpeg_bytes).decode("ascii")
    clean_prompt = (prompt or "").strip() or "Is photo me kya dikh raha hai? Short Hinglish me batayein."
    vision_timeout = httpx.Timeout(connect=5.0, read=timeout, write=10.0, pool=3.0)

    if use_gemini_native:
        headers = {"Content-Type": "application/json"}
        if clean_key:
            headers["x-goog-api-key"] = clean_key
        candidates = [model] + [m for m in _GEMINI_FAST_FALLBACKS if m != model]
    else:
        headers = {"Content-Type": "application/json"}
        if clean_key:
            headers["Authorization"] = f"Bearer {clean_key}"
        candidates = [model]

    last_err: Optional[ProviderError] = None
    for idx, cand in enumerate(candidates):
        if stop_event is not None and stop_event.is_set():
            raise RequestCancelledError("Emergency Stop se camera request cancel ki gayi.")
        if use_gemini_native:
            endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{cand}:generateContent"
            payload = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"text": clean_prompt},
                            {"inlineData": {"mimeType": "image/jpeg", "data": b64_img}},
                        ],
                    }
                ],
                "generationConfig": {
                    "temperature": 0.4,
                    "maxOutputTokens": 260,
                    "thinkingConfig": {"thinkingBudget": 0},
                },
            }
        else:
            endpoint = f"{base_url}/chat/completions"
            payload = {
                "model": cand,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": clean_prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}},
                        ],
                    }
                ],
                "max_tokens": 260,
            }

        try:
            with httpx.Client(timeout=vision_timeout, follow_redirects=False) as client:
                resp = client.post(endpoint, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            log_safe_error("vision_chat", f"Timeout model={cand}", clean_key)
            last_err = ProviderError("Camera analysis timeout ho gaya.")
            if idx < len(candidates) - 1:
                continue
            raise last_err from exc
        except httpx.HTTPError as exc:
            safe = _sanitize_error_text(str(exc), clean_key)
            log_safe_error("vision_chat", f"HTTPError model={cand}: {safe}", clean_key)
            raise ProviderError(f"Network error: {safe}") from exc

        if resp.status_code in {404, 429, 500, 502, 503, 504} and idx < len(candidates) - 1:
            log_safe_error("vision_chat_fallback", f"HTTP {resp.status_code} model={cand}", clean_key)
            last_err = ProviderError(f"Model '{cand}' unavailable (HTTP {resp.status_code}).")
            continue
        if resp.status_code >= 400:
            safe_body = _sanitize_error_text(resp.text, clean_key)
            log_safe_error("vision_chat", f"HTTP {resp.status_code} model={cand} {safe_body}", clean_key)
            raise ProviderError(f"Camera analysis fail hui (HTTP {resp.status_code}): {safe_body}")

        try:
            data = resp.json()
            if use_gemini_native:
                reply = _extract_gemini_text(data)
            else:
                choices = data.get("choices") or []
                reply = str((choices[0].get("message") or {}).get("content") or "").strip()
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("Vision API se unexpected response mila.") from exc

        if reply:
            return ChatResponse(
                text=reply,
                provider=config.name or config.provider_id,
                model=cand,
                mode="LOCAL" if is_local else "ONLINE",
            )

    if last_err is not None:
        raise last_err
    raise ProviderError("Camera image se koi response nahi mila.")


def test_provider_connection(
    config: ProviderConfig,
    api_key: Optional[str] = None,
    timeout: float = 15.0,
    http_client: Optional[httpx.Client] = None,
) -> ConnectionTestResult:
    """Send a tiny minimal chat request to verify URL, API key, and model name.

    Honestly reports auth errors, missing models, rate limits, offline state,
    and round-trip latency without leaking secrets.
    """
    clean_key = (api_key or "").strip() or None
    is_local = detect_is_local(config.base_url)

    try:
        base_url = validate_base_url(config.base_url, has_api_key=bool(clean_key))
    except ProviderError as exc:
        return ConnectionTestResult(False, "ERROR", is_local, 0, str(exc))

    is_local = detect_is_local(base_url)
    model = (config.model or "").strip()
    if not model:
        return ConnectionTestResult(
            False, "MODEL_NOT_FOUND", is_local, 0, "Model name khali hai. Pehle model name daalein."
        )

    if config.requires_api_key and not is_local and not clean_key:
        return ConnectionTestResult(
            False,
            "AUTH_ERROR",
            is_local,
            0,
            "Is online provider ke liye API key save nahi hai. Pehle API key daalkar 'Save Key' karein.",
        )

    use_gemini_native = _is_gemini_host(base_url)
    if use_gemini_native:
        headers = {"Content-Type": "application/json"}
        if clean_key:
            headers["x-goog-api-key"] = clean_key
        payload = _messages_to_gemini_payload(
            [{"role": "user", "content": "Reply with OK only."}],
            temperature=0.0,
            max_output_tokens=16,
        )
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    else:
        headers = {"Content-Type": "application/json"}
        if clean_key:
            headers["Authorization"] = f"Bearer {clean_key}"
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "Reply with OK only."}],
            "max_tokens": 5,
            "temperature": 0.0,
        }
        endpoint = f"{base_url}/chat/completions"

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=timeout, follow_redirects=False)
    started = time.perf_counter()
    try:
        resp = client.post(endpoint, headers=headers, json=payload)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
    except httpx.ConnectError:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        msg = (
            "Local server band hai (Milestone 5 me Ollama setup karenge)."
            if is_local
            else "Internet ya provider server reachable nahi hai (Offline)."
        )
        return ConnectionTestResult(False, "OFFLINE", is_local, elapsed_ms, msg)
    except httpx.TimeoutException:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return ConnectionTestResult(
            False, "OFFLINE", is_local, elapsed_ms, "Connection test timeout ho gaya."
        )
    except httpx.HTTPError as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        safe = _sanitize_error_text(str(exc), clean_key)
        return ConnectionTestResult(False, "ERROR", is_local, elapsed_ms, f"Network error: {safe}")
    finally:
        if owns_client:
            client.close()

    if resp.status_code in {401, 403}:
        return ConnectionTestResult(
            False,
            "AUTH_ERROR",
            is_local,
            elapsed_ms,
            f"API key invalid ya permission denied (HTTP {resp.status_code}). Key dobara check karein.",
        )
    if resp.status_code == 404:
        detail = _sanitize_error_text(resp.text, clean_key)
        return ConnectionTestResult(
            False,
            "MODEL_NOT_FOUND",
            is_local,
            elapsed_ms,
            f"Endpoint ya model nahi mila (HTTP 404). 'Fetch Models' dabakar live model chunein.\nDetail: {detail}",
        )
    if resp.status_code == 429:
        return ConnectionTestResult(
            False,
            "RATE_LIMITED",
            is_local,
            elapsed_ms,
            "Rate limit hit ho gaya (HTTP 429). Key sahi lagti hai, par free-tier limit ke baad try karein.",
        )
    if resp.status_code >= 400:
        detail = _sanitize_error_text(resp.text, clean_key)
        return ConnectionTestResult(
            False,
            "ERROR",
            is_local,
            elapsed_ms,
            f"Connection test fail hui (HTTP {resp.status_code}): {detail}",
        )

    try:
        data = resp.json()
        if use_gemini_native:
            if "candidates" not in data:
                raise KeyError("candidates")
        else:
            choices = data.get("choices") or []
            _ = choices[0]["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        return ConnectionTestResult(
            False,
            "ERROR",
            is_local,
            elapsed_ms,
            "Server ne valid AI response JSON format nahi bheja.",
        )

    mode_lbl = "LOCAL" if is_local else "ONLINE"
    return ConnectionTestResult(
        True,
        "OK",
        is_local,
        elapsed_ms,
        f"Connection verified ({mode_lbl})! Model '{model}' ready hai ({elapsed_ms} ms).",
    )


def fetch_available_models(
    config: ProviderConfig,
    api_key: Optional[str] = None,
    timeout: float = 10.0,
    http_client: Optional[httpx.Client] = None,
) -> list[str]:
    """Fetch live model IDs from GET {base_url}/models (free models sorted first)."""
    clean_key = (api_key or "").strip() or None
    base_url = validate_base_url(config.base_url, has_api_key=bool(clean_key))
    is_local = detect_is_local(base_url)

    use_gemini_native = _is_gemini_host(base_url)
    headers: dict[str, str] = {}
    if use_gemini_native:
        if clean_key:
            headers["x-goog-api-key"] = clean_key
        endpoint = "https://generativelanguage.googleapis.com/v1beta/models"
    else:
        if clean_key:
            headers["Authorization"] = f"Bearer {clean_key}"
        endpoint = f"{base_url}/models"
    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        resp = client.get(endpoint, headers=headers)
    except httpx.ConnectError as exc:
        raise ProviderError(
            "Local server band hai." if is_local else "Server se connect nahi ho paaya (Internet check karein)."
        ) from exc
    except httpx.TimeoutException as exc:
        raise ProviderError("Model list fetch timeout ho gaya.") from exc
    except httpx.HTTPError as exc:
        raise ProviderError(f"Network error: {_sanitize_error_text(str(exc), clean_key)}") from exc
    finally:
        if owns_client:
            client.close()

    if resp.status_code in {401, 403}:
        raise ProviderError(f"API key invalid ya permission denied (HTTP {resp.status_code}).")
    if resp.status_code >= 400:
        detail = _sanitize_error_text(resp.text, clean_key)
        raise ProviderError(f"Models fetch fail (HTTP {resp.status_code}): {detail}")

    try:
        payload = resp.json()
        raw_items = payload.get("data") or payload.get("models") or []
    except (ValueError, AttributeError) as exc:
        raise ProviderError("Server ne valid models JSON nahi bheja.") from exc

    ids: list[str] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        if use_gemini_native:
            methods = item.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
        mid = str(item.get("id") or item.get("name") or "").strip()
        if mid.startswith("models/"):
            mid = mid[len("models/") :]
        if mid and mid not in ids:
            ids.append(mid)

    if not ids:
        raise ProviderError("Server ne koi model list return nahi ki.")

    # Put OpenRouter ':free' and Gemini flash models at the top for beginners.
    ids.sort(key=lambda m: (0 if ":free" in m else (1 if "flash" in m.lower() else 2), m.lower()))
    return ids
