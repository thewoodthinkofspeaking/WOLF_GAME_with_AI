from __future__ import annotations

import base64
import copy
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave
import zipfile

import httpx
from PIL import Image

from whale_pet.services.asr import ASRError, VoskRecognizer
from whale_pet.services.llm import LLMClient, LLMError, image_part
from whale_pet.services.perception import NoopPerceptionPlugin, PerceptionPlugin
from scripts.download_asr_model import MODEL_NAME, safe_extract


def config(**overrides):
    values = dict(base_url="https://api.deepseek.com", api_key="SECRET_TEST_KEY", model="deepseek-flash", vision_model="vision-model", timeout=15, demo_mode=False)
    values.update(overrides)
    return SimpleNamespace(**values)


class LLMTests(unittest.TestCase):
    def test_official_request_and_json(self):
        captured = {}
        def handler(request):
            captured["url"] = str(request.url)
            captured["body"] = json.loads(request.content)
            captured["auth"] = request.headers["Authorization"]
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"text":"你好","emotion":"happy"}'}, "finish_reason": "stop"}]})
        client = LLMClient(config(), transport=httpx.MockTransport(handler))
        result = json.loads(client.chat([{"role": "user", "content": "你好"}], json_mode=True))
        self.assertEqual(result["text"], "你好")
        self.assertEqual(captured["url"], "https://api.deepseek.com/chat/completions")
        self.assertEqual(captured["auth"], "Bearer SECRET_TEST_KEY")
        self.assertEqual(captured["body"]["thinking"], {"type": "disabled"})
        self.assertEqual(captured["body"]["response_format"], {"type": "json_object"})
        self.assertIn("JSON", captured["body"]["messages"][0]["content"])

    def test_compatible_host_has_no_deepseek_field_and_uses_vision_model(self):
        def handler(request):
            body = json.loads(request.content)
            self.assertNotIn("thinking", body)
            self.assertEqual(body["model"], "vision-model")
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
        messages = [{"role": "user", "content": [{"type": "text", "text": "看图"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,eA=="}}]}]
        LLMClient(config(base_url="http://localhost:8000/v1"), transport=httpx.MockTransport(handler)).chat(messages)

    def test_error_does_not_expose_key_or_service_body(self):
        for code in (400, 401, 402, 403, 429, 500):
            with self.subTest(code=code):
                client = LLMClient(config(), transport=httpx.MockTransport(lambda request: httpx.Response(code, text="SECRET_TEST_KEY private server content")))
                with self.assertRaises(LLMError) as raised:
                    client.chat([{"role": "user", "content": "hello"}])
                self.assertNotIn("SECRET_TEST_KEY", str(raised.exception))
                self.assertNotIn("private server content", str(raised.exception))

    def test_timeout_and_malformed_response(self):
        def timeout(request):
            raise httpx.ReadTimeout("SECRET_TEST_KEY", request=request)
        with self.assertRaisesRegex(LLMError, "超时"):
            LLMClient(config(), transport=httpx.MockTransport(timeout)).chat([{"role": "user", "content": "hi"}])
        with self.assertRaisesRegex(LLMError, "无法识别"):
            LLMClient(config(), transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"choices": []}))).chat([{"role": "user", "content": "hi"}])

    def test_demo_is_explicit_and_does_not_call_network(self):
        with patch("httpx.Client", side_effect=AssertionError("network must not be used")):
            result = json.loads(LLMClient(config(api_key="")).chat([{"role": "user", "content": "你好"}], json_mode=True))
        self.assertIn("本地演示", result["text"])
        self.assertIn(result["emotion"], ("idle", "happy", "thinking", "surprised", "sad"))

    def test_history_images_removed_without_mutating_caller(self):
        image = {"type": "image_url", "image_url": {"url": "fake"}}
        messages = [{"role": "system", "content": "persona"}, {"role": "user", "content": [image]}, {"role": "assistant", "content": "OK"}, {"role": "user", "content": [{"type": "text", "text": "last"}, image]}]
        original = copy.deepcopy(messages)
        prepared = LLMClient._prepare_messages(messages)
        self.assertNotIsInstance(prepared[1]["content"], list)
        self.assertEqual(prepared[-1]["content"][-1]["type"], "image_url")
        self.assertEqual(messages, original)

    def test_large_history_preserves_first_system(self):
        messages = [{"role": "system", "content": "important rules"}] + [{"role": "user", "content": str(index)} for index in range(50)]
        result = LLMClient._prepare_messages(messages)
        self.assertEqual(len(result), 25)
        self.assertEqual(result[0]["content"], "important rules")
        self.assertEqual(result[-1]["content"], "49")

    def test_image_encode_rotation_size_and_metadata(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            path = Path(temp) / "透明图.png"
            Image.new("RGBA", (2000, 1000), (0, 100, 200, 100)).save(path)
            result = image_part(path)
            data_url = result["image_url"]["url"]
            self.assertTrue(data_url.startswith("data:image/jpeg;base64,"))
            raw = base64.b64decode(data_url.partition(",")[2])
            self.assertLess(len(raw), 5 * 1024 * 1024)
            with Image.open(io.BytesIO(raw)) as output:
                self.assertEqual(output.size, (1536, 768))
                self.assertEqual(output.mode, "RGB")
            with self.assertRaises(LLMError):
                image_part(Path(temp) / "不存在.png")


class ASRTests(unittest.TestCase):
    def test_invalid_audio_rejected_before_model_load(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            path = Path(temp) / "stereo.wav"
            with wave.open(str(path), "wb") as audio:
                audio.setnchannels(2)
                audio.setsampwidth(2)
                audio.setframerate(44100)
                audio.writeframes(b"\0" * 100)
            with self.assertRaisesRegex(ASRError, "16 kHz"):
                VoskRecognizer(Path(temp) / "missing").transcribe(path)

    def test_missing_model_has_setup_hint(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            path = Path(temp) / "valid.wav"
            with wave.open(str(path), "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(16000)
                audio.writeframes(b"\0" * 100)
            with self.assertRaisesRegex(ASRError, "download_asr_model"):
                VoskRecognizer(Path(temp) / "missing").transcribe(path)

    def test_mock_vosk_transcription_accumulates_results(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            root = Path(temp)
            (root / "am").mkdir()
            (root / "conf").mkdir()
            (root / "am/final.mdl").touch()
            (root / "conf/model.conf").touch()
            path = root / "valid.wav"
            with wave.open(str(path), "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(16000)
                audio.writeframes(b"\0" * 16000)
            mock_recognizer = SimpleNamespace(AcceptWaveform=lambda chunk: True, Result=lambda: '{"text":"你 好"}', FinalResult=lambda: '{"text":"鲸 鱼"}')
            mock_vosk = SimpleNamespace(SetLogLevel=lambda level: None, Model=lambda model: object(), KaldiRecognizer=lambda model, rate: mock_recognizer)
            with patch.dict("sys.modules", {"vosk": mock_vosk}):
                self.assertEqual(VoskRecognizer(root).transcribe(path), "你好你好鲸鱼")


class ExtensionAndDownloadTests(unittest.TestCase):
    def test_noop_does_not_pretend_to_recognize(self):
        plugin = NoopPerceptionPlugin()
        self.assertIsInstance(plugin, PerceptionPlugin)
        self.assertEqual(plugin.analyze(Path("unused.png")), [])

    def test_zip_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            root = Path(temp)
            for name in ("../outside.txt", "/absolute.txt", f"{MODEL_NAME}/../../outside.txt", f"{MODEL_NAME}/C:/outside.txt"):
                with self.subTest(name=name):
                    archive = root / "bad.zip"
                    with zipfile.ZipFile(archive, "w") as package:
                        package.writestr(name, "malicious")
                    with self.assertRaises(ValueError):
                        safe_extract(archive, root / "stage")
            self.assertFalse((root.parent / "outside.txt").exists())

    def test_expected_model_archive_extracts(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as temp:
            root = Path(temp)
            archive = root / "good.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr(f"{MODEL_NAME}/conf/model.conf", "sample")
            safe_extract(archive, root / "stage")
            self.assertEqual((root / "stage" / MODEL_NAME / "conf/model.conf").read_text(), "sample")


if __name__ == "__main__":
    unittest.main()

