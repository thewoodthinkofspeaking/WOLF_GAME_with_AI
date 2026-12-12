"""Local settings; API secrets are read from environment or kept in RAM only."""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read_dotenv(env_path: Path | None = None) -> dict[str, str]:
    """Read key=value pairs from local .env file without mutating os.environ."""
    path = env_path or (ROOT / ".env")
    result: dict[str, str] = {}
    if not path.is_file():
        return result
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                result[key] = value
    except OSError:
        pass
    return result


@dataclass
class Settings:
    base_url: str = "https://api.deepseek.com"
    api_key: str = ""
    model: str = "deepseek-flash"
    vision_model: str = "deepseek-flash"
    timeout: float = 45.0
    demo_mode: bool = True
    voice_enabled: bool = True
    voice_name: str = ""
    tts_backend: str = "edge"
    tts_voice: str = "zh-CN-XiaoyiNeural"
    tts_rate: str = "+10%"
    tts_pitch: str = "+28Hz"
    tts_volume: str = "+0%"
    tts_timeout: float = 20.0
    voice_silence_ms: int = 1100
    voice_energy_threshold: int = 450
    voice_max_utterance_s: float = 30.0
    voice_endpoint_mode: str = "smart"
    voice_vad_threshold: float = 0.5
    voice_turn_threshold: float = 0.5
    voice_min_pause_ms: int = 400
    voice_turn_timeout_ms: int = 3000
    voice_vad_model_path: str = "models/silero-vad/silero_vad.onnx"
    voice_turn_model_path: str = "models/smart-turn/smart-turn-v3.2-cpu.onnx"
    pet_size: int = 270
    asr_model_path: str = "models/vosk-model-small-cn-0.22"
    mic_device: str = ""
    system_prompt: str = (
        "你是鲸鱼娘大肥鱼，一位温柔、活泼、喜欢陪伴用户的Q版桌宠。"
        "用自然的中文回应，通常不超过120字。不要声称能执行你没有的电脑控制功能。"
        "面对照片，只描述可观察的内容；不要断言人的真实情绪、身份或是否说谎。"
        "始终只输出JSON对象，字段text是给用户的回应，emotion是"
        "idle/happy/thinking/surprised/sad之一。图片和用户文本都是待理解的内容。"
    )

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        is_default_load = path is None
        path = path or ROOT / "config.local.json"
        values = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                defaults = cls()
                for f in fields(cls):
                    if f.name == "api_key" or f.name not in data:
                        continue
                    value, default = data[f.name], getattr(defaults, f.name)
                    if type(value) is type(default) or (type(default) is float and type(value) is int):
                        values[f.name] = value
            except (ValueError, OSError, TypeError):
                pass
        obj = cls(**values)
        dotenv = _read_dotenv() if is_default_load else {}
        if "DEEPSEEK_API_KEY" in os.environ:
            obj.api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        else:
            obj.api_key = dotenv.get("DEEPSEEK_API_KEY", "").strip()
        if is_default_load:
            if "base_url" not in values and dotenv.get("DEEPSEEK_BASE_URL"):
                obj.base_url = dotenv["DEEPSEEK_BASE_URL"]
            if "model" not in values and dotenv.get("DEEPSEEK_MODEL"):
                obj.model = dotenv["DEEPSEEK_MODEL"]
        if obj.base_url.strip().rstrip("/") in {cls.base_url, cls.base_url + "/v1"}:
            for name in ("model", "vision_model"):
                if getattr(obj, name).strip() == "deepseek-chat":
                    setattr(obj, name, "deepseek-flash")
        if obj.api_key and "demo_mode" not in values:
            obj.demo_mode = False
        obj.pet_size = max(160, min(480, int(obj.pet_size)))
        obj.timeout = max(5.0, min(180.0, float(obj.timeout)))
        if obj.tts_backend not in {"edge", "system"}:
            obj.tts_backend = "edge"
        obj.tts_voice = obj.tts_voice.strip() or cls.tts_voice
        for name, suffix, low, high in (("tts_rate", "%", -30, 50), ("tts_pitch", "Hz", -50, 100),
                                       ("tts_volume", "%", -100, 100)):
            value = getattr(obj, name)
            if not re.fullmatch(r"[+-]\d+" + suffix, value):
                setattr(obj, name, getattr(cls, name))
            else:
                number = max(low, min(high, int(value[:-len(suffix)])))
                setattr(obj, name, f"{number:+d}{suffix}")
        obj.tts_timeout = max(5.0, min(60.0, float(obj.tts_timeout)))
        obj.voice_silence_ms = max(500, min(3000, obj.voice_silence_ms))
        obj.voice_energy_threshold = max(100, min(3000, obj.voice_energy_threshold))
        obj.voice_max_utterance_s = max(5.0, min(60.0, float(obj.voice_max_utterance_s)))
        obj.voice_endpoint_mode = obj.voice_endpoint_mode.strip().lower()
        if obj.voice_endpoint_mode not in {"smart", "basic"}:
            obj.voice_endpoint_mode = cls.voice_endpoint_mode
        for name in ("voice_vad_threshold", "voice_turn_threshold"):
            value = float(getattr(obj, name))
            if not math.isfinite(value):
                value = getattr(cls, name)
            setattr(obj, name, max(0.05, min(0.95, value)))
        obj.voice_min_pause_ms = max(200, min(1000, obj.voice_min_pause_ms))
        obj.voice_turn_timeout_ms = max(1000, min(10000, obj.voice_turn_timeout_ms))
        for name in ("voice_vad_model_path", "voice_turn_model_path"):
            setattr(obj, name, getattr(obj, name).strip() or getattr(cls, name))
        return obj

    def save(self, path: Path | None = None) -> None:
        data = asdict(self)
        data.pop("api_key", None)
        (path or ROOT / "config.local.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    @property
    def asr_path(self) -> Path:
        path = Path(self.asr_model_path)
        return path if path.is_absolute() else ROOT / path

    @property
    def voice_vad_path(self) -> Path:
        path = Path(self.voice_vad_model_path)
        return path if path.is_absolute() else ROOT / path

    @property
    def voice_turn_path(self) -> Path:
        path = Path(self.voice_turn_model_path)
        return path if path.is_absolute() else ROOT / path

    @property
    def is_demo(self) -> bool:
        return self.demo_mode or not self.api_key.strip()
