"""Continuous-voice window integration, without devices, network, or config writes."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from tests.test_mode_switch import MockRecorder, MockSpeaker
from whale_pet.config import Settings
from whale_pet.game import GameEngine
from whale_pet.services.conversation import Reply
from whale_pet.ui.main_window import MainWindow


class FakeContinuousListener(QObject):
    ready = Signal()
    partial = Signal(str)
    utterance = Signal(str)
    error = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active = False
        self.starts = []
        self.stop_count = 0

    def start(self, model_path, **options):
        self.starts.append((Path(model_path), options))
        self.active = True

    def stop(self):
        self.active = False
        self.stop_count += 1


class StatefulSpeaker(MockSpeaker):
    def say(self, text):
        super().say(text)
        self.active = True
        self.speaking.emit(True)
        return True

    def stop(self):
        was_active = self.active
        super().stop()
        if was_active:
            self.speaking.emit(False)


class StatefulRecorder(MockRecorder):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.started = []

    def start(self, path):
        self.started.append(Path(path))
        self.active = True

    def stop(self):
        if self.active:
            self.active = False
            self.stopped.emit(str(self.result_path))


class VoiceChatWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp, \
             patch("whale_pet.ui.main_window.Speaker", StatefulSpeaker), \
             patch("whale_pet.ui.main_window.Recorder", StatefulRecorder), \
             patch("whale_pet.ui.main_window.ContinuousListener", FakeContinuousListener), \
             patch.object(MainWindow, "_setup_tray", lambda self: setattr(self, "tray", None)), \
             patch.object(Settings, "save") as save:
            settings = Settings(asr_model_path=temp, voice_enabled=True)
            window = MainWindow(settings)
            # ASR callbacks remove their input file. Never point the fake at a
            # real runtime recording that belongs to the developer.
            window.recorder.result_path = Path(temp) / "mock-recording.wav"
            pending = []
            window._run = lambda fn, callback, error=None: pending.append((fn, callback, error))
            try:
                yield window, pending, Path(temp), save
            finally:
                if not window.closed:
                    window.close()
                window.deleteLater()
                self.app.processEvents()

    def listen(self, window):
        window.toggle_voice_chat()
        window.listener.ready.emit()
        self.assertTrue(window.voice_chat.enabled)
        self.assertTrue(window.listener.active)
        self.assertEqual(window.voice_chat.state, "listening")

    @staticmethod
    def reply(text="收到，这是本轮回应。", user="你好鲸鱼娘"):
        return Reply(text, "happy", {"role": "user", "content": user})

    def test_voice_auto_submit_keeps_draft_and_pending_image_private(self):
        with self.window() as (window, pending, temp, save):
            picture = temp / "private-pending-image.png"
            pixmap = QPixmap(4, 4)
            pixmap.fill(Qt.GlobalColor.blue)
            self.assertTrue(pixmap.save(str(picture)))
            window.attach_image(picture)
            window.input.setPlainText("这是一段还没打完、没有发送的草稿。")
            self.listen(window)
            window.listener.partial.emit("<b>正在识别的文字</b>")
            self.assertIn("<b>", window.voice_preview.text())
            self.assertEqual(window.voice_preview.textFormat(), Qt.TextFormat.PlainText)
            window.listener.utterance.emit("你好鲸鱼娘")
            self.assertEqual(len(pending), 1)
            self.assertTrue(window.busy)
            self.assertEqual(window.input.toPlainText(), "这是一段还没打完、没有发送的草稿。")
            self.assertEqual(window.attachment, picture)
            self.assertNotIn(picture.name, window.transcript.toPlainText())
            with patch("whale_pet.ui.main_window.respond", return_value=self.reply()) as respond:
                pending[0][0]()
                self.assertEqual(respond.call_args.args[2], "你好鲸鱼娘")
                self.assertIsNone(respond.call_args.args[3], "连续语音只能提交文字，不能偷偷附带图片")
            save.assert_not_called()

    def test_request_and_tts_hold_microphone_until_reply_and_cooldown(self):
        with self.window() as (window, pending, _, _):
            self.listen(window)
            start_count = len(window.listener.starts)
            window.listener.utterance.emit("我今天想学 Python")
            self.assertTrue(window.busy)
            self.assertFalse(window.listener.active)
            self.assertEqual(window.voice_chat.state, "thinking")
            window.listener.utterance.emit("迟到的第二个结果")
            self.assertEqual(len(pending), 1)
            pending[0][1](self.reply())
            self.assertFalse(window.busy)
            self.assertTrue(window.speaker.active)
            self.assertFalse(window.listener.active)
            self.assertFalse(window.voice_chat._resume.isActive())
            self.assertEqual(window.voice_chat.state, "speaking")
            window.speaker.stop()
            self.assertEqual(window.voice_chat.state, "cooldown")
            self.assertTrue(window.voice_chat._resume.isActive())
            self.assertFalse(window.listener.active)
            window.voice_chat._resume.stop()
            window.voice_chat._resume.timeout.emit()
            self.assertEqual(len(window.listener.starts), start_count + 1)
            self.assertTrue(window.listener.active)

    def test_stopping_voice_keeps_late_model_reply_text_only(self):
        with self.window() as (window, pending, _, _):
            self.listen(window)
            window.listener.utterance.emit("问一个需要思考的问题")
            old_generation = window.voice_chat.generation
            window.toggle_voice_chat()
            self.assertFalse(window.voice_chat.enabled)
            self.assertFalse(window.listener.active)
            self.assertGreater(window.voice_chat.generation, old_generation)
            pending[0][1](self.reply("这个旧请求仍可显示文字，但不能突然说话。"))
            self.assertIn("这个旧请求仍可显示文字", window.transcript.toPlainText())
            self.assertEqual(window.speaker.spoken, [])
            self.assertFalse(window.voice_chat._resume.isActive())
            self.assertFalse(window.listener.active)
            self.assertFalse(window.game._input_paused)
            self.assertTrue(window.game.auto_check.isChecked())

    def test_changing_to_game_stops_voice_and_restores_game_auto_preference(self):
        for previous_auto in (True, False):
            with self.subTest(previous_auto=previous_auto), self.window() as (window, _, _, _):
                window.game.auto_check.setChecked(previous_auto)
                self.listen(window)
                self.assertTrue(window.game._input_paused)
                self.assertFalse(window.game.auto_check.isChecked())
                window.tabs.setCurrentIndex(1)
                self.assertFalse(window.voice_chat.enabled)
                self.assertFalse(window.listener.active)
                self.assertFalse(window.voice_chat._resume.isActive())
                self.assertFalse(window.game._input_paused)
                self.assertEqual(window.game.auto_check.isChecked(), previous_auto)

    def test_settings_save_stops_voice_without_writing_config(self):
        with self.window() as (window, _, _, save):
            self.listen(window)
            # Test the real preference signal path, while the persistence seam
            # is patched so the developer's local configuration stays untouched.
            self.assertTrue(window.preferences.save_settings())
            save.assert_called_once_with()
            self.assertFalse(window.voice_chat.enabled)
            self.assertFalse(window.listener.active)
            self.assertFalse(window.game._input_paused)
            self.assertTrue(window.game.auto_check.isChecked())

    def test_manual_recording_handoff_releases_game_pause_after_asr(self):
        with self.window() as (window, pending, temp, _):
            self.listen(window)
            window.toggle_recording()
            self.assertFalse(window.voice_chat.enabled)
            self.assertFalse(window.listener.active)
            self.assertTrue(window.recorder.active)
            self.assertTrue(window.game._input_paused)
            self.assertFalse(window.game.auto_check.isChecked())
            window.toggle_recording()
            self.assertTrue(window.transcribing)
            self.assertFalse(window.recorder.active)
            self.assertEqual(len(pending), 1)
            self.assertTrue(window.game._input_paused)
            pending[0][1]("这是手动录音草稿，仍需确认。")
            self.assertFalse(window.transcribing)
            self.assertFalse(window.game._input_paused)
            self.assertTrue(window.game.auto_check.isChecked())
            self.assertEqual(window.input.toPlainText(), "这是手动录音草稿，仍需确认。")
            self.assertEqual(len(pending), 1, "手动录音不能自动发起聊天请求")
            self.assertFalse(window.voice_chat.enabled)

    def test_listener_error_releases_game_pause_and_does_not_restart(self):
        with self.window() as (window, _, _, _):
            self.listen(window)
            window.listener.error.emit("模拟麦克风已被拔出")
            self.assertFalse(window.voice_chat.enabled)
            self.assertFalse(window.listener.active)
            self.assertFalse(window.voice_chat._resume.isActive())
            self.assertFalse(window.game._input_paused)
            self.assertTrue(window.game.auto_check.isChecked())
            self.assertIn("麦克风已被拔出", window.status.text())

    def test_game_manual_speech_only_fills_draft_never_submits_a_night_action(self):
        with self.window() as (window, pending, _, _):
            window.tabs.setCurrentIndex(1)
            window.game.game = GameEngine()
            window.game.game.start({1: "wolf", 2: "seer", 3: "villager", 4: "villager", 5: "villager", 6: "villager"})
            window.game._refresh()
            before = window.game.game.state
            window.toggle_recording()
            window.toggle_recording()
            pending[0][1]("我要投票给2号")
            self.assertEqual(window.game.speech_input.toPlainText(), "我要投票给2号")
            self.assertEqual(window.game.game.state, before)
            self.assertEqual(window.game.game.current_actor, 1)
            self.assertEqual(window.game.game.phase, "night")
            self.assertFalse(window.game._input_paused)
            self.assertTrue(window.game.auto_check.isChecked())

    def test_voice_parameters_are_forwarded_to_listener(self):
        with self.window() as (window, _, temp, _):
            window.settings.voice_silence_ms = 1700
            window.settings.voice_energy_threshold = 750
            window.settings.voice_max_utterance_s = 42.0
            self.listen(window)
            self.assertEqual(window.listener.starts, [(temp, {
                "silence_ms": 1700, "energy_threshold": 750, "max_utterance_s": 42.0,
                "endpoint_mode": "smart", "vad_threshold": 0.5, "turn_threshold": 0.5,
                "min_pause_ms": 400, "turn_timeout_ms": 3000,
                "vad_model_path": window.settings.voice_vad_path,
                "turn_model_path": window.settings.voice_turn_path,
            })])

    def test_close_stops_voice_without_restart_or_game_scheduling(self):
        with self.window() as (window, _, _, _):
            self.listen(window)
            start_count = len(window.listener.starts)
            window.close()
            self.assertTrue(window.closed)
            self.assertFalse(window.voice_chat.enabled)
            self.assertFalse(window.listener.active)
            self.assertFalse(window.voice_chat._resume.isActive())
            self.assertTrue(window.game._closed)
            self.assertFalse(window.game._next_timer.isActive())
            window.voice_chat._resume.timeout.emit()
            window.listener.ready.emit()
            window.listener.utterance.emit("关闭后迟到的识别结果")
            self.assertEqual(len(window.listener.starts), start_count)
            self.assertFalse(window.listener.active)


if __name__ == "__main__":
    unittest.main()
