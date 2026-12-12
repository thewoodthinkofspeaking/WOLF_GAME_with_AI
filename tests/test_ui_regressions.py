"""Meaningful GUI regressions; microphones, speakers and network stay unused."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from whale_pet.config import Settings
from whale_pet.services.audio import Recorder
from whale_pet.ui.main_window import MainWindow


class SilentSpeaker(QObject):
    speaking = Signal(bool)
    error = Signal(str)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.active = False
        self.spoken = []
        self.stop_count = 0

    def configure(self):
        pass

    def voices(self):
        return []

    def say(self, text):
        self.spoken.append(text)
        return True

    def stop(self):
        self.stop_count += 1
        self.active = False


class FakeRecorder(QObject):
    error = Signal(str)
    stopped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active = False
        self.started = []

    def start(self, path):
        self.started.append(path)
        self.active = True

    def stop(self):
        self.active = False

    def cancel(self):
        self.active = False


class UIRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp, \
             patch("whale_pet.ui.main_window.Speaker", SilentSpeaker), \
             patch("whale_pet.ui.main_window.Recorder", FakeRecorder), \
             patch.object(MainWindow, "_setup_tray", lambda self: setattr(self, "tray", None)):
            settings = Settings(asr_model_path=temp, voice_enabled=False)
            window = MainWindow(settings)
            pending = []
            window._run = lambda fn, callback, error=None: pending.append((fn, callback, error))
            try:
                yield window, pending, Path(temp)
            finally:
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_recording_save_failure_emits_error_instead_of_raising(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            recorder = Recorder()
            recorder.source = SimpleNamespace(stop=lambda: None, deleteLater=lambda: None)
            recorder.device = SimpleNamespace(readAll=lambda: b"")
            recorder.data = bytearray(b"\0" * 6400)
            recorder.path = Path(temp) / "recording.wav"
            errors, stopped = [], []
            recorder.error.connect(errors.append)
            recorder.stopped.connect(stopped.append)
            with patch("whale_pet.services.audio.wave.open", side_effect=PermissionError("test: no write permission")):
                recorder.stop()
            self.assertFalse(recorder.active)
            self.assertEqual(len(errors), 1)
            self.assertIn("录音未能保存", errors[0])
            self.assertEqual(stopped, [], "失败的文件不能触发后续 ASR")
            recorder.deleteLater()

    def test_asr_blocks_reentry_from_pet_and_button_until_draft_is_ready(self):
        with self.window() as (window, pending, temp):
            window._transcribe(str(temp / "recording.wav"))
            self.assertTrue(window.transcribing)
            self.assertFalse(window.record_btn.isEnabled())
            window.pet.record_requested.emit()
            window.toggle_recording()
            window.record_btn.click()
            self.assertEqual(window.recorder.started, [], "桌宠菜单也必须遵守正在识别的保护")
            self.assertEqual(len(pending), 1, "不能同时启动多次 ASR")
            pending[0][1]("你好鲸鱼娘")
            self.assertFalse(window.transcribing)
            self.assertTrue(window.record_btn.isEnabled())
            self.assertEqual(window.input.toPlainText(), "你好鲸鱼娘")
            window.pet.record_requested.emit()
            self.assertEqual(len(window.recorder.started), 1, "完成后应恢复录音入口")

    def test_recording_and_asr_pause_game_auto_and_suppress_self_echo(self):
        with self.window() as (window, pending, temp):
            window.game.auto_check.setChecked(True)
            window.speaker.active = True
            before = window.speaker.stop_count
            window.toggle_recording()
            self.assertTrue(window.recorder.active)
            self.assertGreater(window.speaker.stop_count, before, "开始录音时停止已有朗读")
            self.assertFalse(window.game.auto_check.isChecked())
            window._game_speech("录音期间不应播报", 2)
            self.assertEqual(window.speaker.spoken, [])
            window.toggle_recording()
            self.assertFalse(window.recorder.active)
            window._transcribe(str(temp / "recording.wav"))
            self.assertFalse(window.game.auto_check.isChecked())
            window._game_speech("识别期间也不应播报", 2)
            self.assertEqual(window.speaker.spoken, [])
            pending[0][1]("确认前的发言草稿")
            self.assertTrue(window.game.auto_check.isChecked(), "识别完成后恢复先前自动推进状态")
            window._game_speech("识别完成后可以播报", 2)
            self.assertEqual(window.speaker.spoken, ["识别完成后可以播报"])

    def test_invalid_config_types_fall_back_without_startup_failure(self):
        invalid = {"pet_size": "large", "timeout": [], "base_url": 123, "voice_enabled": "yes", "demo_mode": {}, "api_key": "DO_NOT_LOAD_FROM_DISK"}
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp, patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            path = Path(temp) / "config.json"
            path.write_text(json.dumps(invalid), encoding="utf-8")
            actual, default = Settings.load(path), Settings()
            for name in invalid:
                self.assertEqual(getattr(actual, name), getattr(default, name), name)
            path.write_text('{"pet_size": 10000, "timeout": 1}', encoding="utf-8")
            bounded = Settings.load(path)
            self.assertEqual(bounded.pet_size, 480)
            self.assertEqual(bounded.timeout, 5.0)
            path.write_text('{"timeout": 20}', encoding="utf-8")
            self.assertEqual(Settings.load(path).timeout, 20.0)


if __name__ == "__main__":
    unittest.main()
