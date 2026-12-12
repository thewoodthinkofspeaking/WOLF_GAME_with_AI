"""Audio-clock and delayed-model regressions; no microphone or real models."""
from __future__ import annotations

import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from whale_pet.services import voice_input
from whale_pet.services.endpointing import SmartEndpointDetector
from whale_pet.services.voice_input import ContinuousListener
from tests.test_continuous_listener import FakeDevices, FakeInput, FakeSource, FakeRecognizer
from tests.test_vad import pcm


FRAME = b"\0" * 1024


def feed(detector, count, probability):
    for _ in range(count):
        detector.feed(FRAME, probability)


class SmartEndpointStateTests(unittest.TestCase):
    def test_silence_and_isolated_clicks_never_create_turn_candidates(self):
        detector = SmartEndpointDetector()
        for _ in range(30):
            feed(detector, 1, 0.99)
            feed(detector, 12, 0.01)
            self.assertIsNone(detector.candidate_if_ready())
        self.assertFalse(detector.has_speech)
        self.assertFalse(detector.finished)
        self.assertLessEqual(len(detector.audio_window), 256000)

    def test_valid_speech_and_short_pause_need_neural_turn_confirmation(self):
        detector = SmartEndpointDetector()
        feed(detector, 5, 0.9)
        self.assertFalse(detector.has_speech, "160ms不足以越过180ms语音门槛")
        feed(detector, 1, 0.9)
        self.assertTrue(detector.has_speech)
        feed(detector, 12, 0.1)
        self.assertIsNone(detector.candidate_if_ready())
        feed(detector, 1, 0.1)
        candidate = detector.candidate_if_ready()
        self.assertIsNotNone(candidate)
        self.assertEqual(candidate.silence_ms, 416)
        self.assertFalse(detector.resolve(candidate, 0.1, 90))
        self.assertFalse(detector.finished, "未完成句子需保留整轮")
        self.assertIsNone(detector.candidate_if_ready(), "无新增音频时不能重复推理")

    def test_resumed_voice_invalidates_an_already_accepted_model_score(self):
        detector = SmartEndpointDetector()
        feed(detector, 8, 0.9)
        feed(detector, 13, 0.1)
        old = detector.candidate_if_ready()
        feed(detector, 1, 0.9)
        self.assertFalse(detector.resolve(old, 0.99, 100))
        self.assertEqual(detector.stale_predictions, 1)
        feed(detector, 13, 0.1)
        current = detector.candidate_if_ready()
        self.assertTrue(detector.resolve(current, 0.9, 80))
        self.assertEqual(detector.decision_reason, "smart_turn_complete")

    def test_sustained_silence_has_a_bounded_timeout_after_real_speech(self):
        detector = SmartEndpointDetector()
        feed(detector, 6, 0.9)
        feed(detector, 13, 0.1)
        detector.resolve(detector.candidate_if_ready(), 0.05, 100)
        feed(detector, 81, 0.1)
        self.assertTrue(detector.finished)
        self.assertEqual(detector.decision_reason, "silence_timeout")
        self.assertEqual(detector.trailing_silence_ms, 3008)

    def test_continuous_speech_has_maximum_duration_and_eight_second_ring(self):
        detector = SmartEndpointDetector(max_utterance_s=12)
        feed(detector, 300, 0.9)
        self.assertFalse(detector.finished)
        self.assertEqual(len(detector.audio_window), 256000)
        feed(detector, 75, 0.9)
        self.assertTrue(detector.finished)
        self.assertEqual(detector.decision_reason, "max_duration")
        self.assertEqual(len(detector.audio_window), 256000)

    def test_invalid_thresholds_frames_and_probabilities_are_rejected(self):
        for options in ({"vad_threshold": 0}, {"turn_threshold": 1},
                        {"min_pause_ms": 100}, {"turn_timeout_ms": 200},
                        {"vad_threshold": float("nan")}, {"max_utterance_s": 0}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                SmartEndpointDetector(**options)
        detector = SmartEndpointDetector()
        with self.assertRaises(ValueError):
            detector.feed(b"\0" * 3200, 0.9)
        with self.assertRaises(ValueError):
            detector.feed(FRAME, float("nan"))


class FakeVAD:
    def __init__(self):
        self.frames = []
        self.threads = []
        self.forced = None

    def probability(self, frame):
        self.frames.append(len(frame))
        self.threads.append(threading.get_ident())
        if self.forced is not None:
            return self.forced
        return 0.95 if int.from_bytes(frame[:2], "little", signed=True) else 0.05


class FakeTurn:
    def __init__(self, scores=None):
        self.scores = list(scores or [0.9])
        self.windows = []
        self.threads = []
        self.entered = threading.Event()
        self.release = None
        self.fail = False

    def predict(self, audio):
        self.windows.append(audio)
        self.threads.append(threading.get_ident())
        self.entered.set()
        if self.release is not None and len(self.windows) == 1:
            self.release.wait(timeout=3)
        if self.fail:
            raise RuntimeError("PRIVATE_MODEL_INTERNAL_ERROR")
        return self.scores.pop(0) if self.scores else 0.9


class SmartListenerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        FakeDevices.default = FakeInput()
        FakeDevices.inputs = [FakeDevices.default]
        FakeSource.instances = []
        FakeSource.fail_start = False
        self.vad, self.turn = FakeVAD(), FakeTurn()
        self.recognizer = FakeRecognizer()
        for name, value in (("QMediaDevices", FakeDevices), ("QAudioSource", FakeSource)):
            patcher = patch.object(voice_input, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(voice_input, "_create_smart_models", side_effect=lambda *paths: (self.vad, self.turn))
        self.model_factory = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(voice_input, "_create_recognizer", return_value=self.recognizer)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.listener = ContinuousListener()
        self.ready, self.partials, self.utterances, self.errors, self.diagnostics = [], [], [], [], []
        self.listener.ready.connect(lambda: self.ready.append(True))
        self.listener.partial.connect(self.partials.append)
        self.listener.utterance.connect(self.utterances.append)
        self.listener.error.connect(self.errors.append)
        self.listener.diagnostics.connect(self.diagnostics.append)
        self.addCleanup(self.cleanup_listener)

    def wait_for(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.003)
        self.app.processEvents()
        self.assertTrue(predicate(), "异步智能判停未在期限内返回")

    def cleanup_listener(self):
        self.listener.stop()
        if self.turn.release:
            self.turn.release.set()
        self.wait_for(lambda: not self.listener._threads)
        self.listener.deleteLater()
        self.app.processEvents()

    def begin(self, **options):
        self.assertTrue(self.listener.start(Path("mock-asr"), endpoint_mode="smart", **options))
        self.wait_for(lambda: bool(self.ready) or bool(self.errors))
        self.assertEqual(self.errors, [])
        return self.listener._source

    def push(self, data):
        self.listener._device.push(data)

    def speech_and_pause(self):
        self.push(pcm(256, 2000))
        self.wait_for(lambda: bool(self.partials))
        self.push(pcm(416))

    def test_smart_uses_512_sample_frames_off_gui_and_reports_final_decision_once(self):
        source = self.begin(silence_ms=0, energy_threshold=0)
        session = self.listener._session
        self.assertEqual(session.chunk_bytes, 1024)
        self.assertEqual(session.pcm.maxsize * session.chunk_bytes, 102400)
        paths = self.model_factory.call_args.args
        self.assertEqual(paths[0].name, "silero_vad.onnx")
        self.assertEqual(paths[1].name, "smart-turn-v3.2-cpu.onnx")
        self.speech_and_pause()
        self.wait_for(lambda: bool(self.utterances))
        self.assertEqual(self.utterances, ["你好"])
        self.assertEqual(self.vad.frames, [1024] * len(self.vad.frames))
        self.assertTrue(all(worker != threading.get_ident() for worker in self.vad.threads + self.turn.threads))
        self.assertEqual(source.created_thread, self.app.thread())
        self.assertEqual(source.stop_count, 1)
        self.assertEqual(len(self.diagnostics), 1)
        report = self.diagnostics[0]
        self.assertEqual(report["decision_reason"], "smart_turn_complete")
        self.assertEqual(report["turn_probability"], 0.9)
        self.assertEqual(report["silence_wait_ms"], 416)
        self.assertGreaterEqual(report["smart_inference_ms"], 0)
        self.assertFalse(any(key in report for key in ("audio", "pcm", "text", "transcript")))

    def test_negative_turn_keeps_vosk_segments_and_later_speech_in_same_utterance(self):
        self.turn.scores = [0.1, 0.9]
        self.recognizer.accept_first = True
        self.recognizer.final_text = "鲸 鱼"
        self.begin()
        self.speech_and_pause()
        self.wait_for(lambda: len(self.turn.windows) == 1)
        self.assertEqual(self.utterances, [])
        self.assertTrue(self.listener.active)
        self.push(pcm(192, 2000) + pcm(416))
        self.wait_for(lambda: bool(self.utterances))
        self.assertEqual(self.utterances, ["你好鲸鱼"])
        self.assertEqual(self.diagnostics[0]["smart_calls"], 2)

    def test_audio_queued_during_slow_prediction_invalidates_old_result(self):
        self.turn.release = threading.Event()
        self.recognizer.final_text = "完整 后半句"
        self.begin()
        self.speech_and_pause()
        self.wait_for(self.turn.entered.is_set)
        # This is the regression: resumption arrives while synchronous ONNX is
        # blocked. A valid first score must not throw away this pending audio.
        self.push(pcm(256, 2000) + pcm(416))
        self.assertGreater(self.listener._session.pcm.qsize(), 0)
        self.turn.release.set()
        self.wait_for(lambda: bool(self.utterances))
        self.assertEqual(self.utterances, ["完整后半句"])
        self.assertEqual(len(self.turn.windows), 2)
        self.assertEqual(self.diagnostics[0]["stale_predictions"], 1)
        self.assertGreaterEqual(sum(map(len, self.recognizer.chunks)), 42 * 1024)

    def test_negative_turn_eventually_ends_at_sustained_silence_timeout(self):
        self.turn.scores = [0.1] * 10
        self.begin()
        self.speech_and_pause()
        self.wait_for(lambda: len(self.turn.windows) == 1)
        self.push(pcm(2600))
        self.wait_for(lambda: bool(self.utterances))
        self.assertEqual(self.diagnostics[0]["decision_reason"], "silence_timeout")
        self.assertGreaterEqual(self.diagnostics[0]["silence_wait_ms"], 3000)

    def test_silero_probability_not_rms_controls_speech_and_ring_stays_bounded(self):
        self.vad.forced = 0.01
        self.begin()
        for _ in range(10):
            self.push(pcm(1000, 30000))
            self.wait_for(lambda: self.listener._session.pcm.empty())
        self.assertTrue(self.listener.active)
        self.assertEqual(self.recognizer.chunks, [])
        self.assertEqual(self.turn.windows, [])
        self.assertEqual(self.utterances, [])
        self.assertLessEqual(len(self.listener._session.detector.audio_window), 256000)

    def test_smart_maximum_duration_does_not_need_a_pause_or_turn_prediction(self):
        self.begin(max_utterance_s=0.5)
        self.push(pcm(512, 2000))
        self.wait_for(lambda: bool(self.utterances))
        self.assertEqual(self.diagnostics[0]["decision_reason"], "max_duration")
        self.assertEqual(self.turn.windows, [])

    def test_missing_smart_models_close_without_opening_capture_or_falling_back(self):
        self.model_factory.side_effect = voice_input.ASRError("未找到智能判停模型，请先下载。")
        self.listener.start(Path("mock-asr"), endpoint_mode="smart")
        self.wait_for(lambda: bool(self.errors))
        self.assertFalse(self.listener.active)
        self.assertEqual(FakeSource.instances, [])
        self.assertEqual(self.ready, [])
        self.assertEqual(self.diagnostics[0]["decision_reason"], "model_error")

    def test_runtime_model_failure_is_sanitized_and_stops_capture(self):
        self.turn.fail = True
        source = self.begin()
        self.speech_and_pause()
        self.wait_for(lambda: bool(self.errors))
        self.assertFalse(self.listener.active)
        self.assertEqual(source.stop_count, 1)
        self.assertEqual(self.utterances, [])
        self.assertNotIn("PRIVATE", self.errors[0])
        self.assertIn("手动选择基础", self.errors[0])
        self.assertEqual(len(self.diagnostics), 1)

    def test_cancel_during_prediction_discards_late_utterance_and_diagnostics(self):
        self.turn.release = threading.Event()
        source = self.begin()
        self.speech_and_pause()
        self.wait_for(self.turn.entered.is_set)
        self.listener.stop()
        self.turn.release.set()
        self.wait_for(lambda: not self.listener._threads)
        self.assertEqual(source.stop_count, 1)
        self.assertEqual(self.utterances, [])
        self.assertEqual(self.diagnostics, [])
        self.assertEqual(self.errors, [])

    def test_smart_queue_stays_bounded_when_model_hangs(self):
        self.turn.release = threading.Event()
        self.begin()
        self.speech_and_pause()
        self.wait_for(self.turn.entered.is_set)
        session = self.listener._session
        for _ in range(101):
            if not self.listener.active:
                break
            self.push(FRAME)
        self.assertFalse(self.listener.active)
        self.assertTrue(session.cancelled.is_set())
        self.assertEqual(session.pcm.qsize(), 0)
        self.assertEqual(len(self.errors), 1)
        self.turn.release.set()

    def test_odd_device_chunks_are_assembled_into_exact_neural_frames(self):
        self.begin()
        data = pcm(256, 2000) + pcm(416)
        for offset in range(0, len(data), 73):
            self.push(data[offset:offset + 73])
        self.wait_for(lambda: bool(self.utterances))
        self.assertTrue(all(size == 1024 for size in self.vad.frames))
        self.assertEqual(self.utterances, ["你好"])

    def test_invalid_smart_options_fail_before_model_or_device_preparation(self):
        for options in ({"vad_threshold": 2}, {"turn_threshold": float("nan")}, {"turn_timeout_ms": 100}):
            with self.subTest(options=options):
                self.assertFalse(self.listener.start(Path("mock-asr"), endpoint_mode="smart", **options))
        self.model_factory.assert_not_called()
        self.assertEqual(FakeSource.instances, [])


if __name__ == "__main__":
    unittest.main()
