"""Automated unit tests for JARVIS Milestone 6 (offline TTS, PTT STT & privacy guards)."""

from __future__ import annotations

import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path

from core.voice_service import (
    LocalTTSService,
    PushToTalkSTTService,
    VoiceError,
    compute_pcm16_rms,
    discover_vosk_models,
)


class _FakeTTSEngine:
    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.stopped = False

    def setProperty(self, _name: str, _value) -> None:
        pass

    def say(self, text: str) -> None:
        self.spoken.append(text)

    def runAndWait(self) -> None:
        time.sleep(0.05)

    def stop(self) -> None:
        self.stopped = True


class Milestone6Tests(unittest.TestCase):
    def test_compute_pcm16_rms(self) -> None:
        silence = struct.pack("<8h", *([0] * 8))
        loud = struct.pack("<8h", *([12000, -12000] * 4))
        self.assertEqual(compute_pcm16_rms(b""), 0.0)
        self.assertEqual(compute_pcm16_rms(silence), 0.0)
        self.assertGreater(compute_pcm16_rms(loud), 0.5)

    def test_discover_vosk_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            valid = root / "vosk-model-small-en-in-0.4"
            (valid / "conf").mkdir(parents=True)
            invalid = root / "random_folder"
            invalid.mkdir()

            found = discover_vosk_models(root)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].name, "vosk-model-small-en-in-0.4")

    def test_tts_mute_and_speak_callbacks(self) -> None:
        states: list[bool] = []
        engines: list[_FakeTTSEngine] = []

        def factory():
            eng = _FakeTTSEngine()
            engines.append(eng)
            return eng

        tts = LocalTTSService(on_speaking_changed=states.append, engine_factory=factory)

        # Muted refuses to speak
        tts.set_muted(True)
        self.assertFalse(tts.speak("Hello"))
        self.assertEqual(engines, [])

        # Unmuted speaks asynchronously and notifies callbacks
        tts.set_muted(False)
        self.assertTrue(tts.speak("Namaste JARVIS"))
        time.sleep(0.15)
        self.assertEqual(engines[0].spoken, ["Namaste JARVIS"])
        self.assertIn(True, states)
        self.assertEqual(states[-1], False)

    def test_ptt_refuses_when_mic_disabled_or_model_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stt = PushToTalkSTTService(vosk_root=Path(tmp))
            with self.assertRaises(VoiceError) as ctx1:
                stt.listen_once(threading.Event(), mic_enabled=False)
            self.assertIn("permission OFF", str(ctx1.exception))

            with self.assertRaises(VoiceError) as ctx2:
                stt.listen_once(threading.Event(), mic_enabled=True)
            self.assertIn("Vosk", str(ctx2.exception))


if __name__ == "__main__":
    unittest.main()
