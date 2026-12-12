"""Voice preferences persist without clearing a conversation or calling TTS."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from whale_pet.config import Settings
from whale_pet.ui.main_window import MainWindow
from tests.test_mode_switch import MockSpeaker, MockRecorder


class VoiceSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        with patch("whale_pet.ui.main_window.Speaker", MockSpeaker), \
             patch("whale_pet.ui.main_window.Recorder", MockRecorder), \
             patch.object(MainWindow, "_setup_tray", lambda self: setattr(self, "tray", None)), \
             patch.object(Settings, "save"):
            window = MainWindow(Settings())
            try:
                yield window
            finally:
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_voice_controls_apply_signed_units_without_clearing_chat(self):
        with self.window() as window:
            window.history.append({"role": "user", "content": "保留对话"})
            epoch = window.epoch
            form = window.preferences
            form.tts_voice.setCurrentIndex(form.tts_voice.findData("zh-CN-XiaoxiaoNeural"))
            form.tts_rate.setValue(4)
            form.tts_pitch.setValue(16)
            form.tts_timeout.setValue(12)
            self.assertTrue(form.save_settings())
            self.assertEqual(window.settings.tts_voice, "zh-CN-XiaoxiaoNeural")
            self.assertEqual(window.settings.tts_rate, "+4%")
            self.assertEqual(window.settings.tts_pitch, "+16Hz")
            self.assertEqual(window.settings.tts_timeout, 12.0)
            self.assertEqual(window.epoch, epoch)
            self.assertEqual(len(window.history), 1)

    def test_preview_obeys_voice_switch_and_uses_current_settings(self):
        with self.window() as window:
            form = window.preferences
            form.voice_enabled.setChecked(False)
            form.preview_voice()
            self.assertEqual(window.speaker.spoken, [])
            form.voice_enabled.setChecked(True)
            form.tts_pitch.setValue(38)
            form.preview_voice()
            self.assertEqual(window.settings.tts_pitch, "+38Hz")
            self.assertEqual(len(window.speaker.spoken), 1)
            self.assertIn("小碗白饭", window.speaker.spoken[0])

    def test_old_config_migrates_voice_defaults_and_invalid_units_are_sanitized(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            path = Path(directory) / "settings.json"
            path.write_text('{"voice_name":"Microsoft Huihui"}', encoding="utf-8")
            settings = Settings.load(path)
            self.assertEqual(settings.tts_backend, "edge")
            self.assertEqual(settings.tts_voice, "zh-CN-XiaoyiNeural")
            self.assertEqual(settings.tts_pitch, "+28Hz")
            self.assertEqual(settings.voice_name, "Microsoft Huihui")
            path.write_text(json.dumps({"tts_backend":"invalid", "tts_rate":"fast", "tts_pitch":"+900Hz", "tts_timeout":999}), encoding="utf-8")
            settings = Settings.load(path)
            self.assertEqual(settings.tts_backend, "edge")
            self.assertEqual(settings.tts_rate, "+10%")
            self.assertEqual(settings.tts_pitch, "+100Hz")
            self.assertEqual(settings.tts_timeout, 60.0)

    def test_continuous_voice_preferences_save_without_resetting_history(self):
        with self.window() as window:
            window.history.append({"role": "user", "content": "保留这段对话"})
            epoch = window.epoch
            form = window.preferences
            form.voice_silence_ms.setValue(1800)
            form.voice_energy_threshold.setValue(800)
            form.voice_max_utterance_s.setValue(45)
            self.assertTrue(form.save_settings())
            self.assertEqual(window.settings.voice_silence_ms, 1800)
            self.assertEqual(window.settings.voice_energy_threshold, 800)
            self.assertEqual(window.settings.voice_max_utterance_s, 45.0)
            self.assertEqual(window.epoch, epoch)
            self.assertEqual(len(window.history), 1)

    def test_continuous_config_defaults_clamps_and_type_validation(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            path = Path(directory) / "settings.json"
            path.write_text("{}", encoding="utf-8")
            settings = Settings.load(path)
            self.assertEqual(settings.voice_silence_ms, 1100)
            self.assertEqual(settings.voice_energy_threshold, 450)
            self.assertEqual(settings.voice_max_utterance_s, 30.0)
            path.write_text(json.dumps({"voice_silence_ms": 50, "voice_energy_threshold": 99999,
                                        "voice_max_utterance_s": 500}), encoding="utf-8")
            settings = Settings.load(path)
            self.assertEqual(settings.voice_silence_ms, 500)
            self.assertEqual(settings.voice_energy_threshold, 3000)
            self.assertEqual(settings.voice_max_utterance_s, 60.0)
            path.write_text(json.dumps({"voice_silence_ms": "a", "voice_energy_threshold": False,
                                        "voice_max_utterance_s": []}), encoding="utf-8")
            settings = Settings.load(path)
            self.assertEqual(settings.voice_silence_ms, 1100)
            self.assertEqual(settings.voice_energy_threshold, 450)
            self.assertEqual(settings.voice_max_utterance_s, 30.0)


if __name__ == "__main__":
    unittest.main()
