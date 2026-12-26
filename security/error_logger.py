"""Secret-safe local error logger for JARVIS.

Automatically redacts API keys (Gemini AQ./AIza, OpenRouter/OpenAI sk-, Bearer tokens)
before writing technical diagnostics to logs/jarvis.log.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Optional

from core.paths import get_app_root

_REDACT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"Bearer\s+[A-Za-z0-9._\-+/=]+", re.IGNORECASE),
    re.compile(r"\b(AQ\.[A-Za-z0-9._\-]{8,})\b"),
    re.compile(r"\b(AIza[A-Za-z0-9_\-]{12,})\b"),
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{10,})\b"),
    re.compile(r"\b(gsk_[A-Za-z0-9_\-]{10,})\b"),
    re.compile(r"(x-goog-api-key[\"']?\s*[:=]\s*[\"']?)([^\"'\s,}]+)", re.IGNORECASE),
)

_LOGGER: Optional[logging.Logger] = None


def redact_secrets(text: str, extra_secret: Optional[str] = None) -> str:
    cleaned = str(text or "")
    if extra_secret and len(extra_secret) >= 4:
        cleaned = cleaned.replace(extra_secret, "[REDACTED]")
    for pat in _REDACT_PATTERNS:
        if pat.groups >= 2:
            cleaned = pat.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned


def get_error_logger(log_path: Optional[Path] = None) -> logging.Logger:
    global _LOGGER
    if _LOGGER is not None and log_path is None:
        return _LOGGER

    target = log_path or (get_app_root() / "logs" / "jarvis.log")
    target.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("jarvis.errors")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.FileHandler(str(target), encoding="utf-8")
        formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    logger.propagate = False

    if log_path is None:
        _LOGGER = logger
    return logger


def log_safe_error(context: str, message: str, secret: Optional[str] = None) -> None:
    logger = get_error_logger()
    safe_msg = redact_secrets(message, extra_secret=secret)[:500]
    logger.error("%s | %s", context, safe_msg)
