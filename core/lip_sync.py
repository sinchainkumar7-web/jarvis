"""Offline lip-sync envelope generator (built-in wave + struct, ₹0, 0 extra deps).

Generates per-frame mouth openness values [0.0 .. 1.0] either from a real
generated speech WAV file (true audio amplitude sync) or from a lightweight
syllable-based timing fallback for instant zero-lag playback.
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

FRAME_MS = 40  # matches 25 FPS avatar animation timer

_OPEN_VOWELS = frozenset("aāeēoōuū")
_MID_VOWELS = frozenset("iīy")
_CLOSED_CONSONANTS = frozenset("mbp")


def amplitude_to_viseme(amplitude: float) -> int:
    """Map normalized speech amplitude [0.0 .. 1.0] to a 2D mouth viseme index (0..3)."""
    val = max(0.0, min(1.0, float(amplitude)))
    if val < 0.08:
        return 0  # closed / rest
    if val < 0.30:
        return 1  # slightly open
    if val < 0.62:
        return 2  # medium oval
    return 3      # wide open


def extract_wav_lip_sync_envelope(wav_path: str | Path, frame_ms: int = FRAME_MS) -> list[float]:
    """Read a 16-bit PCM WAV file and return normalized RMS energy per animation frame."""
    path = Path(wav_path)
    if not path.exists():
        return []
    try:
        with wave.open(str(path), "rb") as wf:
            n_channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            total_frames = wf.getnframes()
            if sample_width != 2 or sample_rate <= 0 or total_frames <= 0:
                return []
            chunk_frames = max(1, int(sample_rate * (frame_ms / 1000.0)))
            raw_levels: list[float] = []
            while True:
                raw = wf.readframes(chunk_frames)
                if not raw:
                    break
                count = len(raw) // 2
                if count <= 0:
                    break
                samples = struct.unpack(f"<{count}h", raw[: count * 2])
                if n_channels > 1:
                    samples = samples[::n_channels]
                mean_sq = sum(s * s for s in samples) / max(1, len(samples))
                raw_levels.append(math.sqrt(mean_sq) / 32768.0)
    except (wave.Error, OSError, struct.error):
        return []

    if not raw_levels:
        return []
    peak = max(raw_levels)
    if peak < 1e-4:
        return [0.0 for _ in raw_levels]
    return [min(1.0, lv / peak) for lv in raw_levels]


def build_text_lip_sync_envelope(text: str, words_per_minute: int = 175) -> list[float]:
    """Lightweight offline syllable-driven fallback envelope matching SAPI5 speech rate."""
    clean = " ".join((text or "").strip().split())
    if not clean:
        return []
    # Estimate ~25 FPS frame durations roughly aligned to pyttsx3 rate.
    char_step = 0.058 * (175.0 / max(90.0, float(words_per_minute)))
    frames_per_char = max(1, round(char_step / (FRAME_MS / 1000.0)))

    envelope: list[float] = []
    for ch in clean.lower():
        if ch in _OPEN_VOWELS:
            amp = 0.85
        elif ch in _MID_VOWELS:
            amp = 0.55
        elif ch in _CLOSED_CONSONANTS:
            amp = 0.05
        elif ch in ".,!?।;:\n":
            amp = 0.0
            for _ in range(frames_per_char * 3):
                envelope.append(0.0)
            continue
        elif ch.isspace():
            amp = 0.04
        else:
            amp = 0.34
        for _ in range(frames_per_char):
            envelope.append(amp)
    return envelope
