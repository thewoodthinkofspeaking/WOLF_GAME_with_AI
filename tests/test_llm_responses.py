"""Provider reply failures reproduce the screenshot without a real API Key."""
from __future__ import annotations

import json
from types import SimpleNamespace
import unittest

import httpx

from whale_pet.services.llm import LLMClient, LLMError
from whale_pet.services.conversation import respond
from whale_pet.config import Settings
from unittest.mock import patch


def make_client(replies):
    calls = []
    config = SimpleNamespace(base_url="https://api.deepseek.com", api_key="FAKE_SECRET", model="deepseek-flash",
                             vision_model="deepseek-flash", timeout=5, demo_mode=False)
    def handler(request):
        calls.append(json.loads(request.content))
        return replies[min(len(calls)-1, len(replies)-1)]
    return LLMClient(config, transport=httpx.MockTransport(handler)), calls


def reply(content, reason="stop", **extra):
    return httpx.Response(200, json={"choices": [{"finish_reason": reason, "message": {"content": content, **extra}}]})


class ReplyHandlingTests(unittest.TestCase):
    messages = [{"role": "user", "content": "JSON: 你好"}]

    def test_empty_json_retries_once_and_returns_real_reply(self):
        client, calls = make_client([reply(""), reply('{"text":"真实回复","emotion":"happy"}')])
        result = client.chat(self.messages, json_mode=True)
        self.assertEqual(json.loads(result)["text"], "真实回复")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])

    def test_persistent_empty_reply_is_bounded_and_not_misreported_as_auth(self):
        client, calls = make_client([reply(None)])
        with self.assertRaisesRegex(LLMError, "空回复") as error:
            client.chat(self.messages, json_mode=True)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("API Key", str(error.exception))

    def test_reasoning_is_never_used_as_the_final_reply(self):
        client, calls = make_client([reply(None, reasoning_content="PRIVATE_REASONING FAKE_SECRET")])
        with self.assertRaisesRegex(LLMError, "没有最终正文") as error:
            client.chat(self.messages, json_mode=True)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("PRIVATE_REASONING", str(error.exception))
        self.assertNotIn("FAKE_SECRET", str(error.exception))

    def test_text_blocks_join_without_exposing_reasoning(self):
        client, calls = make_client([reply([
            {"type": "thinking", "text": "PRIVATE_REASONING"},
            {"type": "text", "text": "你好"}, {"type": "output_text", "text": "，我在。"},
            {"type": [], "text": "INVALID_BLOCK"},
        ])])
        self.assertEqual(client.chat(self.messages), "你好，我在。")
        self.assertEqual(len(calls), 1)

    def test_interrupted_generation_retries_but_does_not_show_partial_content(self):
        for reason in ("aborted", "insufficient_system_resource"):
            with self.subTest(reason=reason):
                client, calls = make_client([reply("incomplete", reason), reply("完成")])
                self.assertEqual(client.chat(self.messages), "完成")
                self.assertEqual(len(calls), 2)

    def test_auth_format_truncation_and_filter_errors_are_not_retried(self):
        cases = [
            (httpx.Response(401, text="FAKE_SECRET"), "拒绝访问"),
            (httpx.Response(200, json={"choices": []}), "无法识别"),
            (reply("incomplete", "length"), "长度限制"),
            (reply(None, "content_filter"), "未提供"),
            (reply(None, "tool_calls", tool_calls=[{"secret": "FAKE_SECRET"}]), "工具调用"),
            (reply({"text": "FAKE_SECRET"}), "格式无法识别"),
        ]
        for response, message in cases:
            with self.subTest(message=message):
                client, calls = make_client([response])
                with self.assertRaisesRegex(LLMError, message) as error:
                    client.chat(self.messages, json_mode=True)
                self.assertEqual(len(calls), 1)
                self.assertNotIn("FAKE_SECRET", str(error.exception))

    def test_runtime_state_is_supplied_by_app_even_with_old_demo_history(self):
        settings = Settings(api_key="FAKE_SECRET", demo_mode=False)
        history = [{"role": "assistant", "content": "【本地演示】请配置 API Key。"}]
        with patch("whale_pet.services.conversation.LLMClient") as client:
            client.return_value.chat.return_value = '{"text":"已经在真实对话中。","emotion":"happy"}'
            result = respond(settings, history, "现在配好了")
            system = client.return_value.chat.call_args.args[0][0]["content"]
            self.assertIn("当前不是本地演示", system)
            self.assertIn('"text"', system)
            self.assertNotIn("FAKE_SECRET", system)
            self.assertEqual(result.text, "已经在真实对话中。")


if __name__ == "__main__":
    unittest.main()
