"""Neural adapter I/O tests using fake graphs and official feature golden values."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from whale_pet.services import neural_turn
from whale_pet.services.neural_turn import NeuralModelError, SileroVAD, SmartTurn
from whale_pet.services._whisper_features import compute_whisper_log_mel_features


class FakeSession:
    def __init__(self, path, sess_options, providers):
        self.silero = "silero" in Path(path).name
        self.options = sess_options
        self.providers = providers
        self.calls = []
        self.output = None
        self.fail = False

    def get_inputs(self):
        names = ["input", "state", "sr"] if self.silero else ["input_features"]
        return [SimpleNamespace(name=name) for name in names]

    def run(self, outputs, inputs):
        self.calls.append({key: np.array(value, copy=True) for key, value in inputs.items()})
        if self.fail:
            raise RuntimeError("PRIVATE_PROVIDER_BODY /secret/model/path")
        if self.output is not None:
            return self.output
        if self.silero:
            return [np.array([[0.75]], dtype=np.float32), inputs["state"] + 1]
        return [np.array([[0.85]], dtype=np.float32)]


class NeuralTurnTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.silero = self.root / "silero.onnx"
        self.smart = self.root / "smart.onnx"
        self.silero.write_bytes(b"fake-silero")
        self.smart.write_bytes(b"fake-smart-turn")
        self.sessions = []

        def create_session(path, sess_options, providers):
            session = FakeSession(path, sess_options, providers)
            self.sessions.append(session)
            return session

        fake_ort = SimpleNamespace(
            SessionOptions=SimpleNamespace,
            ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL="sequential"),
            GraphOptimizationLevel=SimpleNamespace(ORT_ENABLE_ALL="all"),
            InferenceSession=create_session,
        )
        patcher = patch.dict(sys.modules, {"onnxruntime": fake_ort})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.dict(neural_turn._SESSION_CACHE, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_silero_uses_exact_onnx_contract_and_per_instance_stream_state(self):
        first, second = SileroVAD(self.silero), SileroVAD(self.silero)
        self.assertIs(first._session, second._session)
        self.assertEqual(len(self.sessions), 1)
        data = np.arange(512, dtype="<i2").tobytes()
        self.assertAlmostEqual(first.probability(data), 0.75)
        self.assertAlmostEqual(first.probability(data), 0.75)
        second.probability(data)
        calls = self.sessions[0].calls
        self.assertEqual(calls[0]["input"].shape, (1, 576))
        self.assertEqual(calls[0]["input"].dtype, np.float32)
        np.testing.assert_array_equal(calls[0]["input"][0, :64], np.zeros(64))
        np.testing.assert_array_equal(calls[1]["input"][0, :64],
                                      np.arange(448, 512, dtype=np.float32) / 32768)
        self.assertEqual(calls[0]["state"].shape, (2, 1, 128))
        np.testing.assert_array_equal(calls[0]["state"], 0)
        np.testing.assert_array_equal(calls[1]["state"], 1)
        np.testing.assert_array_equal(calls[2]["state"], 0)
        self.assertEqual(calls[0]["sr"].shape, ())
        self.assertEqual(calls[0]["sr"].dtype, np.int64)
        self.assertEqual(calls[0]["sr"].item(), 16000)

    def test_silero_reset_clears_context_and_state(self):
        vad = SileroVAD(self.silero)
        data = np.full(512, -32768, dtype="<i2").tobytes()
        vad.probability(data)
        vad.reset()
        vad.probability(data)
        feed = self.sessions[0].calls[-1]
        np.testing.assert_array_equal(feed["state"], 0)
        np.testing.assert_array_equal(feed["input"][0, :64], 0)
        np.testing.assert_array_equal(feed["input"][0, 64:], -1)

    def test_silero_rejects_inexact_chunk_lengths_before_inference(self):
        vad = SileroVAD(self.silero)
        for data in (b"", b"\0" * 1023, b"\0" * 1026, "x" * 1024):
            with self.subTest(length=len(data)), self.assertRaises(NeuralModelError):
                vad.probability(data)
        self.assertEqual(self.sessions[0].calls, [])

    def test_silero_rejects_bad_probability_or_recurrent_state(self):
        vad = SileroVAD(self.silero)
        for output in (
            [np.array([[float("nan")]]), np.zeros((2, 1, 128))],
            [np.array([[1.1]]), np.zeros((2, 1, 128))],
            [np.array([[0.5]]), np.zeros((2, 1, 127))],
            [np.array([[0.5]]), np.full((2, 1, 128), float("nan"))],
        ):
            self.sessions[0].output = output
            with self.subTest(output=output[0]), self.assertRaises(NeuralModelError):
                vad.probability(b"\0" * 1024)
        np.testing.assert_array_equal(vad._state, 0, "失败推理不得污染流状态")

    def test_smart_turn_left_pads_short_audio_and_keeps_only_last_eight_seconds(self):
        model = SmartTurn(self.smart)
        short = np.array([-32768, 0, 32767], dtype="<i2").tobytes()
        prepared = model._prepare_audio(short)
        self.assertEqual(prepared.shape, (128000,))
        self.assertEqual(prepared.dtype, np.float32)
        np.testing.assert_array_equal(prepared[:-3], 0)
        np.testing.assert_allclose(prepared[-3:], [-1, 0, 32767 / 32768])
        long = np.arange(160000, dtype=np.int32).astype("<i2")
        np.testing.assert_array_equal(model._prepare_audio(long.tobytes()),
                                      long[-128000:].astype(np.float32) / 32768)

    def test_smart_turn_feeds_official_features_and_does_not_apply_second_sigmoid(self):
        model = SmartTurn(self.smart)
        audio = np.arange(16000, dtype=np.int16).astype("<i2").tobytes()
        self.assertAlmostEqual(model.predict(audio), 0.85, places=6)
        features = self.sessions[0].calls[-1]["input_features"]
        self.assertEqual(features.shape, (1, 80, 800))
        self.assertEqual(features.dtype, np.float32)
        expected = compute_whisper_log_mel_features(model._prepare_audio(audio), do_normalize=True)
        np.testing.assert_array_equal(features[0], expected)

    def test_smart_turn_rejects_odd_empty_or_non_pcm_input(self):
        model = SmartTurn(self.smart)
        for data in (b"", b"\0", "音频", []):
            with self.subTest(data=data), self.assertRaises(NeuralModelError):
                model.predict(data)
        self.assertEqual(self.sessions[0].calls, [])

    def test_smart_turn_rejects_invalid_probability(self):
        model = SmartTurn(self.smart)
        for output in (np.array([[float("inf")]]), np.array([[-0.1]]), np.array([[0.2, 0.8]])):
            self.sessions[0].output = [output]
            with self.subTest(output=output), self.assertRaises(NeuralModelError):
                model.predict(b"\0" * 1024)

    def test_sessions_are_cached_by_path_and_file_signature_and_force_single_cpu_thread(self):
        first = SmartTurn(self.smart)
        second = SmartTurn(self.root / "." / "smart.onnx")
        self.assertIs(first._session, second._session)
        session = self.sessions[0]
        self.assertEqual(session.providers, ["CPUExecutionProvider"])
        self.assertEqual(session.options.intra_op_num_threads, 1)
        self.assertEqual(session.options.inter_op_num_threads, 1)
        self.assertEqual(session.options.execution_mode, "sequential")
        self.smart.write_bytes(b"updated-model-file-different-size")
        third = SmartTurn(self.smart)
        self.assertIsNot(first._session, third._session)

    def test_missing_dependency_model_and_bad_model_contract_have_setup_errors(self):
        with self.assertRaisesRegex(NeuralModelError, "download_turn_models"):
            SmartTurn(self.root / "absent.onnx")
        with patch.dict(sys.modules, {"onnxruntime": None}):
            with self.assertRaisesRegex(NeuralModelError, "requirements"):
                SmartTurn(self.smart)
        with patch.dict(sys.modules, {"numpy": None}):
            with self.assertRaisesRegex(NeuralModelError, "requirements"):
                SileroVAD(self.silero)
        with self.assertRaisesRegex(NeuralModelError, "不兼容"):
            SileroVAD(self.smart)

    def test_backend_errors_are_sanitized(self):
        for cls, path, method, audio in (
            (SileroVAD, self.silero, "probability", b"\0" * 1024),
            (SmartTurn, self.smart, "predict", b"\0" * 1024),
        ):
            instance = cls(path)
            instance._session.fail = True
            with self.subTest(cls=cls), self.assertRaises(NeuralModelError) as caught:
                getattr(instance, method)(audio)
            self.assertNotIn("PRIVATE", str(caught.exception))
            self.assertNotIn("/secret", str(caught.exception))


class OfficialFeatureRegressionTests(unittest.TestCase):
    def test_original_pipecat_numpy_features_match_fixed_reference_values(self):
        # Golden values evaluated from the unmodified official Pipecat file:
        # commit 3b2dccd843c65d1632631ceac248a5128fb32242;
        # SHA256 139b047d10dee42ad5b4894489012e515a882d8f5e2bffe8ad27b30728fc9968.
        i = np.arange(128000, dtype=np.float32)
        audio = (np.sin(i * np.float32(0.031))
                 + np.float32(0.2) * np.cos(i * np.float32(0.071))).astype(np.float32)
        features = compute_whisper_log_mel_features(audio, do_normalize=True)
        indices = [(0, 0), (0, 1), (1, 50), (5, 100), (10, 400),
                   (20, 799), (40, 250), (60, 600), (79, 799)]
        expected = [1.6340521574, 1.5300229788, 1.6627936363, 1.1960668564,
                    -0.0262628067, 0.1536577046, -0.3356257081, -0.3356257081, -0.3356257081]
        self.assertEqual(features.shape, (80, 800))
        self.assertEqual(features.dtype, np.float32)
        np.testing.assert_allclose([features[a, b] for a, b in indices], expected, atol=1e-5)
        self.assertAlmostEqual(float(features.mean()), -0.1566068679, places=5)


if __name__ == "__main__":
    unittest.main()
