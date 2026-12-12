"""Audio-clock turn state, independent of Qt, ASR and ONNX runtimes.

Silero supplies frame probabilities; SmartTurn only confirms a candidate after
a short pause.  A prediction never owns the utterance: newer voiced frames
invalidate its token before the worker is allowed to commit it.
"""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class TurnCandidate:
    serial: int
    speech_revision: int
    silence_ms: float


class SmartEndpointDetector:
    frame_bytes = 1024  # 512 samples / 32 ms at 16 kHz PCM16 mono
    frame_ms = 32.0
    window_bytes = 16000 * 2 * 8

    def __init__(self, *, vad_threshold=0.5, turn_threshold=0.5,
                 min_pause_ms=400, turn_timeout_ms=3000,
                 max_utterance_s=30.0, min_speech_ms=180):
        values = (vad_threshold, turn_threshold, min_pause_ms, turn_timeout_ms,
                  max_utterance_s, min_speech_ms)
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
            raise ValueError("智能判停参数需要为有效数字。")
        if not 0 < vad_threshold < 1 or not 0 < turn_threshold < 1:
            raise ValueError("智能判停概率阈值需要在 0 与 1 之间。")
        if not 128 <= min_pause_ms <= 3000 or not min_pause_ms <= turn_timeout_ms <= 10000:
            raise ValueError("短暂停顿需要为128至3000毫秒，兜底静音不能短于该时间。")
        if not 0.3 <= max_utterance_s <= 120 or not 128 <= min_speech_ms <= 500:
            raise ValueError("发言时长或最短有效语音参数无效。")
        self.vad_threshold = float(vad_threshold)
        self.turn_threshold = float(turn_threshold)
        self.min_pause_ms = float(min_pause_ms)
        self.turn_timeout_ms = float(turn_timeout_ms)
        self.max_utterance_ms = float(max_utterance_s) * 1000
        self.min_speech_ms = float(min_speech_ms)
        self.has_speech = False
        self.finished = False
        self.decision_reason = ""
        self.elapsed_ms = 0.0
        self.voiced_ms = 0.0
        self.trailing_silence_ms = 0.0
        self.turn_probability = None
        self.smart_inference_ms = 0.0
        self.smart_inference_total_ms = 0.0
        self.smart_calls = 0
        self.stale_predictions = 0
        self._candidate_voice_ms = 0.0
        self._candidate_elapsed_ms = 0.0
        self._candidate_gap_ms = 0.0
        self._speech_revision = 0
        self._serial = 0
        self._next_check_at = self.min_pause_ms
        self._window = bytearray()

    @property
    def audio_window(self) -> bytes:
        return bytes(self._window)

    def feed(self, pcm: bytes, speech_probability: float) -> bool:
        """Consume exactly one Silero frame, returning only hard safety ends."""
        if len(pcm) != self.frame_bytes:
            raise ValueError("智能判停需要精确的512采样音频帧。")
        if type(speech_probability) not in (int, float) or not math.isfinite(speech_probability) or not 0 <= speech_probability <= 1:
            raise ValueError("语音活动概率无效。")
        if self.finished:
            return True
        self._window.extend(pcm)
        if len(self._window) > self.window_bytes:
            del self._window[:-self.window_bytes]
        voiced = speech_probability >= self.vad_threshold
        if voiced:
            self._speech_revision += 1
            self._next_check_at = self.min_pause_ms
        if not self.has_speech:
            if voiced:
                self._candidate_voice_ms += self.frame_ms
                self._candidate_elapsed_ms += self.frame_ms
                self._candidate_gap_ms = 0.0
            elif self._candidate_voice_ms:
                self._candidate_elapsed_ms += self.frame_ms
                self._candidate_gap_ms += self.frame_ms
                if self._candidate_gap_ms >= 300:
                    self._candidate_voice_ms = self._candidate_elapsed_ms = self._candidate_gap_ms = 0.0
            if self._candidate_voice_ms < self.min_speech_ms:
                return False
            self.has_speech = True
            self.voiced_ms = self._candidate_voice_ms
            self.elapsed_ms = self._candidate_elapsed_ms
            self.trailing_silence_ms = 0.0
        else:
            self.elapsed_ms += self.frame_ms
            if voiced:
                self.voiced_ms += self.frame_ms
                self.trailing_silence_ms = 0.0
            else:
                self.trailing_silence_ms += self.frame_ms
        if self.elapsed_ms >= self.max_utterance_ms:
            self.finished, self.decision_reason = True, "max_duration"
        elif self.trailing_silence_ms >= self.turn_timeout_ms:
            self.finished, self.decision_reason = True, "silence_timeout"
        return self.finished

    def candidate_if_ready(self) -> TurnCandidate | None:
        if self.finished or not self.has_speech or self.trailing_silence_ms < self._next_check_at:
            return None
        self._serial += 1
        # A negative result may be checked again after another short pause.
        # No repeated inference occurs while waiting for the next PCM frame.
        self._next_check_at = self.trailing_silence_ms + self.min_pause_ms
        return TurnCandidate(self._serial, self._speech_revision, self.trailing_silence_ms)

    def resolve(self, candidate: TurnCandidate, probability: float, inference_ms: float) -> bool:
        """Call only after processing all PCM queued during model inference."""
        if type(probability) not in (int, float) or not math.isfinite(probability) or not 0 <= probability <= 1:
            raise ValueError("轮次完成概率无效。")
        self.turn_probability = float(probability)
        self.smart_inference_ms = round(float(inference_ms), 3)
        self.smart_inference_total_ms += float(inference_ms)
        self.smart_calls += 1
        if self.finished or candidate.serial != self._serial or candidate.speech_revision != self._speech_revision:
            self.stale_predictions += 1
            return self.finished
        if probability >= self.turn_threshold and self.trailing_silence_ms >= self.min_pause_ms:
            self.finished, self.decision_reason = True, "smart_turn_complete"
        return self.finished

    def diagnostics(self, reason: str | None = None) -> dict:
        """Timing and decisions only; deliberately excludes audio and ASR text."""
        return {
            "endpoint_mode": "smart",
            "decision_reason": reason or self.decision_reason,
            "turn_probability": self.turn_probability,
            "smart_inference_ms": self.smart_inference_ms,
            "smart_inference_total_ms": round(self.smart_inference_total_ms, 3),
            "smart_calls": self.smart_calls,
            "stale_predictions": self.stale_predictions,
            "silence_wait_ms": self.trailing_silence_ms,
            "speech_ms": self.voiced_ms,
            "utterance_ms": self.elapsed_ms,
        }
