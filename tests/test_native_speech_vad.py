from array import array
import math
from pathlib import Path
from random import Random
import unittest
from unittest.mock import patch

from core.native_speech_vad import speech_bounds
from core.speech_input import command_speech_bounds

DLL = Path(__file__).resolve().parents[1] / "core/native/speech_vad.dll"


@unittest.skipUnless(DLL.is_file(), "optional native speech detector has not been built")
class NativeSpeechVADTests(unittest.TestCase):
    def test_matches_numpy_across_bounded_generated_inputs(self):
        random = Random(7381)
        cases = [(bytes(1600), 0), (bytes(32000), 10000)]
        for case in range(80):
            count = random.randrange(4, 180)*320 + random.randrange(320)
            cue = random.randrange(0, count+1)
            base = random.randrange(-8000, 8001)
            noise = random.randrange(0, 180)
            speech_start = random.randrange(0, count)
            speech_end = random.randrange(speech_start, count+1)
            amplitude = random.randrange(0, 1000)
            pcm = array("h", (max(-32768, min(32767, base + random.randrange(-noise, noise+1)
                      + (int(amplitude*math.sin(i*.08)) if speech_start <= i < speech_end else 0)))
                      for i in range(count))).tobytes()
            cases.append((pcm, cue))
        for pcm, cue in cases:
            with self.subTest(length=len(pcm), cue=cue):
                actual = speech_bounds(pcm, cue)
                with patch("core.native_speech_vad._function", return_value=None):
                    expected = command_speech_bounds(pcm, cue)
                self.assertEqual(actual, expected)

    def test_missing_dll_uses_existing_detector(self):
        pcm = bytes(3200)
        with patch("core.native_speech_vad._function", return_value=None):
            self.assertIsNone(command_speech_bounds(pcm, 640))

    def test_decision_threshold_and_extreme_offsets_match_numpy(self):
        for offset in (-32000, -1000, 0, 1000, 32000):
            for amplitude in (30, 31, 32, 33, 34):
                samples = [offset] * 6400
                samples.extend(offset + (amplitude if i % 2 else -amplitude) for i in range(3200))
                samples.extend([offset] * 1600)
                pcm = array("h", samples).tobytes()
                with patch("core.native_speech_vad._function", return_value=None):
                    expected = command_speech_bounds(pcm, 6400)
                self.assertEqual(speech_bounds(pcm, 6400), expected, (offset, amplitude))
