"""Automated unit tests for JARVIS Milestone 7 (lip-sync envelope & 2D talking avatar)."""

from __future__ import annotations

import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from core.lip_sync import (
    amplitude_to_viseme,
    build_text_lip_sync_envelope,
    extract_wav_lip_sync_envelope,
)


def _write_test_wav(path: Path, samples: list[int], rate: int = 16000) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))


class Milestone7Tests(unittest.TestCase):
    def test_amplitude_to_viseme_buckets(self) -> None:
        self.assertEqual(amplitude_to_viseme(0.0), 0)
        self.assertEqual(amplitude_to_viseme(0.15), 1)
        self.assertEqual(amplitude_to_viseme(0.45), 2)
        self.assertEqual(amplitude_to_viseme(0.95), 3)

    def test_extract_wav_lip_sync_envelope_real_pcm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "speech.wav"
            # First half silence, second half loud sine wave
            silent = [0] * 1600
            loud = [int(20000 * math.sin(i * 0.25)) for i in range(1600)]
            _write_test_wav(wav_path, silent + loud)

            env = extract_wav_lip_sync_envelope(wav_path, frame_ms=40)
            self.assertGreaterEqual(len(env), 4)
            self.assertEqual(env[0], 0.0)
            self.assertGreater(env[-1], 0.8)

    def test_build_text_lip_sync_envelope(self) -> None:
        env = build_text_lip_sync_envelope("Namaste! Main JARVIS hoon.")
        self.assertGreater(len(env), 10)
        self.assertIn(0.0, env)
        self.assertGreater(max(env), 0.7)
        self.assertEqual(build_text_lip_sync_envelope("   "), [])


if __name__ == "__main__":
    unittest.main()
