from __future__ import annotations

from array import array
import sys
import unittest

from whale_pet.services.vad import SpeechActivityDetector


def pcm(milliseconds, amplitude=0):
    samples = array("h", [amplitude] * (16000 * milliseconds // 1000))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()


class SpeechActivityDetectorTests(unittest.TestCase):
    def test_pure_silence_never_submits_or_accumulates_pcm(self):
        detector = SpeechActivityDetector()
        for _ in range(300):
            self.assertFalse(detector.feed(pcm(100)))
        self.assertFalse(detector.has_speech)
        self.assertLess(len(detector._pending), detector.frame_bytes)

    def test_short_clicks_separated_by_silence_do_not_become_speech(self):
        detector = SpeechActivityDetector()
        for _ in range(10):
            self.assertFalse(detector.feed(pcm(20, 10000)))
            self.assertFalse(detector.feed(pcm(500)))
        self.assertFalse(detector.has_speech)

    def test_brief_pause_is_kept_until_full_silence_threshold(self):
        detector = SpeechActivityDetector()
        self.assertFalse(detector.feed(pcm(300, 2000)))
        self.assertTrue(detector.has_speech)
        self.assertFalse(detector.feed(pcm(600)))
        self.assertFalse(detector.feed(pcm(300, 2000)))
        self.assertFalse(detector.feed(pcm(1080)))
        self.assertTrue(detector.feed(pcm(20)))
        self.assertTrue(detector.feed(b""), "已经结束的句子不能再触发第二轮")

    def test_speech_is_limited_by_audio_duration_not_wall_clock(self):
        detector = SpeechActivityDetector(max_utterance_s=0.5)
        self.assertFalse(detector.feed(pcm(480, 1000)))
        self.assertTrue(detector.feed(pcm(20, 1000)))

    def test_arbitrary_odd_chunk_boundaries_preserve_frames(self):
        data = pcm(200, 2000) + pcm(1100)
        detector = SpeechActivityDetector()
        for offset in range(0, len(data), 73):
            detector.feed(data[offset:offset + 73])
        self.assertTrue(detector.finished)
        self.assertTrue(detector.has_speech)

    def test_rms_threshold_uses_signed_samples(self):
        detector = SpeechActivityDetector(energy_threshold=500)
        self.assertFalse(detector.feed(pcm(300, 499)))
        self.assertFalse(detector.has_speech)
        self.assertFalse(detector.feed(pcm(200, -1000)))
        self.assertTrue(detector.has_speech)
        self.assertEqual(SpeechActivityDetector.rms(pcm(20, -1000)), 1000)

    def test_invalid_parameters_are_rejected(self):
        for kwargs in ({"silence_ms": 0}, {"energy_threshold": 0},
                       {"max_utterance_s": float("nan")}, {"max_utterance_s": 999}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                SpeechActivityDetector(**kwargs)


if __name__ == "__main__":
    unittest.main()
