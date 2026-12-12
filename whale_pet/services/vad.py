"""Small PCM16 RMS endpoint detector; no audioop, NumPy, or cloud service."""
from __future__ import annotations

from array import array
import math
import sys


class SpeechActivityDetector:
    """Detect a whole utterance from 16 kHz, mono, little-endian PCM16.

    A few high-energy frames are insufficient to submit a click. Once speech
    starts, short pauses stay in the same utterance. Times use audio samples,
    not the worker's processing speed.
    """

    def __init__(self, silence_ms=1100, energy_threshold=450, max_utterance_s=30.0,
                 min_speech_ms=180, frame_ms=20):
        values = (silence_ms, energy_threshold, max_utterance_s, min_speech_ms, frame_ms)
        if any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in values):
            raise ValueError("语音判停参数需要为有效数字。")
        if not 200 <= silence_ms <= 10000 or not 1 <= energy_threshold <= 32767:
            raise ValueError("静音判停需要为200至10000毫秒，音量阈值需要为1至32767。")
        if not 0.3 <= max_utterance_s <= 120 or min_speech_ms <= 0 or frame_ms != 20:
            raise ValueError("单句最长时间需要为0.3至120秒。")
        self.silence_ms = float(silence_ms)
        self.energy_threshold = float(energy_threshold)
        self.max_utterance_ms = float(max_utterance_s) * 1000
        self.min_speech_ms = float(min_speech_ms)
        self.frame_ms = 20
        self.frame_bytes = 16000 * 2 * self.frame_ms // 1000
        self.has_speech = False
        self.finished = False
        self.elapsed_ms = 0
        self.voiced_ms = 0
        self.trailing_silence_ms = 0
        self._candidate_ms = 0
        self._candidate_elapsed_ms = 0
        self._candidate_gap_ms = 0
        self._pending = bytearray()

    @staticmethod
    def rms(pcm: bytes) -> float:
        samples = array("h")
        samples.frombytes(pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        return math.sqrt(sum(sample * sample for sample in samples) / len(samples)) if samples else 0.0

    def feed(self, pcm: bytes) -> bool:
        """Return True once the valid utterance ends; tolerate arbitrary chunks."""
        if self.finished:
            return True
        self._pending.extend(pcm)
        while len(self._pending) >= self.frame_bytes:
            frame = bytes(self._pending[:self.frame_bytes])
            del self._pending[:self.frame_bytes]
            voiced = self.rms(frame) >= self.energy_threshold
            if not self.has_speech:
                if voiced:
                    self._candidate_ms += self.frame_ms
                    self._candidate_elapsed_ms += self.frame_ms
                    self._candidate_gap_ms = 0
                elif self._candidate_ms:
                    self._candidate_gap_ms += self.frame_ms
                    self._candidate_elapsed_ms += self.frame_ms
                    if self._candidate_gap_ms >= 300:
                        self._candidate_ms = self._candidate_elapsed_ms = self._candidate_gap_ms = 0
                if self._candidate_ms < self.min_speech_ms:
                    continue
                self.has_speech = True
                self.voiced_ms = self._candidate_ms
                self.elapsed_ms = self._candidate_elapsed_ms
                self.trailing_silence_ms = 0
            else:
                self.elapsed_ms += self.frame_ms
                if voiced:
                    self.voiced_ms += self.frame_ms
                    self.trailing_silence_ms = 0
                else:
                    self.trailing_silence_ms += self.frame_ms
            if self.trailing_silence_ms >= self.silence_ms or self.elapsed_ms >= self.max_utterance_ms:
                self.finished = True
                self._pending.clear()
                break
        return self.finished
