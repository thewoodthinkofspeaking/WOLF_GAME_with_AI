from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from whale_pet.services.neural_tts import NeuralTTS, TTSCancelled, TTSUnavailable, VoiceOptions


class NeuralTTSTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.calls = []

    def provider(self, save=None):
        calls = self.calls

        class Communicate:
            def __init__(self, text, **kwargs):
                calls.append((text, kwargs))

            async def save(self, filename):
                if save is not None:
                    await save(Path(filename))
                else:
                    Path(filename).write_bytes(b"ID3-complete-mocked-audio")

        return patch.dict(sys.modules, {"edge_tts": SimpleNamespace(Communicate=Communicate)})

    def test_default_options_are_frozen(self):
        options = VoiceOptions()
        self.assertEqual((options.voice, options.rate, options.pitch, options.volume, options.timeout),
                         ("zh-CN-XiaoyiNeural", "+10%", "+28Hz", "+0%", 20.0))
        with self.assertRaises(FrozenInstanceError):
            options.pitch = "+0Hz"

    def test_complete_file_cached_without_text_metadata_or_network_on_hit(self):
        with self.provider():
            first = NeuralTTS(VoiceOptions()).synthesize(" 用户私密文本 ", self.directory)
        with patch.dict(sys.modules, {"edge_tts": None}):
            second = NeuralTTS(VoiceOptions()).synthesize("用户私密文本", self.directory)
        self.assertEqual(first, second)
        self.assertEqual(first.suffix, ".mp3")
        self.assertEqual(len(first.stem), 64)
        self.assertEqual(list(self.directory.iterdir()), [first])
        self.assertNotIn("用户私密文本", first.name)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1]["pitch"], "+28Hz")
        self.assertEqual(self.calls[0][1]["connect_timeout"], 5)

    def test_every_audio_affecting_option_and_text_change_cache_key(self):
        base = VoiceOptions()
        alternatives = [
            base,
            replace(base, voice="zh-CN-XiaoxiaoNeural"),
            replace(base, rate="+4%"),
            replace(base, pitch="+16Hz"),
            replace(base, volume="-10%"),
        ]
        with self.provider():
            paths = [NeuralTTS(options).synthesize("你好", self.directory) for options in alternatives]
            paths.append(NeuralTTS(base).synthesize("再见", self.directory))
            cached = NeuralTTS(replace(base, timeout=15)).synthesize("你好", self.directory)
        self.assertEqual(len(set(paths)), 6)
        self.assertEqual(cached, paths[0], "请求超时不影响音频，不应破坏缓存命中")
        self.assertEqual(len(self.calls), 6)

    def test_zero_byte_cache_is_replaced(self):
        service = NeuralTTS(VoiceOptions())
        target = self.directory / service._cache_name("你好")
        target.touch()
        with self.provider():
            self.assertEqual(service.synthesize("你好", self.directory), target)
        self.assertGreater(target.stat().st_size, 0)

    def test_concurrent_same_text_uses_unique_temporary_files_and_complete_cache(self):
        barrier = threading.Barrier(2)
        partial_paths = []

        async def save(path):
            partial_paths.append(path)
            path.write_bytes(b"partial")
            barrier.wait(timeout=2)
            await asyncio.sleep(0.01)
            path.write_bytes(b"ID3-complete")

        with self.provider(save), ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(NeuralTTS(VoiceOptions()).synthesize, "并发测试", self.directory)
                    for _ in range(2)]
            paths = [job.result(timeout=5) for job in jobs]
        self.assertEqual(paths[0], paths[1])
        self.assertEqual(len(set(partial_paths)), 2)
        self.assertEqual(paths[0].read_bytes(), b"ID3-complete")
        self.assertEqual(list(self.directory.iterdir()), [paths[0]])

    def test_preview_writes_three_presets_without_text_in_manifest(self):
        from scripts import preview_voice
        import json

        cached = self.directory / "mock-cache.mp3"
        cached.write_bytes(b"ID3-complete")
        output = self.directory / "samples"
        with patch.object(preview_voice.NeuralTTS, "synthesize", return_value=cached) as synthesize:
            self.assertEqual(preview_voice.main(["--output-dir", str(output), "--text", "私有试听文本"]), 0)
        manifest_text = (output / "manifest.json").read_text(encoding="utf-8")
        manifest = json.loads(manifest_text)
        self.assertNotIn("私有试听文本", manifest_text)
        self.assertEqual(synthesize.call_count, 3)
        self.assertEqual([sample["preset"] for sample in manifest["samples"]],
                         ["sweet_playful", "gentle", "lively"])
        self.assertEqual(len(list(output.glob("*.mp3"))), 3)

    def test_cancelled_cache_hit_and_before_download_do_not_use_provider(self):
        service = NeuralTTS(VoiceOptions())
        with self.provider():
            cached = service.synthesize("你好", self.directory)
        cancelled = threading.Event()
        cancelled.set()
        with self.provider():
            for text in ("你好", "新请求"):
                with self.assertRaises(TTSCancelled):
                    service.synthesize(text, self.directory, cancelled)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(cached.exists(), "取消请求不可删除其他请求可复用的完整缓存")

    def test_cancellation_interrupts_async_download_and_cleans_partial_file(self):
        cancelled = threading.Event()
        finalized = threading.Event()

        async def save(path):
            path.write_bytes(b"partial")
            cancelled.set()
            try:
                await asyncio.Event().wait()
            finally:
                finalized.set()

        started = time.monotonic()
        with self.provider(save):
            with self.assertRaises(TTSCancelled):
                NeuralTTS(VoiceOptions()).synthesize("取消测试", self.directory, cancelled)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(finalized.is_set())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_cancelled_on_completion_does_not_publish_audio(self):
        cancelled = threading.Event()

        async def save(path):
            path.write_bytes(b"ID3-complete")
            cancelled.set()

        with self.provider(save):
            with self.assertRaises(TTSCancelled):
                NeuralTTS(VoiceOptions()).synthesize("取消测试", self.directory, cancelled)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_timeout_cancels_task_and_returns_fixed_chinese_error(self):
        finalized = threading.Event()

        async def save(path):
            path.write_bytes(b"partial")
            try:
                await asyncio.Event().wait()
            finally:
                finalized.set()

        with self.provider(save):
            with self.assertRaisesRegex(TTSUnavailable, "联网语音合成暂不可用"):
                NeuralTTS(VoiceOptions(timeout=0.05)).synthesize("你好", self.directory)
        self.assertTrue(finalized.is_set())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_provider_error_is_sanitized_and_partial_file_removed(self):
        async def save(path):
            path.write_bytes(b"partial")
            raise RuntimeError("SECRET_PROVIDER_URL 用户私密文本")

        with self.provider(save):
            with self.assertRaises(TTSUnavailable) as caught:
                NeuralTTS(VoiceOptions()).synthesize("用户私密文本", self.directory)
        self.assertNotIn("SECRET", str(caught.exception))
        self.assertNotIn("用户私密文本", str(caught.exception))
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_empty_audio_or_missing_dependency_returns_unavailable(self):
        async def save(path):
            path.write_bytes(b"")

        with self.provider(save):
            with self.assertRaises(TTSUnavailable):
                NeuralTTS(VoiceOptions()).synthesize("你好", self.directory)
        with patch.dict(sys.modules, {"edge_tts": None}):
            with self.assertRaises(TTSUnavailable):
                NeuralTTS(VoiceOptions()).synthesize("你好", self.directory)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_blank_text_invalid_timeout_and_unwritable_destination_are_sanitized(self):
        occupied = self.directory / "occupied"
        occupied.write_text("file", encoding="utf-8")
        cases = [
            (VoiceOptions(), " ", self.directory),
            (VoiceOptions(timeout=0), "你好", self.directory),
            (VoiceOptions(timeout=float("nan")), "你好", self.directory),
            (VoiceOptions(), "你好", occupied / "child"),
        ]
        with self.provider():
            for options, text, path in cases:
                with self.subTest(text=text, timeout=options.timeout, path=path):
                    with self.assertRaises(TTSUnavailable):
                        NeuralTTS(options).synthesize(text, path)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
