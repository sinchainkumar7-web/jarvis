"""Offline Voice Service for JARVIS (Milestone 6): TTS + Push-to-Talk STT.

PRIVACY & SAFETY GUARANTEES:
- ZERO covert recording or hidden background listening.
- Microphone is ONLY opened when the user explicitly clicks Push-to-Talk.
- Recognized text is returned to the editable chat input box (NEVER auto-executed).
- Mute & Emergency Stop immediately halt speaking and close the microphone.
- TTS uses Windows built-in offline SAPI5 voices (0 MB download, 0 bytes uploaded).
"""

from __future__ import annotations

import json
import math
import struct
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

RECOMMENDED_VOSK_DIR = Path(r"D:\JARVIS_Models\vosk")
SAMPLE_RATE = 16000


class VoiceError(Exception):
    """Safe, user-friendly voice subsystem error."""


@dataclass(frozen=True)
class VoiceStatus:
    tts_available: bool
    tts_voices: list[str]
    mic_count: int
    vosk_models: list[str]


def compute_pcm16_rms(pcm_bytes: bytes) -> float:
    """Compute normalized audio energy [0.0 .. 1.0] from 16-bit signed mono PCM."""
    if not pcm_bytes or len(pcm_bytes) < 2:
        return 0.0
    sample_count = len(pcm_bytes) // 2
    samples = struct.unpack(f"<{sample_count}h", pcm_bytes[: sample_count * 2])
    mean_sq = sum(s * s for s in samples) / sample_count
    rms = math.sqrt(mean_sq) / 32768.0
    # Boost gentle speech slightly for responsive UI meters & future avatar lip-sync.
    return min(1.0, rms * 4.5)


def discover_vosk_models(base_dir: Path = RECOMMENDED_VOSK_DIR) -> list[Path]:
    """Find extracted Vosk model folders (must contain 'am' or 'conf' subfolder)."""
    found: list[Path] = []
    if not base_dir.exists():
        return found
    for child in sorted(base_dir.iterdir()):
        if child.is_dir() and ((child / "conf").exists() or (child / "am").exists()):
            found.append(child)
    return found


def get_vosk_setup_instructions() -> str:
    return (
        "Offline Voice Input (Hindi / Hinglish / Indian English) ke liye chhota Vosk model D: drive par rakhein:\n\n"
        f"1) Folder banayein: {RECOMMENDED_VOSK_DIR}\n"
        "2) Free model download karein (https://alphacephei.com/vosk/models):\n"
        "   • Indian English / Hinglish: vosk-model-small-en-in-0.4 (~36 MB)\n"
        "   • Hindi: vosk-model-small-hi-0.22 (~42 MB)\n"
        f"3) Zip extract karke folder ko '{RECOMMENDED_VOSK_DIR}' ke andar rakhein.\n"
        "4) Phir JARVIS me '🎤 Speak' button dabayein (bilkul offline kaam karega!)."
    )


def detect_voice_status(vosk_dir: Path = RECOMMENDED_VOSK_DIR) -> VoiceStatus:
    tts_ok = False
    voices: list[str] = []
    try:
        import pyttsx3

        engine = pyttsx3.init()
        voices = [str(v.name) for v in (engine.getProperty("voices") or [])]
        tts_ok = True
    except Exception:  # noqa: BLE001
        tts_ok = False

    mic_count = 0
    try:
        import sounddevice as sd

        mic_count = sum(1 for d in sd.query_devices() if d.get("max_input_channels", 0) > 0)
    except Exception:  # noqa: BLE001
        mic_count = 0

    models = [p.name for p in discover_vosk_models(vosk_dir)]
    return VoiceStatus(
        tts_available=tts_ok,
        tts_voices=voices,
        mic_count=mic_count,
        vosk_models=models,
    )


class LocalTTSService:
    """Thread-safe offline Text-to-Speech using Windows SAPI5 (pyttsx3)."""

    def __init__(
        self,
        rate: int = 175,
        on_speaking_changed: Optional[Callable[[bool], None]] = None,
        engine_factory: Optional[Callable[[], object]] = None,
    ) -> None:
        self._rate = rate
        self._muted = False
        self._stop_event = threading.Event()
        self._speaking = False
        self._lock = threading.Lock()
        self._active_engine: Optional[object] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._on_speaking_changed = on_speaking_changed
        self._engine_factory = engine_factory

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

    def _emit_speaking(self, state: bool) -> None:
        self._speaking = state
        if self._on_speaking_changed is not None:
            try:
                self._on_speaking_changed(state)
            except Exception:  # noqa: BLE001
                pass

    def speak(self, text: str) -> bool:
        """Speak text asynchronously on a fresh thread. Returns False if muted/empty."""
        clean = " ".join((text or "").strip().split())
        if self._muted or not clean:
            return False
        # Stop any previous speech before starting new utterance.
        self.stop()
        # Keep spoken output concise so long answers don't drone endlessly.
        utterance = clean[:700]
        self._stop_event = threading.Event()
        stop_ev = self._stop_event

        def _run() -> None:
            self._emit_speaking(True)
            engine = None
            try:
                if self._engine_factory is not None:
                    engine = self._engine_factory()
                else:
                    import pyttsx3

                    engine = pyttsx3.init()
                with self._lock:
                    self._active_engine = engine
                if stop_ev.is_set():
                    return
                engine.setProperty("rate", self._rate)
                engine.say(utterance)
                engine.runAndWait()
            except Exception:  # noqa: BLE001
                pass
            finally:
                with self._lock:
                    self._active_engine = None
                self._emit_speaking(False)

        self._worker_thread = threading.Thread(target=_run, daemon=True)
        self._worker_thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            engine = self._active_engine
        if engine is not None:
            try:
                engine.stop()
            except Exception:  # noqa: BLE001
                pass
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=0.5)
        self._emit_speaking(False)


class PushToTalkSTTService:
    """Explicit Push-to-Talk offline recognizer using sounddevice + Vosk."""

    def __init__(
        self,
        model_dir: Optional[Path] = None,
        vosk_root: Path = RECOMMENDED_VOSK_DIR,
    ) -> None:
        self._model_dir = model_dir
        self._vosk_root = vosk_root

    def resolve_model_dir(self) -> Optional[Path]:
        if self._model_dir is not None and self._model_dir.exists():
            return self._model_dir
        models = discover_vosk_models(self._vosk_root)
        return models[0] if models else None

    def listen_once(
        self,
        stop_event: threading.Event,
        idle_timeout_seconds: float = 30.0,
        max_total_seconds: float = 300.0,
        voice_threshold: float = 0.08,
        on_level: Optional[Callable[[float], None]] = None,
        on_partial: Optional[Callable[[str], None]] = None,
        on_idle_remaining: Optional[Callable[[int], None]] = None,
        on_silence_timeout: Optional[Callable[[], None]] = None,
        mic_enabled: bool = True,
    ) -> str:
        """Open microphone until stop_event is set OR idle_timeout_seconds pass with NO voice.

        Keeps listening continuously as long as speech/voice activity keeps arriving.
        """
        if not mic_enabled:
            raise VoiceError("Microphone permission OFF hai. Pehle 'Mic Allowed' enable karein.")

        model_path = self.resolve_model_dir()
        if model_path is None:
            raise VoiceError(
                "Offline speech model (Vosk) abhi D: drive par nahi mila.\n\n"
                + get_vosk_setup_instructions()
            )

        try:
            import sounddevice as sd
            from vosk import KaldiRecognizer, Model
        except ImportError as exc:
            raise VoiceError("Voice packages (sounddevice/vosk) missing hain.") from exc

        try:
            model = Model(str(model_path))
            recognizer = KaldiRecognizer(model, SAMPLE_RATE)
        except Exception as exc:  # noqa: BLE001
            raise VoiceError(f"Vosk model load fail hua: {exc.__class__.__name__}") from exc

        final_parts: list[str] = []
        last_partial = ""
        block_size = 4000  # ~0.25s chunks for responsive Stop & level meter
        last_voice_elapsed = 0.0
        last_reported_remaining = -1
        timed_out_silence = False

        try:
            with sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=block_size,
                dtype="int16",
                channels=1,
            ) as stream:
                elapsed = 0.0
                chunk_sec = block_size / float(SAMPLE_RATE)
                while not stop_event.is_set() and elapsed < max_total_seconds:
                    data, _overflow = stream.read(block_size)
                    pcm = bytes(data)
                    level = compute_pcm16_rms(pcm)
                    if on_level is not None:
                        on_level(level)

                    heard_voice = level >= voice_threshold
                    if recognizer.AcceptWaveform(pcm):
                        parsed = json.loads(recognizer.Result())
                        txt = str(parsed.get("text") or "").strip()
                        if txt:
                            final_parts.append(txt)
                            heard_voice = True
                    else:
                        partial = json.loads(recognizer.PartialResult())
                        p_txt = str(partial.get("partial") or "").strip()
                        if p_txt:
                            heard_voice = True
                            if p_txt != last_partial:
                                last_partial = p_txt
                                if on_partial is not None:
                                    on_partial(p_txt)

                    elapsed += chunk_sec
                    if heard_voice:
                        last_voice_elapsed = elapsed
                        if on_idle_remaining is not None and last_reported_remaining != int(idle_timeout_seconds):
                            last_reported_remaining = int(idle_timeout_seconds)
                            on_idle_remaining(last_reported_remaining)
                    else:
                        idle_for = elapsed - last_voice_elapsed
                        remaining = max(0, int(math.ceil(idle_timeout_seconds - idle_for)))
                        if on_idle_remaining is not None and remaining != last_reported_remaining:
                            last_reported_remaining = remaining
                            on_idle_remaining(remaining)
                        if idle_for >= idle_timeout_seconds:
                            timed_out_silence = True
                            break
        except Exception as exc:  # noqa: BLE001
            raise VoiceError(f"Microphone error: {exc.__class__.__name__}. Mic connected hai ya nahi check karein.") from exc

        tail = json.loads(recognizer.FinalResult())
        tail_txt = str(tail.get("text") or "").strip()
        if tail_txt:
            final_parts.append(tail_txt)

        result = " ".join(final_parts).strip() or last_partial
        if timed_out_silence and not result and on_silence_timeout is not None:
            on_silence_timeout()
        return result
