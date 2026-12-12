"""Connection changes retire chat work without using network or audio devices."""
from __future__ import annotations

from contextlib import contextmanager
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from whale_pet.config import Settings
from whale_pet.game import GameEngine
from whale_pet.services.conversation import Reply
from whale_pet.ui.main_window import MainWindow


class MockSpeaker(QObject):
    speaking = Signal(bool)
    error = Signal(str)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.active = False
        self.spoken = []

    def configure(self):
        pass

    def voices(self):
        return []

    def say(self, text):
        self.spoken.append(text)
        return True

    def stop(self):
        self.active = False


class MockRecorder(QObject):
    error = Signal(str)
    stopped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active = False

    def cancel(self):
        self.active = False


class ModeSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @contextmanager
    def window(self, *, demo=True):
        settings = Settings(
            demo_mode=demo,
            api_key="" if demo else "test-credential-never-sent",
            voice_enabled=False,
        )
        with patch("whale_pet.ui.main_window.Speaker", MockSpeaker), \
             patch("whale_pet.ui.main_window.Recorder", MockRecorder), \
             patch.object(MainWindow, "_setup_tray", lambda self: setattr(self, "tray", None)), \
             patch.object(Settings, "save") as save:
            window = MainWindow(settings)
            pending = []
            window._run = lambda fn, callback, error=None: pending.append((fn, callback, error))
            try:
                yield window, pending, save
            finally:
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def save_preferences(self, window, **values):
        for name, value in values.items():
            field = getattr(window.preferences, name)
            if isinstance(value, bool):
                field.setChecked(value)
            elif isinstance(value, (int, float)):
                field.setValue(value)
            else:
                field.setText(value)
        self.assertTrue(window.preferences.save_settings())

    def seed_history(self, window):
        window.history.extend([
            {"role": "user", "content": "这是旧对话"},
            {"role": "assistant", "content": "当前是本地演示，不调用模型。"},
        ])

    def start_request(self, window, text):
        window.input.setPlainText(text)
        window.send_chat()
        self.assertTrue(window.busy)
        self.assertFalse(window.send_btn.isEnabled())

    @staticmethod
    def reply(text, user="旧请求"):
        return Reply(text, "happy", {"role": "user", "content": user})

    def test_demo_to_api_clears_demo_memory_and_explains_current_mode(self):
        with self.window() as (window, pending, save):
            self.seed_history(window)
            previous_epoch = window.epoch
            self.save_preferences(window, api_key="test-credential-never-sent", demo_mode=False)
            self.assertFalse(window.settings.is_demo)
            self.assertGreater(window.epoch, previous_epoch)
            self.assertEqual(window.history, [])
            self.assertIn("API", window.mode_badge.text())
            notice = window.transcript.toPlainText()
            self.assertIn("API", notice)
            self.assertRegex(notice, "上下文|新对话|新会话|清空|重置")
            self.assertNotIn("test-credential", notice)
            self.assertEqual(pending, [])
            save.assert_called_once_with()

    def test_api_to_demo_clears_api_memory_and_announces_demo(self):
        with self.window(demo=False) as (window, _, _):
            self.seed_history(window)
            previous_epoch = window.epoch
            self.save_preferences(window, demo_mode=True)
            self.assertTrue(window.settings.is_demo)
            self.assertGreater(window.epoch, previous_epoch)
            self.assertEqual(window.history, [])
            self.assertIn("本地演示", window.mode_badge.text())
            self.assertIn("本地演示", window.transcript.toPlainText())

    def test_each_api_connection_identity_change_retires_chat(self):
        changes = {
            "base_url": "https://replacement.example.test/v1",
            "model": "replacement-chat-model",
            "vision_model": "replacement-vision-model",
            "api_key": "replacement-test-credential-never-sent",
        }
        for field, value in changes.items():
            with self.subTest(field=field), self.window(demo=False) as (window, _, _):
                self.seed_history(window)
                previous_epoch = window.epoch
                self.save_preferences(window, **{field: value})
                self.assertEqual(window.history, [], field)
                self.assertGreater(window.epoch, previous_epoch, field)

    def test_audio_size_timeout_and_unchanged_save_preserve_chat(self):
        changes = ({}, {"voice_enabled": True}, {"pet_size": 320}, {"timeout": 60.0})
        for values in changes:
            with self.subTest(fields=list(values)), self.window(demo=False) as (window, _, _):
                self.seed_history(window)
                previous_history = list(window.history)
                previous_epoch = window.epoch
                self.save_preferences(window, **values)
                self.assertEqual(window.history, previous_history)
                self.assertEqual(window.epoch, previous_epoch)

    def test_unchecking_demo_without_key_preserves_effective_demo_session(self):
        with self.window() as (window, _, _):
            self.seed_history(window)
            previous_history = list(window.history)
            previous_epoch = window.epoch
            self.save_preferences(window, demo_mode=False)
            self.assertTrue(window.settings.is_demo)
            self.assertEqual(window.history, previous_history)
            self.assertEqual(window.epoch, previous_epoch)
            self.assertIn("本地演示", window.mode_badge.text())

    def test_switch_recovers_send_button_and_ignores_old_success(self):
        with self.window() as (window, pending, _):
            self.start_request(window, "旧请求")
            self.save_preferences(window, api_key="test-credential-never-sent", demo_mode=False)
            self.assertFalse(window.busy)
            self.assertTrue(window.send_btn.isEnabled())
            transcript = window.transcript.toPlainText()
            status = window.status.text()
            pending[0][1](self.reply("迟到的演示回复"))
            self.assertEqual(window.transcript.toPlainText(), transcript)
            self.assertEqual(window.status.text(), status)
            self.assertEqual(window.history, [])
            self.assertEqual(window.speaker.spoken, [])

    def test_old_result_cannot_append_or_unlock_a_new_request(self):
        for outcome in ("success", "error"):
            with self.subTest(outcome=outcome), self.window(demo=False) as (window, pending, _):
                self.start_request(window, "旧请求")
                self.save_preferences(window, model="replacement-chat-model")
                self.start_request(window, "新请求")
                transcript = window.transcript.toPlainText()
                status = window.status.text()
                if outcome == "success":
                    pending[0][1](self.reply("不应出现的旧回复"))
                else:
                    pending[0][2]("不应出现的旧连接错误")
                self.assertTrue(window.busy)
                self.assertFalse(window.send_btn.isEnabled())
                self.assertEqual(window.transcript.toPlainText(), transcript)
                self.assertEqual(window.status.text(), status)
                self.assertEqual(window.history, [])
                self.assertEqual(window.speaker.spoken, [])
                pending[1][1](self.reply("新的API回复", "新请求"))
                self.assertFalse(window.busy)
                self.assertTrue(window.send_btn.isEnabled())
                self.assertEqual(window.history, [
                    {"role": "user", "content": "新请求"},
                    {"role": "assistant", "content": "新的API回复"},
                ])
                self.assertEqual(window.speaker.spoken, ["新的API回复"])

    def test_next_api_request_uses_empty_history_after_switch(self):
        with self.window() as (window, pending, _):
            self.seed_history(window)
            self.save_preferences(window, api_key="test-credential-never-sent", demo_mode=False)
            with patch("whale_pet.ui.main_window.respond", return_value=self.reply("新回复")) as respond:
                self.start_request(window, "新请求")
                pending[0][0]()
                call = respond.call_args
                self.assertFalse(call.args[0].is_demo)
                self.assertEqual(call.args[1], [], "演示内容不能进入首次 API 的模型上下文")

    def test_game_connection_switch_preserves_truth_and_retires_old_ai_job(self):
        with self.window() as (window, _, _):
            panel = window.game
            panel.auto_check.setChecked(False)
            engine = GameEngine(human_seats=(1,))
            engine.start({1: "villager", 2: "wolf", 3: "seer", 4: "villager", 5: "villager", 6: "villager"})
            panel.game = engine
            panel._refresh()
            jobs = []
            panel._pool = SimpleNamespace(start=jobs.append)
            panel._advance(manual=True)
            self.assertEqual(len(jobs), 1)
            self.assertTrue(panel._busy)
            previous_epoch = panel._epoch
            previous_views = [engine.observe(seat) for seat in range(1, 7)]

            self.save_preferences(window, api_key="test-credential-never-sent", demo_mode=False)
            self.assertIs(panel.game, engine, "更换连接不能重置身份、局面或已提交的行动")
            self.assertEqual([engine.observe(seat) for seat in range(1, 7)], previous_views)
            self.assertGreater(panel._epoch, previous_epoch)
            self.assertFalse(panel._busy)
            self.assertTrue(panel.next_button.isEnabled())
            self.assertIn("API", panel.mode_label.text())

            panel._advance(manual=True)
            self.assertEqual(len(jobs), 2)
            self.assertTrue(panel._busy)
            old_action = {"action": "attack", "target": 6, "source": "local_demo", "emotion": "idle"}
            jobs[0].signals.result.emit(old_action)
            jobs[0].signals.error.emit("旧连接的错误不能影响新回合")
            jobs[0].signals.finished.emit()
            self.app.processEvents()
            self.assertEqual([engine.observe(seat) for seat in range(1, 7)], previous_views)
            self.assertTrue(panel._busy, "旧结果或错误不能解锁新请求")
            self.assertEqual(window.speaker.spoken, [], "夜间或旧回调不能播报")

            new_action = {"action": "attack", "target": 5, "source": "model", "emotion": "idle"}
            with patch("whale_pet.ui.game_panel.get_next_ai_action", return_value=new_action) as generate:
                result = jobs[1].fn()
                self.assertFalse(generate.call_args.args[1].is_demo, "重试必须使用新 API 设置")
            jobs[1].signals.result.emit(result)
            jobs[1].signals.finished.emit()
            self.app.processEvents()
            self.assertFalse(panel._busy)
            self.assertEqual(engine.current_actor, 3)
            engine.submit(3, {"action": "inspect", "target": 2})
            self.assertNotIn(5, engine.alive_seats, "只有新连接返回的目标能提交至规则引擎")
            self.assertIn(6, engine.alive_seats)


if __name__ == "__main__":
    unittest.main()
