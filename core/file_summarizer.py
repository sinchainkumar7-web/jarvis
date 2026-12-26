"""Pure-Python 100% offline extractive file summarizer (0 MB download, ₹0).

Works on English, Hinglish, and Hindi Devanagari text without calling any
external AI API or uploading file data anywhere.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

# Common English + Hinglish + basic Hindi stopwords ignored during keyword scoring.
STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "your", "have", "has",
        "had", "are", "was", "were", "will", "would", "could", "should", "about",
        "into", "than", "then", "them", "they", "their", "there", "here", "what",
        "when", "where", "which", "while", "also", "been", "being", "some", "more",
        "very", "just", "like", "only", "over", "such", "each", "both", "does",
        "hai", "hain", "tha", "thi", "the", "aur", "par", "liye", "nahi", "nhi",
        "kya", "kaise", "mera", "meri", "mere", "aap", "aapka", "hum", "ye", "wo",
        "bhi", "kar", "karna", "kare", "kiya", "hota", "hoti", "mein", "se", "ko",
        "ka", "ki", "ke", "to", "hi", "ek", "is", "it", "in", "on", "of", "to",
        "or", "as", "at", "by", "an", "be", "if", "not", "but", "all", "can",
    }
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+|\n+")
_WORD_RE = re.compile(r"[^\W\d_]{2,}", re.UNICODE)


@dataclass(frozen=True)
class OfflineSummary:
    summary_text: str
    total_lines: int
    total_words: int
    total_chars: int
    top_keywords: list[str]
    mode_label: str = "LOCAL OFFLINE (Extractive)"


def extract_keywords(text: str, limit: int = 6) -> list[str]:
    words = [w.lower() for w in _WORD_RE.findall(text or "")]
    filtered = [w for w in words if w not in STOPWORDS and len(w) >= 3]
    if not filtered:
        return []
    return [word for word, _count in Counter(filtered).most_common(limit)]


def summarize_text_offline(text: str, max_sentences: int = 4) -> OfflineSummary:
    """Select the highest-scoring sentences from text locally (no AI upload)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return OfflineSummary(
            summary_text="File khaali hai — summarize karne ke liye koi text nahi mila.",
            total_lines=0,
            total_words=0,
            total_chars=0,
            top_keywords=[],
        )

    lines = cleaned.splitlines()
    all_words = _WORD_RE.findall(cleaned)
    keywords = extract_keywords(cleaned, limit=6)

    # Frequency table normalized to [0..1]
    freq_counts = Counter(
        w.lower() for w in all_words if w.lower() not in STOPWORDS and len(w) >= 3
    )
    max_freq = max(freq_counts.values(), default=1)

    raw_sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(cleaned) if s.strip()]
    # Filter tiny headers/noise if longer sentences exist.
    candidates = [s for s in raw_sentences if len(s) >= 20] or raw_sentences

    if len(candidates) <= max_sentences:
        chosen = candidates
    else:
        scored: list[tuple[float, int, str]] = []
        for idx, sent in enumerate(candidates):
            tokens = [w.lower() for w in _WORD_RE.findall(sent) if w.lower() not in STOPWORDS]
            if not tokens:
                continue
            score = sum(freq_counts[t] / max_freq for t in tokens) / (len(tokens) ** 0.5)
            # Slight boost for opening sentences (often topic/intro).
            if idx == 0:
                score *= 1.2
            elif idx == 1:
                score *= 1.1
            scored.append((score, idx, sent))

        top = sorted(scored, key=lambda item: item[0], reverse=True)[:max_sentences]
        # Keep original reading order so summary flows naturally.
        chosen = [item[2] for item in sorted(top, key=lambda item: item[1])]

    summary = "\n• ".join(chosen)
    if summary:
        summary = "• " + summary

    return OfflineSummary(
        summary_text=summary,
        total_lines=len(lines),
        total_words=len(all_words),
        total_chars=len(cleaned),
        top_keywords=keywords,
    )
