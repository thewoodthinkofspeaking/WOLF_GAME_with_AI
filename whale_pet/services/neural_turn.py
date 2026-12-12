"""CPU-only Silero VAD and SmartTurn v3.2 inference, for worker threads.

Silero's recurrent state and 64-sample context follow its MIT-licensed ONNX
wrapper: https://github.com/snakers4/silero-vad/blob/v6.2.3/src/silero_vad/utils_vad.py
SmartTurn uses the unmodified official Pipecat NumPy feature extractor in
``_whisper_features.py`` (BSD-2-Clause, with Apache-2.0 derived portions).
Complete upstream license texts are retained in the project's licenses/.

No microphone access, networking, audio persistence, torch, or transformers.
Create and call these objects on a background thread, never the Qt UI thread.
"""
from __future__ import annotations

from pathlib import Path
import threading


class NeuralModelError(RuntimeError):
    """A sanitized, user-readable model, dependency, or inference failure."""


_SESSION_CACHE = {}
_SESSION_LOCK = threading.Lock()
_DEPENDENCY_ERROR = "神经语音依赖尚未安装或无法加载，请安装 requirements.txt 后重启程序。"
_FORMAT_ERROR = "神经语音输入格式无效，需要16kHz、单声道、16位PCM音频。"


def _numpy():
    try:
        import numpy as np
        return np
    except (ImportError, OSError):
        raise NeuralModelError(_DEPENDENCY_ERROR) from None


def _session(model_path: Path):
    try:
        path = Path(model_path).resolve()
        if not path.is_file():
            raise NeuralModelError("尚未找到神经语音模型，请先运行 scripts/download_turn_models.py 下载模型。")
        stat = path.stat()
    except NeuralModelError:
        raise
    except (OSError, TypeError, ValueError):
        raise NeuralModelError("无法读取神经语音模型，请检查模型路径和文件权限。") from None
    try:
        import onnxruntime as ort
    except (ImportError, OSError):
        raise NeuralModelError(_DEPENDENCY_ERROR) from None
    try:
        # A new download at the same path must not keep using an older graph.
        signature = (stat.st_size, stat.st_mtime_ns)
        with _SESSION_LOCK:
            cached = _SESSION_CACHE.get(str(path))
            if cached is not None and cached[0] == signature:
                return cached[1]
            options = ort.SessionOptions()
            options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            options.inter_op_num_threads = 1
            options.intra_op_num_threads = 1
            options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            session = ort.InferenceSession(str(path), sess_options=options,
                                           providers=["CPUExecutionProvider"])
            _SESSION_CACHE[str(path)] = (signature, session)
            return session
    except Exception:
        raise NeuralModelError("神经语音模型未能加载，请检查ONNX模型完整性与运行依赖。") from None


def _pcm_float(pcm16: bytes):
    np = _numpy()
    if not isinstance(pcm16, (bytes, bytearray, memoryview)) or not len(pcm16) or len(pcm16) % 2:
        raise NeuralModelError(_FORMAT_ERROR)
    try:
        return np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / np.float32(32768.0)
    except (TypeError, ValueError):
        raise NeuralModelError(_FORMAT_ERROR) from None


def _probability(output):
    np = _numpy()
    values = np.asarray(output)
    if values.size != 1:
        raise ValueError("invalid probability shape")
    value = float(values.reshape(-1)[0])
    if not np.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError("invalid probability")
    return value


def _require_inputs(session, required):
    try:
        names = {node.name for node in session.get_inputs()}
        if names != set(required):
            raise ValueError("incompatible model inputs")
    except Exception:
        raise NeuralModelError("神经语音模型格式不兼容，请重新下载项目指定的ONNX模型。") from None


class SileroVAD:
    """A 16 kHz stream; each instance owns its own recurrent state/context."""

    def __init__(self, model_path: Path):
        self._np = _numpy()
        self._session = _session(model_path)
        _require_inputs(self._session, {"input", "state", "sr"})
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._state = self._np.zeros((2, 1, 128), dtype=self._np.float32)
            self._context = self._np.zeros((1, 64), dtype=self._np.float32)

    def probability(self, pcm16: bytes) -> float:
        if not isinstance(pcm16, (bytes, bytearray, memoryview)) or len(pcm16) != 1024:
            raise NeuralModelError("Silero每次需要精确512个采样点，即1024字节的16kHz PCM16音频。")
        samples = _pcm_float(pcm16).reshape(1, 512)
        np = self._np
        try:
            with self._lock:
                window = np.concatenate((self._context, samples), axis=1)
                outputs = self._session.run(None, {"input": window, "state": self._state,
                                                   "sr": np.array(16000, dtype=np.int64)})
                if len(outputs) != 2:
                    raise ValueError("invalid outputs")
                probability = _probability(outputs[0])
                state = np.asarray(outputs[1], dtype=np.float32)
                if state.shape != (2, 1, 128) or not np.isfinite(state).all():
                    raise ValueError("invalid recurrent state")
                # Own the returned buffers even if an implementation reuses them.
                self._state = state.copy()
                self._context = samples[:, -64:].copy()
                return probability
        except Exception:
            raise NeuralModelError("Silero语音活动判断失败，请检查模型文件和运行依赖。") from None


class SmartTurn:
    """SmartTurn v3.x ONNX endpoint probability from the last eight seconds."""

    def __init__(self, model_path: Path):
        self._np = _numpy()
        self._session = _session(model_path)
        _require_inputs(self._session, {"input_features"})

    def _prepare_audio(self, pcm16: bytes):
        np = self._np
        # Slice bytes first so a long caller buffer does not allocate a long array.
        if not isinstance(pcm16, (bytes, bytearray, memoryview)) or not len(pcm16) or len(pcm16) % 2:
            raise NeuralModelError(_FORMAT_ERROR)
        audio = _pcm_float(pcm16[-256000:])
        if audio.size < 128000:
            audio = np.pad(audio, (128000 - audio.size, 0), mode="constant", constant_values=0)
        return audio

    def predict(self, pcm16: bytes) -> float:
        audio = self._prepare_audio(pcm16)
        try:
            # This is the official, unmodified Pipecat Whisper implementation:
            # float32 normalization, Slaney mel bank, centered reflect STFT,
            # periodic Hann, n_fft=400, hop=160, log-floor/clamp, final-frame drop.
            from ._whisper_features import compute_whisper_log_mel_features
            features = compute_whisper_log_mel_features(audio, do_normalize=True)
            if features.shape != (80, 800) or not self._np.isfinite(features).all():
                raise ValueError("invalid features")
            outputs = self._session.run(None, {"input_features": features[None, ...]})
            # The graph already applies sigmoid; applying it again is incorrect.
            return _probability(outputs[0])
        except Exception:
            raise NeuralModelError("SmartTurn轮次判断失败，请检查模型文件和运行依赖。") from None
