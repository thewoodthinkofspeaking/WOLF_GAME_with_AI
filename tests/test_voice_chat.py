"""Continuous turn-taking uses fake capture/speech and never opens devices."""
from __future__ import annotations

import os
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from whale_pet.ui.voice_chat import VoiceChatController


class Listener(QObject):
    ready = Signal()
    partial = Signal(str)
    utterance = Signal(str)
    error = Signal(str)

    def __init__(self):
        super().__init__()
        self.active = False
        self.calls = []
        self.stops = 0

    def start(self, model, **options):
        self.active = True
        self.calls.append((model, options))
        return True

    def stop(self):
        self.active = False
        self.stops += 1


class Speaker(QObject):
    speaking = Signal(bool)

    def __init__(self):
        super().__init__()
        self.active = False

    def change(self, active):
        self.active = active
        self.speaking.emit(active)


class VoiceChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.listener = Listener()
        self.speaker = Speaker()
        self.allowed = True
        self.control = VoiceChatController(self.listener, self.speaker, lambda: self.allowed)
        self.texts, self.partials, self.errors = [], [], []
        self.control.utterance.connect(self.texts.append)
        self.control.partial.connect(self.partials.append)
        self.control.error.connect(self.errors.append)

    def tearDown(self):
        self.control.stop()
        self.control.deleteLater()
        self.app.processEvents()

    def start(self):
        self.control.start(Path("fake-model"), silence_ms=1300, energy_threshold=600,
                           max_utterance_s=25.0)
        self.listener.ready.emit()

    def resume(self):
        self.control._resume.stop()
        self.control._listen()

    def utter(self, text="你好大肥鱼"):
        self.listener.active = False  # Listener closes the device before delivery.
        self.listener.utterance.emit(text)

    def test_capture_is_opt_in_and_start_passes_parameters(self):
        self.assertEqual(self.listener.calls, [])
        self.assertFalse(self.control.enabled)
        self.start()
        self.assertTrue(self.control.enabled)
        self.assertEqual(self.control.state, "listening")
        self.assertEqual(self.listener.calls, [(Path("fake-model"), {
            "silence_ms": 1300, "energy_threshold": 600, "max_utterance_s": 25.0,
        })])

    def test_partial_is_preview_and_only_final_utterance_submits(self):
        self.start()
        self.listener.partial.emit("你好")
        self.assertEqual(self.texts, [])
        self.assertEqual(self.partials[-1], "你好")
        self.utter()
        self.assertEqual(self.texts, ["你好大肥鱼"])
        self.assertFalse(self.listener.active)
        self.assertEqual(self.control.state, "thinking")
        self.assertEqual(self.partials[-1], "")
        self.listener.utterance.emit("多余的第二句")
        self.assertEqual(len(self.texts), 1)

    def test_entire_reply_synthesis_playback_and_cooldown_exclude_capture(self):
        self.start()
        self.utter()
        self.assertFalse(self.control._resume.isActive())
        self.speaker.change(True)  # Starts at network synthesis, before playback.
        self.control.reply_finished()
        self.assertEqual(self.control.state, "speaking")
        self.assertFalse(self.listener.active)
        self.assertFalse(self.control._resume.isActive())
        self.speaker.change(False)
        self.assertEqual(self.control.state, "cooldown")
        self.assertTrue(self.control._resume.isActive())
        self.assertFalse(self.listener.active)
        self.resume()
        self.assertEqual(len(self.listener.calls), 2)
        self.assertTrue(self.listener.active)

    def test_false_signal_from_say_stop_cannot_reopen_during_reply(self):
        self.start()
        self.utter()
        self.speaker.change(False)
        self.assertEqual(self.control.state, "thinking")
        self.assertFalse(self.control._resume.isActive())
        self.speaker.change(True)
        self.assertFalse(self.listener.active)

    def test_reply_without_tts_still_resumes(self):
        self.start()
        self.utter()
        self.control.reply_finished()
        self.assertEqual(self.control.state, "cooldown")
        self.resume()
        self.assertTrue(self.listener.active)

    def test_manual_text_request_pauses_capture_until_finished(self):
        self.start()
        self.control.request_started()
        self.assertFalse(self.listener.active)
        self.assertEqual(self.control.state, "thinking")
        self.listener.ready.emit()
        self.listener.partial.emit("不应出现")
        self.assertNotIn("不应出现", self.partials)
        self.control.reply_finished()
        self.resume()
        self.assertTrue(self.listener.active)

    def test_stop_invalidates_session_and_cancels_delayed_resume(self):
        self.start()
        generation = self.control.generation
        self.utter()
        self.control.reply_finished()
        self.control.stop()
        self.assertGreater(self.control.generation, generation)
        self.assertFalse(self.listener.active)
        self.assertFalse(self.control._resume.isActive())
        self.resume()
        self.listener.ready.emit()
        self.listener.partial.emit("旧文字")
        self.listener.utterance.emit("旧句子")
        self.assertEqual(self.control.state, "off")
        self.assertEqual(len(self.listener.calls), 1)
        self.assertNotIn("旧句子", self.texts)

    def test_speech_start_during_cooldown_cancels_resume(self):
        self.start()
        self.utter()
        self.control.reply_finished()
        self.speaker.change(True)
        self.assertFalse(self.control._resume.isActive())
        self.resume()
        self.assertEqual(len(self.listener.calls), 1)
        self.assertFalse(self.listener.active)

    def test_context_guard_is_rechecked_when_timer_fires(self):
        self.start()
        self.utter()
        self.control.reply_finished()
        self.allowed = False
        self.resume()
        self.assertFalse(self.control.enabled)
        self.assertFalse(self.listener.active)
        self.assertEqual(len(self.listener.calls), 1)

    def test_empty_recognition_resumes_without_model_request(self):
        self.start()
        self.utter("  ")
        self.assertEqual(self.texts, [])
        self.assertEqual(self.control.state, "cooldown")
        self.resume()
        self.assertTrue(self.listener.active)

    def test_device_or_model_error_disables_loop_instead_of_retrying_forever(self):
        self.start()
        self.listener.error.emit("模拟麦克风断开")
        self.assertEqual(self.errors, ["模拟麦克风断开"])
        self.assertFalse(self.control.enabled)
        self.resume()
        self.assertEqual(len(self.listener.calls), 1)

    def test_start_during_speech_waits_for_speaker_to_finish(self):
        self.speaker.change(True)
        self.control.start(Path("fake-model"))
        self.assertEqual(self.listener.calls, [])
        self.assertEqual(self.control.state, "speaking")
        self.speaker.change(False)
        self.resume()
        self.assertEqual(len(self.listener.calls), 1)

    def test_real_cooldown_timer_resumes_once(self):
        self.start()
        self.utter()
        self.control.reply_finished()
        QTest.qWait(350)
        self.assertEqual(len(self.listener.calls), 1)
        QTest.qWait(450)
        self.assertEqual(len(self.listener.calls), 2)


if __name__ == "__main__":
    unittest.main()
