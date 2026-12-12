"""One utterance of continuous local microphone listening, with bounded PCM I/O.

QAudioSource belongs to the GUI thread. A daemon worker prepares Vosk and
consumes memory-only PCM. The owner may restart listening after its reply/TTS.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import queue
import threading
import time

from PySide6.QtCore import QObject, QTimer, Qt, Signal, Slot
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSource, QMediaDevices

from .asr import ASRError
from .devices import choose_capture_format, convert_pcm_to_16k_mono_int16, find_audio_input
from .endpointing import SmartEndpointDetector
from .vad import SpeechActivityDetector
from whale_pet.config import ROOT

_MODEL_CACHE = {}
_MODEL_LOCK = threading.Lock()
_PCM_CHUNK_BYTES = 3200  # 100 ms, PCM16 / 16 kHz / mono
_QUEUE_CHUNKS = 32      # at most 3.2 seconds awaiting recognition
_QUEUE_BYTES = _PCM_CHUNK_BYTES * _QUEUE_CHUNKS


class _Cancelled(Exception):
    pass


def _create_recognizer(model_path: Path, cancelled: threading.Event):
    if not (model_path / "am" / "final.mdl").is_file() or not (model_path / "conf" / "model.conf").is_file():
        raise ASRError("尚未找到中文语音模型，请先运行 scripts/download_asr_model.py 下载模型。")
    try:
        import vosk
    except (ImportError, OSError):
        raise ASRError("语音识别依赖尚未安装或无法加载，请安装 requirements.txt 后重启程序。") from None
    key = str(model_path.resolve())
    while not _MODEL_LOCK.acquire(timeout=0.1):
        if cancelled.is_set():
            raise _Cancelled()
    try:
        if cancelled.is_set():
            raise _Cancelled()
        if key not in _MODEL_CACHE:
            vosk.SetLogLevel(-1)
            _MODEL_CACHE[key] = vosk.Model(str(model_path))
        model = _MODEL_CACHE[key]
    finally:
        _MODEL_LOCK.release()
    if cancelled.is_set():
        raise _Cancelled()
    return vosk.KaldiRecognizer(model, 16000)


def _text(raw, field="text"):
    value = json.loads(raw).get(field, "")
    return "".join(value.split()) if isinstance(value, str) else ""


def _create_smart_models(vad_model_path: Path, turn_model_path: Path):
    """Lazy loading keeps basic mode independent of optional neural runtimes."""
    try:
        from .neural_turn import SileroVAD, SmartTurn, NeuralModelError
    except (ImportError, OSError):
        raise ASRError("智能判停依赖尚未安装，请安装 requirements.txt 并下载神经语音模型；也可手动选择基础判停。") from None
    try:
        return SileroVAD(vad_model_path), SmartTurn(turn_model_path)
    except NeuralModelError as exc:
        raise ASRError(str(exc)) from None


@dataclass
class _Session:
    generation: int
    model_path: Path
    detector: SpeechActivityDetector | SmartEndpointDetector
    endpoint_mode: str = "basic"
    vad_model_path: Path | None = None
    turn_model_path: Path | None = None
    chunk_bytes: int = _PCM_CHUNK_BYTES
    cancelled: threading.Event = field(default_factory=threading.Event)
    pcm: queue.Queue = field(default_factory=lambda: queue.Queue(maxsize=_QUEUE_CHUNKS))


class _Signals(QObject):
    prepared = Signal(int)
    partial = Signal(int, str)
    utterance = Signal(int, str)
    error = Signal(int, str)
    diagnostics = Signal(int, object)
    finished = Signal(int)


class ContinuousListener(QObject):
    ready = Signal()
    partial = Signal(str)
    utterance = Signal(str)
    error = Signal(str)
    diagnostics = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._generation = 0
        self._active = False
        self._session = None
        self._sessions = {}
        self._threads = {}
        self._source = None
        self._device = None
        self._input_id = None
        self._capture_fmt = None
        self.preferred_device_name = ""
        self._opening = False
        self._last_pcm = 0.0
        self._pending_pcm = bytearray()
        self._native_pcm = bytearray()
        self._signals = _Signals(self)
        self._signals.prepared.connect(self._prepared, Qt.ConnectionType.QueuedConnection)
        self._signals.partial.connect(self._partial, Qt.ConnectionType.QueuedConnection)
        self._signals.utterance.connect(self._utterance, Qt.ConnectionType.QueuedConnection)
        self._signals.error.connect(self._worker_error, Qt.ConnectionType.QueuedConnection)
        self._signals.diagnostics.connect(self._diagnostics, Qt.ConnectionType.QueuedConnection)
        self._signals.finished.connect(self._worker_finished, Qt.ConnectionType.QueuedConnection)
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(1000)
        self._watchdog.timeout.connect(self._check_device)
        self._devices = QMediaDevices(self)
        self._devices.audioInputsChanged.connect(self._inputs_changed)
        sessions = self._sessions
        self.destroyed.connect(lambda: [session.cancelled.set() for session in list(sessions.values())])

    @property
    def active(self):
        return self._active

    def start(self, model_path: Path, silence_ms=1100, energy_threshold=450, max_utterance_s=30.0,
              *, endpoint_mode="basic", vad_threshold=0.5, turn_threshold=0.5,
              min_pause_ms=400, turn_timeout_ms=3000, vad_model_path=None, turn_model_path=None):
        self.stop()
        try:
            if endpoint_mode == "basic":
                detector = SpeechActivityDetector(silence_ms, energy_threshold, max_utterance_s)
            elif endpoint_mode == "smart":
                detector = SmartEndpointDetector(vad_threshold=vad_threshold, turn_threshold=turn_threshold,
                    min_pause_ms=min_pause_ms, turn_timeout_ms=turn_timeout_ms,
                    max_utterance_s=max_utterance_s)
            else:
                raise ValueError("unknown mode")
            model_path = Path(model_path)
            vad_model_path = Path(vad_model_path) if vad_model_path is not None else ROOT / "models/silero-vad/silero_vad.onnx"
            turn_model_path = Path(turn_model_path) if turn_model_path is not None else ROOT / "models/smart-turn/smart-turn-v3.2-cpu.onnx"
        except (ValueError, TypeError):
            self.error.emit("持续语音参数无效，请检查判停模式、概率阈值、停顿时间和最长发言时间。")
            return False
        chunk_bytes = detector.frame_bytes if endpoint_mode == "smart" else _PCM_CHUNK_BYTES
        session = _Session(self._generation, model_path, detector, endpoint_mode=endpoint_mode,
            vad_model_path=vad_model_path, turn_model_path=turn_model_path, chunk_bytes=chunk_bytes,
            pcm=queue.Queue(maxsize=_QUEUE_BYTES // chunk_bytes))
        self._session = session
        self._sessions[session.generation] = session
        self._active = True
        thread = threading.Thread(target=self._consume, args=(session,), name="whale-voice-input", daemon=True)
        self._threads[session.generation] = thread
        try:
            thread.start()
        except RuntimeError:
            self._sessions.pop(session.generation, None)
            self._threads.pop(session.generation, None)
            self._fail("语音识别线程未能启动，请重试。")
            return False
        return True

    def stop(self):
        """Close capture synchronously; never wait for model loading on the GUI."""
        self._generation += 1
        self._active = False
        session, self._session = self._session, None
        if session is not None:
            session.cancelled.set()
            while True:
                try:
                    session.pcm.get_nowait()
                except queue.Empty:
                    break
        self._watchdog.stop()
        self._pending_pcm.clear()
        self._native_pcm.clear()
        source, self._source = self._source, None
        self._device = None
        self._input_id = None
        if source is not None:
            try:
                source.stop()
                source.deleteLater()
            except RuntimeError:
                pass

    @staticmethod
    def _emit(signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:
            # The application may have closed while a model was still loading.
            pass

    def _consume(self, session):
        try:
            models = _create_smart_models(session.vad_model_path, session.turn_model_path) if session.endpoint_mode == "smart" else None
            if session.cancelled.is_set():
                return
            recognizer = _create_recognizer(session.model_path, session.cancelled)
            if session.cancelled.is_set():
                return
            self._emit(self._signals.prepared, session.generation)
            if models is not None:
                self._consume_smart(session, recognizer, *models)
                return
            pre_roll = bytearray()  # retain at most 600 ms, regardless of chunk size
            remainder = b""
            started, phrases, last_partial = False, [], ""
            while not session.cancelled.is_set():
                try:
                    pcm = remainder + session.pcm.get(timeout=0.1)
                except queue.Empty:
                    continue
                remainder = pcm[-1:] if len(pcm) % 2 else b""
                if remainder:
                    pcm = pcm[:-1]
                if not pcm:
                    continue
                ended = session.detector.feed(pcm)
                if not started:
                    pre_roll.extend(pcm)
                    if len(pre_roll) > 19200:
                        del pre_roll[:-19200]
                    if not session.detector.has_speech:
                        continue
                    started = True
                    pcm = bytes(pre_roll)
                    pre_roll.clear()
                if recognizer.AcceptWaveform(pcm):
                    phrases.append(_text(recognizer.Result()))
                    partial = "".join(phrases)
                else:
                    partial = "".join(phrases) + _text(recognizer.PartialResult(), "partial")
                partial = partial[:2000]
                if partial and partial != last_partial:
                    last_partial = partial
                    self._emit(self._signals.partial, session.generation, partial)
                if ended:
                    text = ("".join(phrases) + _text(recognizer.FinalResult()))[:2000]
                    if not session.cancelled.is_set():
                        # A noise-like or unclear utterance is not a device
                        # failure. The controller may cool down and listen again.
                        self._emit(self._signals.utterance, session.generation, text)
                    return
        except _Cancelled:
            pass
        except ASRError as exc:
            if not session.cancelled.is_set():
                if session.endpoint_mode == "smart":
                    self._emit(self._signals.diagnostics, session.generation, session.detector.diagnostics("model_error"))
                self._emit(self._signals.error, session.generation, str(exc))
        except Exception:
            if not session.cancelled.is_set():
                if session.endpoint_mode == "smart":
                    self._emit(self._signals.diagnostics, session.generation, session.detector.diagnostics("model_error"))
                    message = "智能判停或语音识别运行失败，已停止收音。请检查本地模型，或在设置中手动选择基础判停。"
                else:
                    message = "持续语音识别失败，请检查模型和麦克风后重试。"
                self._emit(self._signals.error, session.generation, message)
        finally:
            self._emit(self._signals.finished, session.generation)

    def _consume_smart(self, session, recognizer, vad, turn):
        detector = session.detector
        pre_roll, pending_pcm = bytearray(), bytearray()
        started, phrases, last_partial = False, [], ""
        prediction = None
        while not session.cancelled.is_set():
            try:
                pcm = session.pcm.get(timeout=0.1)
            except queue.Empty:
                continue
            pending_pcm.extend(pcm)
            while len(pending_pcm) >= detector.frame_bytes and not session.cancelled.is_set():
                frame = bytes(pending_pcm[:detector.frame_bytes])
                del pending_pcm[:detector.frame_bytes]
                ended = detector.feed(frame, vad.probability(frame))
                audio = frame
                if not started:
                    pre_roll.extend(frame)
                    if len(pre_roll) > 19200:
                        del pre_roll[:-19200]
                    if not detector.has_speech:
                        continue
                    started = True
                    audio = bytes(pre_roll)
                    pre_roll.clear()
                # Vosk segments are text fragments, never the user's turn end.
                if recognizer.AcceptWaveform(audio):
                    phrases.append(_text(recognizer.Result()))
                    partial = "".join(phrases)
                else:
                    partial = "".join(phrases) + _text(recognizer.PartialResult(), "partial")
                partial = partial[:2000]
                if partial and partial != last_partial:
                    last_partial = partial
                    self._emit(self._signals.partial, session.generation, partial)
                if ended:
                    break
            if session.cancelled.is_set():
                return
            # Drain all already queued audio before confirming a prediction.
            # A user resuming during synchronous ONNX inference invalidates the
            # old token, instead of losing the queued rest of their sentence.
            if not detector.finished and (pending_pcm or not session.pcm.empty()):
                continue
            if prediction is not None:
                candidate, score, inference_ms = prediction
                detector.resolve(candidate, score, inference_ms)
                prediction = None
            if detector.finished:
                text = ("".join(phrases) + _text(recognizer.FinalResult()))[:2000]
                if not session.cancelled.is_set():
                    self._emit(self._signals.diagnostics, session.generation, detector.diagnostics())
                    self._emit(self._signals.utterance, session.generation, text)
                return
            candidate = detector.candidate_if_ready()
            if candidate is not None:
                start = time.perf_counter()
                score = turn.predict(detector.audio_window)
                prediction = (candidate, score, (time.perf_counter() - start) * 1000)
                if session.cancelled.is_set():
                    return
                # No PCM arrived while predicting: resolve now. Otherwise the
                # outer loop processes every queued frame before this result.
                if session.pcm.empty() and not pending_pcm:
                    detector.resolve(*prediction)
                    prediction = None
                    if detector.finished:
                        text = ("".join(phrases) + _text(recognizer.FinalResult()))[:2000]
                        if not session.cancelled.is_set():
                            self._emit(self._signals.diagnostics, session.generation, detector.diagnostics())
                            self._emit(self._signals.utterance, session.generation, text)
                        return

    def _current(self, generation):
        return self._active and generation == self._generation and self._session is not None

    @Slot(int)
    def _prepared(self, generation):
        if not self._current(generation):
            return
        try:
            audio_device = find_audio_input(self.preferred_device_name) if self.preferred_device_name else QMediaDevices.defaultAudioInput()
            if audio_device is None or audio_device.isNull():
                self._fail("没有可用的麦克风。请连接设备并检查系统麦克风权限。")
                return
            fmt, _ = choose_capture_format(audio_device)
            if fmt is None:
                self._fail("麦克风没有可用的 PCM 格式，请更换设备。")
                return
            self._capture_fmt = fmt
            source = QAudioSource(audio_device, fmt, self)
            self._source = source
            self._input_id = bytes(audio_device.id())
            source.setBufferSize(max(self._session.chunk_bytes * 2, int(fmt.sampleRate() * fmt.channelCount() * 2 // 5)))
            source.stateChanged.connect(lambda state, g=generation, s=source: self._source_state(g, s, state))
            self._opening = True
            self._device = source.start()
            self._opening = False
            if self._device is None or source.error().value != QAudio.Error.NoError.value:
                self._fail("麦克风启动失败，请检查权限或设备是否被占用。")
                return
            self._device.readyRead.connect(lambda g=generation, s=source: self._read(g, s))
            self._last_pcm = time.monotonic()
            self._watchdog.start()
            self.ready.emit()
            # Some backends already have PCM buffered before readyRead is wired.
            self._read(generation, source)
        except (OSError, RuntimeError):
            self._opening = False
            self._fail("麦克风未能启动，请检查默认输入设备及系统麦克风权限。")

    def _read(self, generation, source):
        if not self._current(generation) or source is not self._source or self._device is None:
            return
        try:
            pcm = bytes(self._device.readAll())
            if not pcm:
                return
            self._last_pcm = time.monotonic()
            fmt = self._capture_fmt
            if fmt is not None and (fmt.sampleRate(), fmt.channelCount(), fmt.sampleFormat()) != (
                16000, 1, QAudioFormat.SampleFormat.Int16,
            ):
                frame_bytes = fmt.bytesPerFrame()
                self._native_pcm.extend(pcm)
                complete = len(self._native_pcm) // frame_bytes * frame_bytes
                if not complete:
                    return
                pcm = convert_pcm_to_16k_mono_int16(bytes(self._native_pcm[:complete]), fmt)
                del self._native_pcm[:complete]
            session = self._session
            if len(pcm) > _QUEUE_BYTES:
                self._fail("麦克风数据积压，已停止持续收音，请稍后重新开始。")
                return
            self._pending_pcm.extend(pcm)
            while len(self._pending_pcm) >= session.chunk_bytes:
                session.pcm.put_nowait(bytes(self._pending_pcm[:session.chunk_bytes]))
                del self._pending_pcm[:session.chunk_bytes]
        except queue.Full:
            self._fail("语音识别处理不及，已停止持续收音，请关闭占用资源的程序后重试。")
        except (OSError, RuntimeError):
            self._fail("麦克风连接中断，请检查设备后重新开始。")

    def _source_state(self, generation, source, state):
        if not self._current(generation) or source is not self._source or self._opening:
            return
        if source.error().value != QAudio.Error.NoError.value or state.value == QAudio.State.StoppedState.value:
            self._fail("麦克风连接中断或设备不可用，请检查后重新开始。")

    def _inputs_changed(self):
        if self._active and self._input_id is not None:
            if not any(bytes(device.id()) == self._input_id for device in QMediaDevices.audioInputs()):
                self._fail("正在使用的麦克风已断开，请连接设备后重新开始。")

    def _check_device(self):
        if self._active and self._source is not None and time.monotonic() - self._last_pcm > 4.0:
            self._fail("麦克风没有继续提供音频，已停止收音，请检查设备和权限。")

    @Slot(int, str)
    def _partial(self, generation, text):
        if self._current(generation):
            self.partial.emit(text)

    @Slot(int, str)
    def _utterance(self, generation, text):
        if self._current(generation):
            self.stop()
            self.utterance.emit(text)

    @Slot(int, str)
    def _worker_error(self, generation, message):
        if self._current(generation):
            self._fail(message)

    @Slot(int, object)
    def _diagnostics(self, generation, report):
        if self._current(generation):
            self.diagnostics.emit(report)

    @Slot(int)
    def _worker_finished(self, generation):
        self._sessions.pop(generation, None)
        self._threads.pop(generation, None)

    def _fail(self, message):
        self.stop()
        self.error.emit(message)
