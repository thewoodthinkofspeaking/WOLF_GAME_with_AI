"""Qt PCM recording (with auto-resampling), synchronized neural TTS, startup precache & fallback."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import wave
import threading
from pathlib import Path
from PySide6.QtCore import QObject, Signal, QTimer, QLocale, QThreadPool, QUrl, Qt
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QAudio, QMediaDevices, QMediaPlayer, QAudioOutput
from PySide6.QtTextToSpeech import QTextToSpeech
from whale_pet.config import ROOT
from whale_pet.workers import Job
from .devices import choose_capture_format, convert_pcm_to_16k_mono_int16, find_audio_input
from .neural_tts import NeuralTTS, VoiceOptions


class Recorder(QObject):
    error = Signal(str)
    stopped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = None
        self.device = None
        self.data = bytearray()
        self.path = None
        self._capture_fmt: QAudioFormat | None = None
        self.preferred_device_name: str = ""
        self.limit = QTimer(self)
        self.limit.setSingleShot(True)
        self.limit.timeout.connect(self.stop)

    @property
    def active(self):
        return self.source is not None

    def start(self, path: Path, *, device_name: str | None = None):
        if self.active:
            return
        name = self.preferred_device_name if device_name is None else device_name
        audio_device = find_audio_input(name)
        if audio_device is None or audio_device.isNull():
            self.error.emit("没有检测到可用的麦克风，请检查麦克风连接与系统权限。")
            return
        fmt, _is_16k = choose_capture_format(audio_device)
        if fmt is None:
            self.error.emit("所选麦克风没有可用的 PCM 格式。")
            return
        self._capture_fmt = fmt
        self.data.clear()
        self.path = path
        self.source = QAudioSource(audio_device, fmt, self)
        self.source.setBufferSize(max(32000, int(fmt.sampleRate() * fmt.channelCount() * 2)))
        self.device = self.source.start()
        if self.device is None or self.source.error().value != QAudio.Error.NoError.value:
            self._discard()
            # Try another available microphone if preferred/Bluetooth headset failed
            for alt in QMediaDevices.audioInputs():
                if alt.id() == audio_device.id():
                    continue
                alt_fmt, _ = choose_capture_format(alt)
                if alt_fmt is None:
                    continue
                self._capture_fmt = alt_fmt
                self.source = QAudioSource(alt, alt_fmt, self)
                self.source.setBufferSize(max(32000, int(alt_fmt.sampleRate() * alt_fmt.channelCount() * 2)))
                self.device = self.source.start()
                if self.device is not None and self.source.error().value == QAudio.Error.NoError.value:
                    break
                self._discard()
        if self.device is None:
            self._discard()
            self.error.emit("麦克风启动失败，请切换麦克风设备或检查系统权限。")
            return
        self.device.readyRead.connect(self._read)
        self.limit.start(30000)

    def _read(self):
        if self.device:
            self.data.extend(bytes(self.device.readAll()))

    def _discard(self):
        self.limit.stop()
        if self.source:
            self.source.stop()
            self.source.deleteLater()
        self.source = self.device = None

    def stop(self):
        if not self.active:
            return
        if self.device:
            self.data.extend(bytes(self.device.readAll()))
        self._discard()
        raw = bytes(self.data)
        self.data.clear()
        if self._capture_fmt is not None:
            raw = convert_pcm_to_16k_mono_int16(raw, self._capture_fmt)
        if len(raw) < 6400:
            self.error.emit("录音太短或未收到声音，请在设置/舞台切换本机麦克风阵列后重试。")
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with wave.open(str(self.path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(raw)
        except (OSError, wave.Error):
            self.error.emit("录音未能保存，请检查项目 runtime 文件夹的写入权限。")
            return
        self.stopped.emit(str(self.path))

    def cancel(self):
        self._discard()
        self.data.clear()


class Speaker(QObject):
    """Neural character voice with instant prepared playback, startup precache & fallback."""
    speaking = Signal(bool)
    playback_started = Signal()
    error = Signal(str)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self._generation = 0
        self._active = False
        self._mode = None
        self._text = ""
        self._prefer_male = False
        self._cancel_event = None
        self._player = None
        self._output = None
        self._system_tts = None
        self._native_started = False
        self._playback_announced = False
        self._jobs = {}
        self._pool = QThreadPool.globalInstance()
        self._precache_stop = threading.Event()
        self._start_timer = QTimer(self)
        self._start_timer.setSingleShot(True)
        self._start_timer.timeout.connect(self._start_timeout)
        self.tts = QTextToSpeech(self)
        self.configure()

    def configure(self):
        self.stop()
        self._configure_native(self.tts)

    def _configure_native(self, engine, *, prefer_male: bool = False):
        voices = engine.availableVoices()
        preferred = None
        if prefer_male:
            preferred = next(
                (v for v in voices if v.locale().language() == QLocale.Language.Chinese and "Kangkang" in v.name()),
                None,
            )
        if preferred is None:
            preferred = next((v for v in voices if v.name() == self.settings.voice_name), None)
        if preferred is None:
            preferred = next((v for v in voices if v.locale().language() == QLocale.Language.Chinese), None)
        if preferred is not None:
            engine.setVoice(preferred)
        engine.setRate(-0.02 if prefer_male else -0.05)
        engine.setVolume(0.88)

    def voices(self):
        return [(v.name(), v.locale().name()) for v in self.tts.availableVoices()]

    def voice_options_for(self, *, character=None, tone: str = "idle") -> VoiceOptions:
        voice = getattr(self.settings, "tts_voice", "zh-CN-XiaoyiNeural")
        rate = getattr(self.settings, "tts_rate", "+8%")
        pitch = getattr(self.settings, "tts_pitch", "+14Hz")
        if character:
            voice = character.voice
            rate_offset = {"happy": 4, "sad": -5, "surprised": 4, "nervous": 5, "skeptical": -3}.get(tone, 0)
            pitch_offset = {"happy": 3, "sad": -3, "surprised": 5, "nervous": 4, "skeptical": -3}.get(tone, 0)
            clamped_rate = max(-16, min(20, int(character.rate) + rate_offset))
            clamped_pitch = max(-14, min(20, int(character.pitch) + pitch_offset))
            rate = f"{clamped_rate:+d}%"
            pitch = f"{clamped_pitch:+d}Hz"
        return VoiceOptions(
            voice=voice,
            rate=rate,
            pitch=pitch,
            volume=getattr(self.settings, "tts_volume", "+0%"),
            timeout=getattr(self.settings, "tts_timeout", 20.0),
        )

    def prepare_speech(
        self,
        text: str,
        *,
        character=None,
        tone: str = "idle",
        cancelled: threading.Event | None = None,
    ) -> Path | None:
        """Synchronously synthesize/cache MP3 in a worker thread for zero-lag synced playback."""
        text = str(text or "").strip()
        if not self.settings.voice_enabled or not text:
            return None
        if getattr(self.settings, "tts_backend", "edge") == "system":
            return None
        options = self.voice_options_for(character=character, tone=tone)
        try:
            return NeuralTTS(replace(options, timeout=min(options.timeout, 8.0))).synthesize(
                text, ROOT / "runtime" / "tts_cache", cancelled
            )
        except Exception:
            return None

    def precache_async(self, items: list[tuple[str, object | None, str]]) -> None:
        """Warm up local MP3 cache in background threads on app startup."""
        if not self.settings.voice_enabled or getattr(self.settings, "tts_backend", "edge") == "system":
            return
        cache_dir = ROOT / "runtime" / "tts_cache"
        tasks = [
            (str(text).strip(), self.voice_options_for(character=char, tone=tone))
            for text, char, tone in items
            if str(text or "").strip()
        ]
        if not tasks:
            return

        def runner():
            with ThreadPoolExecutor(max_workers=3, thread_name_prefix="tts-precache") as ex:
                for text, opts in tasks:
                    if self._precache_stop.is_set():
                        return
                    ex.submit(self._precache_one, text, opts, cache_dir)

        threading.Thread(target=runner, name="tts-precache-coord", daemon=True).start()

    def _precache_one(self, text: str, opts: VoiceOptions, cache_dir: Path) -> None:
        if self._precache_stop.is_set():
            return
        try:
            NeuralTTS(opts).synthesize(text, cache_dir, self._precache_stop)
        except Exception:
            pass

    def play_prepared(self, path: Path | None, text: str, *, character=None, tone: str = "idle") -> bool:
        """Play prepared audio, or use a local voice when preparation failed."""
        if path is None or not Path(path).is_file():
            self.stop()
            if not self.settings.voice_enabled or not text.strip():
                return False
            self._text = text.strip()
            active = self._speak_system(self._generation, self._text)
            if active and getattr(self.settings, "tts_backend", "edge") != "system":
                self.error.emit("本句联网配音未就绪，使用本机朗读。")
            return active
        self.stop()
        text = str(text or "").strip()
        if not self.settings.voice_enabled:
            return False
        self._text = text
        self._prefer_male = bool(character and getattr(character, "key", "") == "host")
        generation = self._generation
        self._mode = "synthesizing"
        self._set_active(True)
        self._audio_ready(generation, Path(path))
        return True

    def say(self, text: str, *, character=None, tone="idle"):
        self.stop()
        text = text.strip()
        if not self.settings.voice_enabled or not text:
            return False
        self._text = text
        self._prefer_male = bool(character and getattr(character, "key", "") == "host")
        generation = self._generation
        if getattr(self.settings, "tts_backend", "edge") == "system":
            return self._speak_system(generation, text)
        options = self.voice_options_for(character=character, tone=tone)
        # Fast path: if MP3 is ALREADY cached, play instantaneously without spinning up a job!
        tts_service = NeuralTTS(options)
        cache_dir = ROOT / "runtime" / "tts_cache"
        cached_file = cache_dir / tts_service._cache_name(text)
        if tts_service._complete(cached_file):
            self._mode = "synthesizing"
            self._set_active(True)
            self._audio_ready(generation, cached_file)
            return True
        cancel = threading.Event()
        self._cancel_event = cancel
        self._mode = "synthesizing"
        self._set_active(True)
        job = Job(lambda: tts_service.synthesize(text, cache_dir, cancel))
        self._jobs[id(job)] = job
        job.signals.result.connect(lambda path, g=generation: self._audio_ready(g, path), Qt.ConnectionType.QueuedConnection)
        job.signals.error.connect(lambda message, g=generation: self._neural_failed(g), Qt.ConnectionType.QueuedConnection)
        job.signals.finished.connect(lambda key=id(job): self._jobs.pop(key, None), Qt.ConnectionType.QueuedConnection)
        self._pool.start(job)
        return True

    def stop(self):
        self._generation += 1
        self._mode = None
        self._text = ""
        self._playback_announced = False
        self._start_timer.stop()
        if self._cancel_event is not None:
            self._cancel_event.set()
            self._cancel_event = None
        self._drop_player()
        self._drop_system()
        self._set_active(False)

    def shutdown(self):
        self._precache_stop.set()
        self.stop()

    @property
    def active(self):
        return self._active

    def _set_active(self, active):
        if self._active != active:
            self._active = active
            self.speaking.emit(active)

    def _audio_ready(self, generation, path):
        if generation != self._generation or self._mode != "synthesizing":
            return
        self._cancel_event = None
        self._mode = "edge_playing"
        try:
            player = QMediaPlayer(self)
            output = QAudioOutput(player)
            output.setVolume(0.88)
            player.setAudioOutput(output)
            self._player, self._output = player, output
            player.mediaStatusChanged.connect(lambda status, g=generation, p=player: self._media_status(g, p, status))
            player.playbackStateChanged.connect(lambda state, g=generation, p=player: self._playback_state(g, p, state))
            player.errorOccurred.connect(lambda error, message, g=generation, p=player: self._media_error(g, p))
            self._start_timer.start(5000)
            player.setSource(QUrl.fromLocalFile(str(path)))
            if self._player is player and self._mode == "edge_playing":
                player.play()
        except (OSError, RuntimeError):
            self._fallback(generation)

    def _media_status(self, generation, player, status):
        if generation != self._generation or player is not self._player or self._mode != "edge_playing":
            return
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._finish(generation)
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._fallback(generation)

    def _playback_state(self, generation, player, state):
        if generation == self._generation and player is self._player and state == QMediaPlayer.PlaybackState.PlayingState:
            self._start_timer.stop()
            self._announce_playback()

    def _announce_playback(self):
        if not self._playback_announced:
            self._playback_announced = True
            self.playback_started.emit()

    def _media_error(self, generation, player):
        if generation == self._generation and player is self._player and self._mode == "edge_playing":
            self._fallback(generation)

    def _neural_failed(self, generation):
        if generation == self._generation and self._mode == "synthesizing":
            self._fallback(generation)

    def _fallback(self, generation):
        if generation != self._generation or self._mode not in {"synthesizing", "edge_playing"}:
            return
        self._start_timer.stop()
        self._mode = "fallback"
        self._cancel_event = None
        self._drop_player()
        if self._speak_system(generation, self._text):
            self.error.emit("联网配音暂时不可用，已切回本机备用声音。")

    def _speak_system(self, generation, text):
        if generation != self._generation:
            return False
        if not self.tts.availableVoices():
            self._mode = None
            self._set_active(False)
            self.error.emit("没有可用的本机备用声音，请检查网络或安装 Windows 中文语音包。")
            return False
        try:
            engine = QTextToSpeech(self)
            self._configure_native(engine, prefer_male=getattr(self, "_prefer_male", False))
            self._system_tts = engine
            self._native_started = False
            engine.stateChanged.connect(lambda state, g=generation, t=engine: self._system_state(g, t, state))
            engine.errorOccurred.connect(lambda error, message, g=generation, t=engine: self._system_error(g, t))
            self._mode = "system"
            self._set_active(True)
            self._start_timer.start(5000)
            engine.say(text)
            if self._system_tts is engine and engine.state() == QTextToSpeech.State.Error:
                self._system_error(generation, engine)
            return self._active
        except RuntimeError:
            self._finish(generation)
            self.error.emit("本机朗读未能启动，请检查系统声音与默认输出设备。")
            return False

    def _system_state(self, generation, engine, state):
        if generation != self._generation or engine is not self._system_tts or self._mode != "system":
            return
        if state == QTextToSpeech.State.Speaking:
            self._native_started = True
            self._start_timer.stop()
            self._announce_playback()
        elif state == QTextToSpeech.State.Ready and self._native_started:
            self._finish(generation)
        elif state == QTextToSpeech.State.Error:
            self._system_error(generation, engine)

    def _system_error(self, generation, engine):
        if generation == self._generation and engine is self._system_tts and self._mode == "system":
            self._finish(generation)
            self.error.emit("本机朗读不可用，请检查系统声音与默认输出设备。")

    def _start_timeout(self):
        if self._mode == "edge_playing":
            self._fallback(self._generation)
        elif self._mode == "system" and not self._native_started:
            self._finish(self._generation)
            self.error.emit("朗读设备没有开始播放，请检查系统默认声音输出。")

    def _finish(self, generation):
        if generation != self._generation:
            return
        self._mode = None
        self._start_timer.stop()
        self._drop_player()
        self._drop_system()
        self._set_active(False)

    def _drop_player(self):
        player, self._player = self._player, None
        self._output = None
        if player is not None:
            player.stop()
            player.deleteLater()

    def _drop_system(self):
        engine, self._system_tts = self._system_tts, None
        if engine is not None:
            engine.stop()
            engine.deleteLater()
