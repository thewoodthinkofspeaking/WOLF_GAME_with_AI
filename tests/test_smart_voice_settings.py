"""Smart endpoint settings/UI wiring, with no audio devices or model inference."""
from __future__ import annotations

from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from tests.test_mode_switch import MockRecorder, MockSpeaker
from whale_pet.config import ROOT, Settings
from whale_pet.ui.main_window import MainWindow
from whale_pet.ui.voice_chat import VoiceChatController


class FakeListener(QObject):
    ready = Signal()
    partial = Signal(str)
    utterance = Signal(str)
    error = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active = False
        self.starts = []

    def start(self, model, **kwargs):
        self.starts.append((model, kwargs))
        self.active = True

    def stop(self):
        self.active = False


class SmartSettingsTests(unittest.TestCase):
    @contextmanager
    def config_file(self, values):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            path = Path(temp) / "isolated-settings.json"
            path.write_text(json.dumps(values), encoding="utf-8")
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
                yield Settings.load(path)

    def test_old_config_keeps_basic_parameters_and_adopts_smart_defaults(self):
        with self.config_file({"voice_silence_ms": 1600, "voice_energy_threshold": 650}) as settings:
            self.assertEqual(settings.voice_endpoint_mode, "smart")
            self.assertEqual(settings.voice_silence_ms, 1600)
            self.assertEqual(settings.voice_energy_threshold, 650)
            self.assertEqual(settings.voice_max_utterance_s, 30.0)
            self.assertEqual(settings.voice_vad_threshold, 0.5)
            self.assertEqual(settings.voice_turn_threshold, 0.5)
            self.assertEqual(settings.voice_min_pause_ms, 400)
            self.assertEqual(settings.voice_turn_timeout_ms, 3000)
            self.assertEqual(settings.voice_vad_path, ROOT / "models/silero-vad/silero_vad.onnx")
            self.assertEqual(settings.voice_turn_path, ROOT / "models/smart-turn/smart-turn-v3.2-cpu.onnx")

    def test_thresholds_waits_and_empty_paths_are_sanitized(self):
        with self.config_file({
            "voice_endpoint_mode": "unrecognised", "voice_vad_threshold": -5.0,
            "voice_turn_threshold": 8, "voice_min_pause_ms": 10,
            "voice_turn_timeout_ms": 50000, "voice_vad_model_path": " ",
            "voice_turn_model_path": "",
        }) as settings:
            self.assertEqual(settings.voice_endpoint_mode, "smart")
            self.assertEqual(settings.voice_vad_threshold, 0.05)
            self.assertEqual(settings.voice_turn_threshold, 0.95)
            self.assertEqual(settings.voice_min_pause_ms, 200)
            self.assertEqual(settings.voice_turn_timeout_ms, 10000)
            self.assertEqual(settings.voice_vad_model_path, Settings.voice_vad_model_path)
            self.assertEqual(settings.voice_turn_model_path, Settings.voice_turn_model_path)
        with self.config_file({"voice_min_pause_ms": 9999, "voice_turn_timeout_ms": 20}) as settings:
            self.assertEqual(settings.voice_min_pause_ms, 1000)
            self.assertEqual(settings.voice_turn_timeout_ms, 1000)

    def test_invalid_types_and_nonfinite_probabilities_use_safe_defaults(self):
        with self.config_file({
            "voice_endpoint_mode": False, "voice_vad_threshold": float("nan"),
            "voice_turn_threshold": float("inf"), "voice_min_pause_ms": "400",
            "voice_turn_timeout_ms": [], "voice_vad_model_path": 1,
            "voice_turn_model_path": {},
        }) as settings:
            defaults = Settings()
            for name in ("voice_endpoint_mode", "voice_vad_threshold", "voice_turn_threshold",
                         "voice_min_pause_ms", "voice_turn_timeout_ms", "voice_vad_model_path", "voice_turn_model_path"):
                self.assertEqual(getattr(settings, name), getattr(defaults, name), name)
            self.assertTrue(math.isfinite(settings.voice_vad_threshold))

    def test_explicit_basic_and_absolute_model_paths_roundtrip_without_secrets(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            path = Path(temp) / "isolated-settings.json"
            vad = Path(temp) / "vad.onnx"
            turn = Path(temp) / "turn.onnx"
            settings = Settings(voice_endpoint_mode="basic", voice_vad_model_path=str(vad),
                                voice_turn_model_path=str(turn), api_key="test-not-to-disk")
            settings.save(path)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("api_key", saved)
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
                loaded = Settings.load(path)
            self.assertEqual(loaded.voice_endpoint_mode, "basic")
            self.assertEqual(loaded.voice_vad_path, vad)
            self.assertEqual(loaded.voice_turn_path, turn)


class SmartVoiceWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp, \
             patch("whale_pet.ui.main_window.Speaker", MockSpeaker), \
             patch("whale_pet.ui.main_window.Recorder", MockRecorder), \
             patch("whale_pet.ui.main_window.ContinuousListener", FakeListener), \
             patch.object(MainWindow, "_setup_tray", lambda self: setattr(self, "tray", None)), \
             patch.object(Settings, "save") as save:
            settings = Settings(asr_model_path=temp)
            window = MainWindow(settings)
            try:
                yield window, Path(temp), save
            finally:
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_form_exposes_modes_and_wait_without_confusing_rms_with_probability(self):
        with self.window() as (window, _, save):
            form = window.preferences
            self.assertEqual(form.voice_endpoint_mode.currentData(), "smart")
            self.assertTrue(form.voice_turn_timeout_ms.isEnabled())
            self.assertFalse(form.voice_silence_ms.isEnabled())
            self.assertFalse(form.voice_energy_threshold.isEnabled())
            self.assertIn("候选", form.continuous_hint.text())
            self.assertIn("400", form.continuous_hint.text())
            self.assertIn("RMS", form.voice_energy_threshold.toolTip())
            self.assertIn("不是模型人声概率", form.voice_energy_threshold.toolTip())
            form.voice_endpoint_mode.setCurrentIndex(form.voice_endpoint_mode.findData("basic"))
            self.assertFalse(form.voice_turn_timeout_ms.isEnabled())
            self.assertTrue(form.voice_silence_ms.isEnabled())
            self.assertTrue(form.voice_energy_threshold.isEnabled())
            save.assert_not_called()

    def test_smart_form_save_preserves_low_frequency_parameters_and_chat_history(self):
        with self.window() as (window, _, save):
            window.history.append({"role": "user", "content": "保留聊天"})
            epoch = window.epoch
            window.settings.voice_vad_threshold = 0.35
            window.settings.voice_turn_threshold = 0.8
            window.settings.voice_min_pause_ms = 550
            form = window.preferences
            form.voice_turn_timeout_ms.setValue(5000)
            self.assertTrue(form.save_settings())
            save.assert_called_once_with()
            self.assertEqual(window.settings.voice_endpoint_mode, "smart")
            self.assertEqual(window.settings.voice_turn_timeout_ms, 5000)
            self.assertEqual(window.settings.voice_vad_threshold, 0.35)
            self.assertEqual(window.settings.voice_turn_threshold, 0.8)
            self.assertEqual(window.settings.voice_min_pause_ms, 550)
            self.assertEqual(window.epoch, epoch)
            self.assertEqual(len(window.history), 1)

    def test_main_window_explicitly_passes_smart_options_and_ready_means_actual_listening(self):
        with self.window() as (window, model, _):
            window.settings.voice_vad_threshold = 0.3
            window.settings.voice_turn_threshold = 0.7
            window.settings.voice_min_pause_ms = 600
            window.settings.voice_turn_timeout_ms = 4500
            window.toggle_voice_chat()
            self.assertEqual(len(window.listener.starts), 1)
            path, options = window.listener.starts[0]
            self.assertEqual(path, model)
            self.assertEqual(options, {
                "silence_ms": 1100, "energy_threshold": 450, "max_utterance_s": 30.0,
                "endpoint_mode": "smart", "vad_threshold": 0.3, "turn_threshold": 0.7,
                "min_pause_ms": 600, "turn_timeout_ms": 4500,
                "vad_model_path": window.settings.voice_vad_path,
                "turn_model_path": window.settings.voice_turn_path,
            })
            self.assertIn("智能", window.status.text())
            self.assertIn("尚未收音", window.status.text())
            window.listener.ready.emit()
            self.assertIn("正在收音", window.status.text())
            self.assertIn("模型确认", window.status.text())
            self.assertNotIn("0.6 秒后回答", window.status.text())
            self.assertIn("候选", window.continuous_btn.toolTip())

    def test_basic_mode_is_a_manual_choice_not_a_smart_failure_fallback(self):
        with self.window() as (window, _, _):
            window.toggle_voice_chat()
            window.listener.error.emit("智能模型不存在，请准备模型或手动切换基础模式。")
            self.assertFalse(window.voice_chat.enabled)
            self.assertFalse(window.listener.active)
            self.assertFalse(window.voice_chat._resume.isActive())
            self.assertEqual(window.settings.voice_endpoint_mode, "smart")
            self.assertEqual(len(window.listener.starts), 1)
            self.assertFalse(window.game._input_paused)
            form = window.preferences
            form.voice_endpoint_mode.setCurrentIndex(form.voice_endpoint_mode.findData("basic"))
            form.voice_silence_ms.setValue(1900)
            self.assertTrue(form.save_settings())
            window.toggle_voice_chat()
            self.assertEqual(window.listener.starts[-1][1]["endpoint_mode"], "basic")
            self.assertEqual(window.listener.starts[-1][1]["silence_ms"], 1900)
            window.listener.ready.emit()
            self.assertIn("基础", window.status.text())
            self.assertIn("1.9 秒后回答", window.status.text())

    def test_controller_reuses_smart_options_after_half_duplex_turn(self):
        listener = FakeListener()
        speaker = MockSpeaker(Settings())
        controller = VoiceChatController(listener, speaker, lambda: True)
        try:
            controller.start(Path("asr"), endpoint_mode="smart", vad_model_path=Path("vad.onnx"),
                             turn_model_path=Path("turn.onnx"), min_pause_ms=500, turn_timeout_ms=3500)
            first = listener.starts[0]
            listener.ready.emit()
            listener.utterance.emit("你好")
            self.assertFalse(listener.active)
            controller.reply_finished()
            controller._resume.stop()
            controller._listen()
            self.assertEqual(listener.starts, [first, first])
            self.assertEqual(first[1]["endpoint_mode"], "smart")
            self.assertEqual(first[1]["min_pause_ms"], 500)
        finally:
            controller.stop()
            controller.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
