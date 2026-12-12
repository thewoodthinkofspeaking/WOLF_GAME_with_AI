from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from whale_pet.config import Settings
from whale_pet.services.conversation import is_game_command, parse_reply, respond
from whale_pet.services.perception import PerceptionEvent


class ConversationTests(unittest.TestCase):
    def test_structured_reply_and_fenced_reply(self):
        self.assertEqual(parse_reply('{"text":"  你好  ","emotion":"happy"}'), ("你好", "happy"))
        self.assertEqual(parse_reply('```json\n{"text":"收到","emotion":"thinking"}\n```'), ("收到", "thinking"))

    def test_bad_or_missing_emotion_keeps_valid_reply_text(self):
        for emotion in ("dancing", 4, None, [], {}):
            with self.subTest(emotion=emotion):
                raw = json.dumps({"text": "收到", "emotion": emotion}, ensure_ascii=False)
                self.assertEqual(parse_reply(raw), ("收到", "idle"))
        self.assertEqual(parse_reply('{"text":"你好"}'), ("你好", "idle"))

    def test_plain_text_fallback_empty_and_length_limit(self):
        self.assertEqual(parse_reply("  普通文本回应  "), ("普通文本回应", "idle"))
        self.assertTrue(parse_reply("  ")[0])
        self.assertEqual(len(parse_reply(json.dumps({"text": "哈" * 2000}))[0]), 1500)

    def test_game_intent_is_a_command_instead_of_any_mention(self):
        for text in ("开一局狼人杀", " 开 一 局 狼 人 杀！！ ", "帮我开一局狼人杀。", "请开一局狼人杀"):
            with self.subTest(text=text):
                self.assertTrue(is_game_command(text))
        for text in ("解释狼人杀的规则", "我不想开一局狼人杀", "开一局狼人杀是什么意思？", "", "你好"):
            with self.subTest(text=text):
                self.assertFalse(is_game_command(text))

    def test_image_uploaded_only_in_request_and_not_retained_in_memory(self):
        history = [{"role": "user", "content": "之前的问题"}, {"role": "assistant", "content": "之前的回复"}]
        original = copy.deepcopy(history)
        payload = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,PRIVATE_IMAGE_BYTES"}}
        with patch("whale_pet.services.conversation.image_part", return_value=payload), patch("whale_pet.services.conversation.LLMClient") as client:
            client.return_value.chat.return_value = '{"text":"我看到图片了","emotion":"happy"}'
            reply = respond(Settings(), history, "看图", Path("PRIVATE_PHOTO.png"))
            messages = client.return_value.chat.call_args.args[0]
            self.assertEqual(messages[-1]["content"][1], payload)
            self.assertIn("PRIVATE_IMAGE_BYTES", json.dumps(messages))
            self.assertNotIn("PRIVATE_IMAGE_BYTES", json.dumps(reply.user_message))
            self.assertNotIn("PRIVATE_PHOTO", json.dumps(reply.user_message))
            self.assertEqual(reply.text, "我看到图片了")
            self.assertEqual(reply.emotion, "happy")
            self.assertEqual(history, original)

    def test_perception_is_optional_observation_with_uncertainty(self):
        class Plugin:
            def analyze(self, image_path):
                return [PerceptionEvent("gesture", "open_palm", 0.8, "test")]
        with patch("whale_pet.services.conversation.image_part", return_value={"type": "image_url", "image_url": {"url": "fake"}}), patch("whale_pet.services.conversation.LLMClient") as client:
            client.return_value.chat.return_value = '{"text":"收到","emotion":"idle"}'
            respond(Settings(), [], "看看我的手势", Path("sample.png"), Plugin())
            parts = client.return_value.chat.call_args.args[0][-1]["content"]
            self.assertIn("可能有误", parts[-1]["text"])
            self.assertIn("open_palm", parts[-1]["text"])

    def test_no_key_demo_response_is_explicit(self):
        settings = Settings(api_key="", demo_mode=False)
        reply = respond(settings, [], "你好")
        self.assertIn("本地演示", reply.text)


class WorkerThreadTests(unittest.TestCase):
    def test_plain_python_job_callback_runs_on_ui_thread(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QEventLoop, QThread, QThreadPool, QTimer
        from PySide6.QtWidgets import QApplication
        from whale_pet.workers import Job

        app = QApplication.instance() or QApplication([])
        loop = QEventLoop()
        ui_thread = threading.get_ident()
        seen = {}
        job = Job(lambda: threading.get_ident())
        def callback(worker_thread):
            seen["worker"] = worker_thread
            seen["callback"] = threading.get_ident()
            seen["qt_ui_thread"] = QThread.currentThread() == app.thread()
            loop.quit()
        job.signals.result.connect(callback)
        job.signals.error.connect(lambda message: loop.quit())
        pool = QThreadPool.globalInstance()
        pool.start(job)
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        deadline.start(3000)
        loop.exec()
        deadline.stop()
        pool.waitForDone(3000)
        self.assertIn("callback", seen, "后台任务未在期限内返回")
        self.assertNotEqual(seen["worker"], ui_thread)
        self.assertEqual(seen["callback"], ui_thread)
        self.assertTrue(seen["qt_ui_thread"])


if __name__ == "__main__":
    unittest.main()
