"""Modular natural female Hindi & English TTS adapter for JARVIS.

ARCHITECTURE:
- Supports multiple free, ZERO-API-KEY voice engines behind one clean interface:
    1) EdgeTTSEngine (optional online neural via `edge-tts`):
         * Hindi Female:          hi-IN-SwaraNeural
         * Indian English Female: en-IN-NeerjaNeural (also great for Hinglish!)
         * US English Female:     en-US-AriaNeural
    2) Sapi5TTSEngine (100% offline Windows SAPI5 via `pyttsx3`):
         * Microsoft Zira Desktop (en-US, Female — English ONLY, NO Hindi!)
    3) Graceful automatic fallback: if `edge-tts` fails or internet is offline,
       falls back cleanly to offline SAPI5 Zira without crashing.
- Never assumes an English voice supports Hindi.
- Handles Hindi (Devanagari), Hinglish (Romanized), and English intelligently.
- Caches synthesized MP3 audio locally (SHA-256 keyed) for instant replay.
- Splits long text on sentence boundaries (including Devanagari '।').
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from core.paths import get_app_root
from security.error_logger import log_safe_error

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+")

_HINGLISH_MARKERS = frozenset(
    {
        "kya", "hai", "hain", "nahi", "nahin", "aap", "main", "mai", "mujhe",
        "mera", "meri", "mere", "karo", "kaise", "kaisa", "kaisi", "bahut",
        "acha", "accha", "theek", "batao", "batayein", "kholo", "khol",
        "dhoondho", "dhoondh", "namaste", "bhai", "yaar", "samjhao", "samay",
        "kitna", "kitni", "hoon", "hu", "raha", "rahi", "gaya", "gayi", "diya",
        "aaj", "kal", "abhi", "yahan", "wahan", "kyun", "kahan", "sirf", "bhi",
        "aur", "par", "liye", "wala", "wali", "chahiye", "shukriya", "madad",
    }
)

MAX_CACHE_FILES = 60


@dataclass(frozen=True)
class VoiceOption:
    voice_id: str
    label: str
    locale: str
    gender: str  # "Female" | "Male"
    engine: str  # "edge_tts" | "sapi5"
    supports_hindi: bool
    supports_english: bool
    requires_internet: bool


# Verified against live edge-tts & local Windows SAPI5 voice inspection.
VERIFIED_HINDI_VOICES: tuple[VoiceOption, ...] = (
    VoiceOption(
        voice_id="hi-IN-SwaraNeural",
        label="Swara — Hindi Female (Online Neural, Free)",
        locale="hi-IN",
        gender="Female",
        engine="edge_tts",
        supports_hindi=True,
        supports_english=False,
        requires_internet=True,
    ),
)

VERIFIED_ENGLISH_VOICES: tuple[VoiceOption, ...] = (
    VoiceOption(
        voice_id="en-IN-NeerjaNeural",
        label="Neerja — Indian English / Hinglish Female (Online Neural, Free)",
        locale="en-IN",
        gender="Female",
        engine="edge_tts",
        supports_hindi=False,
        supports_english=True,
        requires_internet=True,
    ),
    VoiceOption(
        voice_id="en-US-AriaNeural",
        label="Aria — US English Female (Online Neural, Free)",
        locale="en-US",
        gender="Female",
        engine="edge_tts",
        supports_hindi=False,
        supports_english=True,
        requires_internet=True,
    ),
    VoiceOption(
        voice_id="sapi5:zira",
        label="Microsoft Zira — English Female (Offline SAPI5, Built-in)",
        locale="en-US",
        gender="Female",
        engine="sapi5",
        supports_hindi=False,
        supports_english=True,
        requires_internet=False,
    ),
)

ALL_VERIFIED_VOICES: dict[str, VoiceOption] = {
    v.voice_id: v for v in (*VERIFIED_HINDI_VOICES, *VERIFIED_ENGLISH_VOICES)
}


@dataclass
class VoiceSettings:
    engine_mode: str = "auto"  # "auto" | "edge_tts" | "sapi5"
    hindi_voice: str = "hi-IN-SwaraNeural"
    english_voice: str = "en-IN-NeerjaNeural"
    rate_percent: int = 0  # -30 .. +40
    volume_percent: int = 95  # 0 .. 100


def detect_speech_language(text: str) -> str:
    """Classify text into 'hi' (Devanagari Hindi), 'hinglish', or 'en'."""
    clean = (text or "").strip()
    if not clean:
        return "en"
    dev_count = len(_DEVANAGARI_RE.findall(clean))
    alpha_count = sum(1 for ch in clean if ch.isalpha())
    if dev_count >= 2 and (alpha_count == 0 or dev_count / max(1, alpha_count) >= 0.18):
        return "hi"
    words = re.findall(r"[a-zA-Z]+", clean.lower())
    if words:
        hits = sum(1 for w in words if w in _HINGLISH_MARKERS)
        if hits >= 2 or (hits >= 1 and len(words) <= 5):
            return "hinglish"
    return "en"


def sanitize_for_speech(text: str) -> str:
    """Remove markdown symbols & URLs so replies sound natural when spoken."""
    cleaned = re.sub(r"```[\s\S]*?```", " code snippet ", text or "")
    cleaned = re.sub(r"https?://\S+", " link ", cleaned)
    cleaned = re.sub(r"[*_`#>]+", "", cleaned)
    return " ".join(cleaned.strip().split())


def split_for_speech(text: str, max_chars: int = 420) -> list[str]:
    """Split long replies cleanly on sentence boundaries (supports Devanagari '।')."""
    clean = sanitize_for_speech(text)
    if not clean:
        return []
    if len(clean) <= max_chars:
        return [clean]
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(clean) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for part in parts:
        if len(part) > max_chars:
            if buf:
                chunks.append(buf)
                buf = ""
            for i in range(0, len(part), max_chars):
                chunks.append(part[i : i + max_chars].strip())
        elif not buf:
            buf = part
        elif len(buf) + 1 + len(part) <= max_chars:
            buf = f"{buf} {part}"
        else:
            chunks.append(buf)
            buf = part
    if buf:
        chunks.append(buf)
    return chunks


def _rate_to_edge_str(rate_percent: int) -> str:
    clamped = max(-30, min(40, int(rate_percent)))
    return f"{clamped:+d}%"


def _rate_to_sapi5_wpm(rate_percent: int) -> int:
    clamped = max(-30, min(40, int(rate_percent)))
    return max(110, min(260, int(175 * (1.0 + clamped / 100.0))))


def _prune_cache(cache_dir: Path, max_files: int = MAX_CACHE_FILES) -> None:
    try:
        files = sorted(cache_dir.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
        while len(files) > max_files:
            old = files.pop(0)
            try:
                old.unlink()
            except OSError:
                pass
    except OSError:
        pass


def pick_sapi5_female_voice_id(voices: list[object]) -> Optional[str]:
    """Find Microsoft Zira or another female English SAPI5 voice (never guesses Hindi)."""
    for v in voices:
        name = str(getattr(v, "name", "") or "").lower()
        gender = str(getattr(v, "gender", "") or "").lower()
        if "zira" in name or "female" in gender:
            return str(getattr(v, "id", ""))
    return str(getattr(voices[0], "id", "")) if voices else None


class EdgeTTSEngine:
    """Optional free online neural TTS using `edge-tts` (zero API key)."""

    def __init__(self, cache_dir: Optional[Path] = None) -> None:
        self.cache_dir = cache_dir or (get_app_root() / "data" / "tts_cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def synthesize_to_mp3(
        self,
        text: str,
        voice_id: str,
        rate_percent: int = 0,
        volume_percent: int = 95,
        timeout_sec: float = 10.0,
    ) -> Path:
        rate_str = _rate_to_edge_str(rate_percent)
        vol_pct = max(-100, min(0, int(volume_percent) - 100))
        vol_str = f"{vol_pct:+d}%"
        key = hashlib.sha256(f"edge|{voice_id}|{rate_str}|{vol_str}|{text}".encode("utf-8")).hexdigest()[:24]
        out_path = self.cache_dir / f"{key}.mp3"
        if out_path.is_file() and out_path.stat().st_size > 200:
            return out_path

        import edge_tts

        async def _save() -> None:
            comm = edge_tts.Communicate(text, voice_id, rate=rate_str, volume=vol_str)
            await comm.save(str(out_path))

        try:
            asyncio.run(asyncio.wait_for(_save(), timeout=timeout_sec))
        except Exception:
            if out_path.exists():
                try:
                    out_path.unlink()
                except OSError:
                    pass
            raise

        if not out_path.is_file() or out_path.stat().st_size < 100:
            raise RuntimeError("Generated TTS audio file was empty.")
        _prune_cache(self.cache_dir)
        return out_path


class Sapi5TTSEngine:
    """100% offline Windows SAPI5 TTS (pyttsx3, prefers female Microsoft Zira)."""

    def __init__(self, engine_factory: Optional[Callable[[], object]] = None) -> None:
        self._engine_factory = engine_factory
        self._active_engine: Optional[object] = None
        self._lock = threading.Lock()

    def speak_blocking(
        self,
        text: str,
        rate_percent: int,
        volume_percent: int,
        stop_event: threading.Event,
    ) -> None:
        engine = None
        try:
            if self._engine_factory is not None:
                engine = self._engine_factory()
            else:
                import pyttsx3

                engine = pyttsx3.init()
            with self._lock:
                self._active_engine = engine
            if stop_event.is_set():
                return
            voices = list(engine.getProperty("voices") or [])
            chosen_id = pick_sapi5_female_voice_id(voices)
            if chosen_id:
                engine.setProperty("voice", chosen_id)
            engine.setProperty("rate", _rate_to_sapi5_wpm(rate_percent))
            engine.setProperty("volume", max(0.0, min(1.0, volume_percent / 100.0)))
            engine.say(text)
            engine.runAndWait()
        finally:
            with self._lock:
                self._active_engine = None

    def stop(self) -> None:
        with self._lock:
            engine = self._active_engine
        if engine is not None:
            try:
                engine.stop()
            except Exception:  # noqa: BLE001
                pass


class NaturalTTSAdapter:
    """Drop-in modular TTS manager compatible with existing `LocalTTSService` API."""

    def __init__(
        self,
        settings: Optional[VoiceSettings] = None,
        on_speaking_changed: Optional[Callable[[bool], None]] = None,
        on_play_file: Optional[Callable[[str, float], None]] = None,
        on_stop_audio: Optional[Callable[[], None]] = None,
        edge_engine: Optional[EdgeTTSEngine] = None,
        sapi5_engine: Optional[Sapi5TTSEngine] = None,
    ) -> None:
        self.settings = settings or VoiceSettings()
        self._muted = False
        self._stop_event = threading.Event()
        self._speaking = False
        self._thread: Optional[threading.Thread] = None
        self._on_speaking_changed = on_speaking_changed
        self._on_play_file = on_play_file
        self._on_stop_audio = on_stop_audio
        self.edge = edge_engine or EdgeTTSEngine()
        self.sapi5 = sapi5_engine or Sapi5TTSEngine()
        self.last_used_voice: str = ""
        self.last_error: str = ""

    @property
    def muted(self) -> bool:
        return self._muted

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if self._muted:
            self.stop()

    def update_settings(self, settings: VoiceSettings) -> None:
        self.settings = settings

    def select_voice_for_text(self, text: str) -> tuple[str, str]:
        """Return (engine_name, voice_id) for the detected language."""
        lang = detect_speech_language(text)
        mode = self.settings.engine_mode

        if mode == "sapi5":
            return "sapi5", "sapi5:zira"

        if lang == "hi":
            vid = self.settings.hindi_voice if self.settings.hindi_voice in ALL_VERIFIED_VOICES else "hi-IN-SwaraNeural"
            opt = ALL_VERIFIED_VOICES[vid]
            return opt.engine, opt.voice_id

        # Hinglish & English -> Indian English Neerja neural (or user-chosen English voice)
        vid = self.settings.english_voice if self.settings.english_voice in ALL_VERIFIED_VOICES else "en-IN-NeerjaNeural"
        opt = ALL_VERIFIED_VOICES[vid]
        return opt.engine, opt.voice_id

    def _emit_speaking(self, state: bool) -> None:
        self._speaking = state
        if self._on_speaking_changed is not None:
            try:
                self._on_speaking_changed(state)
            except Exception:  # noqa: BLE001
                pass

    def speak(self, text: str, force_voice_id: Optional[str] = None) -> bool:
        clean = sanitize_for_speech(text)
        if self._muted or not clean:
            return False
        self.stop()
        chunks = split_for_speech(clean, max_chars=420)[:4]  # Prevent runaway 5-min monologues
        if not chunks:
            return False

        self._stop_event = threading.Event()
        stop_ev = self._stop_event
        self.last_error = ""

        def _run() -> None:
            self._emit_speaking(True)
            try:
                for chunk in chunks:
                    if stop_ev.is_set():
                        return
                    if force_voice_id and force_voice_id in ALL_VERIFIED_VOICES:
                        opt = ALL_VERIFIED_VOICES[force_voice_id]
                        engine_name, voice_id = opt.engine, opt.voice_id
                    else:
                        engine_name, voice_id = self.select_voice_for_text(chunk)

                    self.last_used_voice = voice_id
                    used_edge = False

                    if engine_name == "edge_tts" and self._on_play_file is not None:
                        try:
                            mp3 = self.edge.synthesize_to_mp3(
                                chunk,
                                voice_id=voice_id,
                                rate_percent=self.settings.rate_percent,
                                volume_percent=self.settings.volume_percent,
                            )
                            if stop_ev.is_set():
                                return
                            self._on_play_file(str(mp3), max(0.0, min(1.0, self.settings.volume_percent / 100.0)))
                            used_edge = True
                            # Wait proportionally for stop_event or playback completion handled by caller
                            est_sec = max(1.0, min(28.0, len(chunk) / 13.5))
                            if len(chunks) > 1:
                                stop_ev.wait(timeout=est_sec)
                        except Exception as exc:  # noqa: BLE001
                            self.last_error = f"Online neural TTS unavailable ({exc.__class__.__name__}) — offline fallback used."
                            log_safe_error("edge_tts", self.last_error)

                    if not used_edge and not stop_ev.is_set():
                        self.last_used_voice = "sapi5:zira"
                        self.sapi5.speak_blocking(
                            chunk,
                            rate_percent=self.settings.rate_percent,
                            volume_percent=self.settings.volume_percent,
                            stop_event=stop_ev,
                        )
            finally:
                # If online MP3 playback is active for a single chunk, Qt media player clears speaking state!
                if self._on_play_file is None or self.last_used_voice == "sapi5:zira" or stop_ev.is_set():
                    self._emit_speaking(False)

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()
        return True

    def notify_playback_finished(self) -> None:
        self._emit_speaking(False)

    def stop(self) -> None:
        self._stop_event.set()
        if self._on_stop_audio is not None:
            try:
                self._on_stop_audio()
            except Exception:  # noqa: BLE001
                pass
        self.sapi5.stop()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._emit_speaking(False)
