"""Unit tests for the natural female Hindi & English modular TTS adapter."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from core.tts_adapter import (
    ALL_VERIFIED_VOICES,
    EdgeTTSEngine,
    NaturalTTSAdapter,
    Sapi5TTSEngine,
    VoiceSettings,
    detect_speech_language,
    split_for_speech,
)


class _FakeSapi5Engine(Sapi5TTSEngine):
    def __init__(self) -> None:
        super().__init__()
        self.spoken: list[str] = []
        self.stopped = False

    def speak_blocking(self, text: str, rate_percent: int, volume_percent: int, stop_event) -> None:
        self.spoken.append(text)
        time.sleep(0.05)

    def stop(self) -> None:
        self.stopped = True


class _FailingEdgeEngine(EdgeTTSEngine):
    def __init__(self, tmp: Path) -> None:
        super().__init__(cache_dir=tmp)

    def synthesize_to_mp3(self, text: str, voice_id: str, rate_percent: int = 0, volume_percent: int = 95, timeout_sec: float = 10.0) -> Path:
        raise RuntimeError("No internet")


class TTSAdapterTests(unittest.TestCase):
    def test_language_detection_and_voice_verification(self) -> None:
        self.assertEqual(detect_speech_language("नमस्ते, मैं जार्विस हूँ।"), "hi")
        self.assertEqual(detect_speech_language("Namaste bhai, mera notepad khol do"), "hinglish")
        self.assertEqual(detect_speech_language("Please open my calendar and summarize notes."), "en")

        # Verify metadata truthfulness: Zira does NOT claim Hindi support!
        self.assertTrue(ALL_VERIFIED_VOICES["hi-IN-SwaraNeural"].supports_hindi)
        self.assertEqual(ALL_VERIFIED_VOICES["hi-IN-SwaraNeural"].gender, "Female")
        self.assertTrue(ALL_VERIFIED_VOICES["en-IN-NeerjaNeural"].supports_english)
        self.assertFalse(ALL_VERIFIED_VOICES["sapi5:zira"].supports_hindi)

    def test_routing_hindi_english_hinglish_and_offline_mode(self) -> None:
        adapter = NaturalTTSAdapter(settings=VoiceSettings(engine_mode="auto"))
        self.assertEqual(adapter.select_voice_for_text("नमस्ते आप कैसे हैं?"), ("edge_tts", "hi-IN-SwaraNeural"))
        self.assertEqual(adapter.select_voice_for_text("Hello, how are you?"), ("edge_tts", "en-IN-NeerjaNeural"))
        self.assertEqual(adapter.select_voice_for_text("Namaste main theek hoon"), ("edge_tts", "en-IN-NeerjaNeural"))

        adapter.update_settings(VoiceSettings(engine_mode="sapi5"))
        self.assertEqual(adapter.select_voice_for_text("Hello"), ("sapi5", "sapi5:zira"))

    def test_long_text_splitting_respects_devanagari_danda(self) -> None:
        long_hi = "यह पहला वाक्य है। यह दूसरा वाक्य है। " * 20
        chunks = split_for_speech(long_hi, max_chars=220)
        self.assertGreater(len(chunks), 2)
        self.assertTrue(all(len(c) <= 220 for c in chunks))

    def test_graceful_fallback_and_interruption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_sapi = _FakeSapi5Engine()
            events: list[bool] = []
            adapter = NaturalTTSAdapter(
                settings=VoiceSettings(engine_mode="auto"),
                edge_engine=_FailingEdgeEngine(Path(tmp)),
                sapi5_engine=fake_sapi,
                on_play_file=lambda _p, _v: None,
                on_speaking_changed=events.append,
            )
            ok = adapter.speak("Hello, testing fallback voice.")
            self.assertTrue(ok)
            time.sleep(0.25)
            self.assertEqual(adapter.last_used_voice, "sapi5:zira")
            self.assertIn("offline fallback", adapter.last_error.lower())
            self.assertEqual(len(fake_sapi.spoken), 1)

            adapter.stop()
            self.assertTrue(fake_sapi.stopped)


if __name__ == "__main__":
    unittest.main()
