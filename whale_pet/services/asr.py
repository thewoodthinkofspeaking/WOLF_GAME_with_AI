"""Offline Chinese speech recognition, loaded only when first requested."""
from __future__ import annotations

import json
from pathlib import Path
import threading
import wave


class ASRError(RuntimeError):
    """Readable recognition/setup failure."""


class VoskRecognizer:
    def __init__(self, model_path: Path | str):
        self.model_path = Path(model_path)
        self._model = None
        self._lock = threading.Lock()

    def transcribe(self, wav_path: Path | str) -> str:
        """Read a mono, 16 kHz, signed 16-bit PCM WAV; no network calls."""
        try:
            audio = wave.open(str(wav_path), "rb")
        except (OSError, EOFError, wave.Error):
            raise ASRError("无法读取录音，请重新录制或选择有效的 WAV 文件。") from None
        with audio:
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2 or audio.getframerate() != 16000 or audio.getcomptype() != "NONE":
                raise ASRError("录音格式需要为 16 kHz、单声道、16 位 PCM WAV。")
            if not audio.getnframes():
                raise ASRError("录音为空，请说话后再结束录音。")
            if audio.getnframes() > 16000 * 120:
                raise ASRError("单次录音请控制在 2 分钟以内。")
            if not (self.model_path / "am" / "final.mdl").is_file() or not (self.model_path / "conf" / "model.conf").is_file():
                raise ASRError("尚未找到中文语音模型，请先运行 scripts/download_asr_model.py 下载模型。")
            try:
                import vosk
            except (ImportError, OSError):
                raise ASRError("语音识别依赖尚未安装或无法加载，请安装 requirements.txt 后重启程序。") from None
            try:
                with self._lock:
                    if self._model is None:
                        vosk.SetLogLevel(-1)
                        self._model = vosk.Model(str(self.model_path))
                    recognizer = vosk.KaldiRecognizer(self._model, 16000)
                    phrases: list[str] = []
                    while chunk := audio.readframes(4000):
                        if recognizer.AcceptWaveform(chunk):
                            phrases.append(json.loads(recognizer.Result()).get("text", ""))
                    phrases.append(json.loads(recognizer.FinalResult()).get("text", ""))
            except Exception:
                raise ASRError("语音识别失败，请检查模型文件完整性后重试。") from None
        text = "".join(phrases).replace(" ", "").strip()
        if not text:
            raise ASRError("没有识别到清晰语音，请靠近麦克风再试一次。")
        return text
