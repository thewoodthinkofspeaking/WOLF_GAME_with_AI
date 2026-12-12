"""Synthetic PCM + simulated Qt devices; never opens the real microphone."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtMultimedia import QAudio
from PySide6.QtWidgets import QApplication

from whale_pet.services import voice_input
from whale_pet.services.voice_input import ContinuousListener
from tests.test_vad import pcm


class FakeInput:
    null = False
    supported = True

    def id(self):
        return b"simulated-input"

    def isNull(self):
        return self.null

    def isFormatSupported(self, fmt):
        return self.supported


class FakeDevices(QObject):
    audioInputsChanged = Signal()
    default = FakeInput()
    inputs = []

    @classmethod
    def defaultAudioInput(cls):
        return cls.default

    @classmethod
    def audioInputs(cls):
        return cls.inputs


class FakeStream(QObject):
    readyRead = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data = bytearray()

    def readAll(self):
        result = bytes(self.data)
        self.data.clear()
        return result

    def push(self, data):
        self.data.extend(data)
        self.readyRead.emit()


class FakeSource(QObject):
    stateChanged = Signal(object)
    instances = []
    fail_start = False

    def __init__(self, device, fmt, parent=None):
        super().__init__(parent)
        self.created_thread = QThread.currentThread()
        self.stream = FakeStream(self)
        self.current_error = QAudio.Error.NoError
        self.stop_count = 0
        self.deleted = False
        type(self).instances.append(self)

    def setBufferSize(self, size):
        self.buffer_size = size

    def start(self):
        self.stateChanged.emit(QAudio.State.ActiveState)
        return None if self.fail_start else self.stream

    def stop(self):
        self.stop_count += 1
        self.stateChanged.emit(QAudio.State.StoppedState)

    def error(self):
        return self.current_error

    def deleteLater(self):
        self.deleted = True


class FakeRecognizer:
    def __init__(self):
        self.chunks = []
        self.accept_first = False
        self.block = None
        self.entered = threading.Event()
        self.final_text = "你 好"

    def AcceptWaveform(self, data):
        self.chunks.append(data)
        self.entered.set()
        if self.block:
            self.block.wait(timeout=2)
        return self.accept_first and len(self.chunks) == 1

    def PartialResult(self):
        return json.dumps({"partial": "鲸 鱼" if self.accept_first else "你 好"})

    def Result(self):
        return '{"text":"你 好"}'

    def FinalResult(self):
        return json.dumps({"text": self.final_text})


class ContinuousListenerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        FakeDevices.default = FakeInput()
        FakeDevices.inputs = [FakeDevices.default]
        FakeSource.instances = []
        FakeSource.fail_start = False
        self.recognizer = FakeRecognizer()
        for name, value in (("QMediaDevices", FakeDevices), ("QAudioSource", FakeSource)):
            patcher = patch.object(voice_input, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(voice_input, "_create_recognizer", return_value=self.recognizer)
        self.factory = patcher.start()
        self.addCleanup(patcher.stop)
        self.listener = ContinuousListener()
        self.ready, self.partials, self.utterances, self.errors = [], [], [], []
        self.listener.ready.connect(lambda: self.ready.append(True))
        self.listener.partial.connect(self.partials.append)
        self.listener.utterance.connect(self.utterances.append)
        self.listener.error.connect(self.errors.append)
        self.addCleanup(self.cleanup_listener)

    def wait_for(self, predicate, timeout=2):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertTrue(predicate(), "异步结果未在期限内完成")

    def cleanup_listener(self):
        self.listener.stop()
        if self.recognizer.block:
            self.recognizer.block.set()
        self.wait_for(lambda: not self.listener._threads)
        self.listener.deleteLater()
        self.app.processEvents()

    def begin(self, **options):
        self.assertTrue(self.listener.start(Path("mock-model"), **options))
        self.wait_for(lambda: bool(self.ready) or bool(self.errors))
        self.assertEqual(self.errors, [])
        return self.listener._source

    def push(self, data):
        self.listener._device.push(data)

    def test_constructor_never_opens_microphone_and_start_prepares_off_thread(self):
        self.assertFalse(self.listener.active)
        self.assertEqual(FakeSource.instances, [])
        source = self.begin()
        self.assertTrue(self.listener.active)
        self.assertEqual(source.created_thread, self.app.thread())
        self.assertEqual(self.ready, [True])

    def test_load_does_not_block_gui_and_stop_discards_late_ready(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.factory.side_effect = lambda path, cancel: (release.wait(timeout=1), self.recognizer)[1]
        started = time.monotonic()
        self.assertTrue(self.listener.start(Path("mock-model")))
        self.assertLess(time.monotonic() - started, 0.2)
        self.assertTrue(self.listener.active)
        fired = []
        QTimer.singleShot(0, lambda: fired.append(True))
        self.app.processEvents()
        self.assertEqual(fired, [True])
        self.listener.stop()
        release.set()
        self.wait_for(lambda: not self.listener._threads)
        self.assertEqual(self.ready, [])
        self.assertEqual(FakeSource.instances, [])

    def test_speech_then_silence_emits_one_final_and_closes_capture(self):
        source = self.begin()
        self.push(pcm(300, 2000))
        self.wait_for(lambda: bool(self.partials))
        self.push(pcm(1100))
        self.wait_for(lambda: bool(self.utterances))
        self.assertEqual(self.utterances, ["你好"])
        self.assertFalse(self.listener.active)
        self.assertIsNone(self.listener._source)
        self.assertEqual(source.stop_count, 1)
        self.assertTrue(source.deleted)
        source.stream.push(pcm(2000, 2000))
        self.app.processEvents()
        self.assertEqual(self.utterances, ["你好"])

    def test_vosk_segment_end_and_short_pause_do_not_end_users_utterance(self):
        self.recognizer.accept_first = True
        self.recognizer.final_text = "鲸 鱼"
        self.begin()
        self.push(pcm(300, 2000))
        self.wait_for(lambda: bool(self.partials))
        self.push(pcm(600))
        self.wait_for(lambda: len(self.recognizer.chunks) >= 2)
        self.assertEqual(self.utterances, [])
        self.assertTrue(self.listener.active)
        self.push(pcm(300, 2000))
        self.push(pcm(1100))
        self.wait_for(lambda: bool(self.utterances))
        self.assertEqual(self.utterances, ["你好鲸鱼"])

    def test_silence_and_single_click_never_reach_recognizer_or_submit(self):
        self.begin()
        self.push(pcm(1000))
        self.push(pcm(20, 10000))
        self.push(pcm(1300))
        self.wait_for(lambda: self.listener._session.pcm.empty())
        self.assertTrue(self.listener.active)
        self.assertEqual(self.recognizer.chunks, [])
        self.assertEqual(self.utterances, [])
        self.assertEqual(self.partials, [])

    def test_maximum_utterance_length_submits_without_a_silence(self):
        self.begin(max_utterance_s=0.5)
        self.push(pcm(500, 2000))
        self.wait_for(lambda: bool(self.utterances))
        self.assertEqual(self.utterances, ["你好"])
        self.assertFalse(self.listener.active)

    def test_stop_synchronously_closes_and_ignores_queued_old_results(self):
        source = self.begin()
        old_generation = self.listener._generation
        old_session = self.listener._session
        self.listener._signals.partial.emit(old_generation, "旧中间文字")
        self.listener._signals.utterance.emit(old_generation, "旧句")
        self.listener._signals.error.emit(old_generation, "旧错误")
        self.listener.stop()
        self.assertEqual(source.stop_count, 1)
        self.assertTrue(old_session.cancelled.is_set())
        self.assertFalse(self.listener.active)
        self.app.processEvents()
        self.assertEqual(self.partials, [])
        self.assertEqual(self.utterances, [])
        self.assertEqual(self.errors, [])

    def test_restart_ignores_previous_source_and_previous_result(self):
        old = self.begin()
        generation = self.listener._generation
        self.ready.clear()
        current = self.begin()
        old.current_error = QAudio.Error.IOError
        old.stateChanged.emit(QAudio.State.StoppedState)
        old.stream.push(pcm(2000, 2000))
        self.listener._signals.utterance.emit(generation, "上一轮")
        self.app.processEvents()
        self.assertIs(self.listener._source, current)
        self.assertTrue(self.listener.active)
        self.assertEqual(self.utterances, [])
        self.assertEqual(self.errors, [])

    def test_queue_overload_stops_instead_of_retaining_unbounded_pcm(self):
        self.recognizer.block = threading.Event()
        source = self.begin()
        self.push(pcm(200, 2000))
        self.wait_for(lambda: self.recognizer.entered.is_set())
        session = self.listener._session
        for _ in range(35):
            if not self.listener.active:
                break
            self.push(pcm(100, 2000))
        self.assertFalse(self.listener.active)
        self.assertTrue(session.cancelled.is_set())
        self.assertEqual(session.pcm.qsize(), 0)
        self.assertEqual(source.stop_count, 1)
        self.assertEqual(len(self.errors), 1)

    def test_device_error_removal_and_missing_pcm_all_release_capture(self):
        for cause in ("source_error", "removed", "stalled"):
            with self.subTest(cause=cause):
                self.ready.clear()
                self.errors.clear()
                FakeDevices.inputs = [FakeDevices.default]
                source = self.begin()
                if cause == "source_error":
                    source.current_error = QAudio.Error.IOError
                    source.stateChanged.emit(QAudio.State.IdleState)
                elif cause == "removed":
                    FakeDevices.inputs = []
                    self.listener._devices.audioInputsChanged.emit()
                else:
                    self.listener._last_pcm -= 5
                    self.listener._check_device()
                self.assertFalse(self.listener.active)
                self.assertEqual(source.stop_count, 1)
                self.assertEqual(len(self.errors), 1)

    def test_unavailable_or_unsupported_input_and_failed_start_report_errors(self):
        for cause in ("missing", "format", "start"):
            with self.subTest(cause=cause):
                self.errors.clear()
                FakeDevices.default = FakeInput()
                FakeDevices.inputs = [FakeDevices.default]
                FakeDevices.default.null = cause == "missing"
                FakeDevices.default.supported = cause != "format"
                FakeSource.fail_start = cause == "start"
                self.listener.start(Path("mock-model"))
                self.wait_for(lambda: bool(self.errors))
                self.assertFalse(self.listener.active)
                self.assertIsNone(self.listener._source)

    def test_empty_recognition_finishes_without_reporting_device_failure(self):
        self.recognizer.final_text = ""
        self.begin()
        self.push(pcm(300, 2000) + pcm(1100))
        self.wait_for(lambda: bool(self.utterances))
        self.assertFalse(self.listener.active)
        self.assertEqual(self.utterances, [""])
        self.assertEqual(self.errors, [])

    def test_small_odd_device_chunks_are_merged_before_queueing(self):
        self.begin()
        data = pcm(300, 2000) + pcm(1100)
        for offset in range(0, len(data), 73):
            self.push(data[offset:offset + 73])
        self.wait_for(lambda: bool(self.utterances))
        self.assertEqual(self.utterances, ["你好"])
        self.assertTrue(all(len(chunk) % 3200 == 0 for chunk in self.recognizer.chunks))
        self.assertEqual(self.listener._pending_pcm, bytearray())

    def test_invalid_start_parameters_fail_before_opening_device(self):
        self.assertFalse(self.listener.start(Path("mock-model"), energy_threshold=0))
        self.assertFalse(self.listener.active)
        self.assertEqual(FakeSource.instances, [])
        self.assertEqual(len(self.errors), 1)

    def test_model_failure_is_reported_without_opening_microphone_or_leaking_details(self):
        self.factory.side_effect = RuntimeError("PRIVATE_PROVIDER_BODY")
        self.listener.start(Path("mock-model"))
        self.wait_for(lambda: bool(self.errors))
        self.assertFalse(self.listener.active)
        self.assertEqual(self.ready, [])
        self.assertEqual(FakeSource.instances, [])
        self.assertEqual(len(self.errors), 1)
        self.assertNotIn("PRIVATE", self.errors[0])


class ModelCacheTests(unittest.TestCase):
    def test_missing_model_is_a_real_setup_error_and_cancelled_load_is_not_started(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            model = Path(temp)
            with self.assertRaisesRegex(voice_input.ASRError, "download_asr_model"):
                voice_input._create_recognizer(model, threading.Event())
            (model / "am").mkdir()
            (model / "conf").mkdir()
            (model / "am/final.mdl").touch()
            (model / "conf/model.conf").touch()
            cancelled = threading.Event()
            cancelled.set()
            fake = SimpleNamespace(Model=lambda path: self.fail("取消后不应加载模型"))
            with patch.dict(sys.modules, {"vosk": fake}):
                with self.assertRaises(voice_input._Cancelled):
                    voice_input._create_recognizer(model, cancelled)

    def test_same_model_is_cached_while_each_utterance_gets_own_recognizer(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            model = Path(temp)
            (model / "am").mkdir()
            (model / "conf").mkdir()
            (model / "am/final.mdl").touch()
            (model / "conf/model.conf").touch()
            loads, recognizers = [], []
            fake = SimpleNamespace(SetLogLevel=lambda level: None,
                                   Model=lambda path: loads.append(path) or object(),
                                   KaldiRecognizer=lambda model, rate: recognizers.append(object()) or recognizers[-1])
            with patch.dict(sys.modules, {"vosk": fake}), patch.dict(voice_input._MODEL_CACHE, {}, clear=True):
                first = voice_input._create_recognizer(model, threading.Event())
                second = voice_input._create_recognizer(model, threading.Event())
            self.assertEqual(len(loads), 1)
            self.assertIsNot(first, second)
            self.assertEqual(len(recognizers), 2)


if __name__ == "__main__":
    unittest.main()
