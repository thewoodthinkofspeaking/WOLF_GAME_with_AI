"""Local device features and MindSpore intent scoring with optional Windows CUDA."""
from __future__ import annotations

from dataclasses import dataclass, replace
import os
from pathlib import Path
from time import perf_counter

import numpy as np

from .cuda_distance import CudaDistance, CudaError


INTENTS = ("质疑指控", "辩解自证", "站边支持", "犹豫思考", "惊慌紧张", "附和玩笑")
STATES = {
    "idle": "待机呼吸",
    "listening": "专注倾听",
    "skeptical": "眯眼怀疑",
    "surprised": "震惊后仰",
    "nervous": "心虚冒汗",
    "speaking": "激情发言",
    "happy": "得意大笑",
    "eliminated": "出局石化",
}
REACTIONS = ("surprised", "skeptical", "listening", "skeptical", "nervous", "happy")

# Feature dimensions: (RMS level, acoustic attack, short-window variation, smile cue, face motion)
PRESETS = (
    (0.93, 0.88, 0.44, 0.03, 0.22),  # 0: 质疑指控
    (0.70, 0.40, 0.66, 0.01, 0.52),  # 1: 辩解自证
    (0.45, 0.19, 0.21, 0.55, 0.24),  # 2: 站边支持
    (0.22, 0.08, 0.11, 0.01, 0.09),  # 3: 犹豫思考
    (0.57, 0.71, 0.80, 0.01, 0.82),  # 4: 惊慌紧张
    (0.65, 0.34, 0.56, 0.95, 0.49),  # 5: 附和玩笑
)

# Personality-conditioned micro-reaction table: character_key -> tuple of 6 poses for INTENTS
CHARACTER_INTENT_REACTIONS: dict[str, tuple[str, ...]] = {
    "deepseek": ("surprised", "skeptical", "happy", "listening", "nervous", "happy"),
    "chatgpt": ("skeptical", "skeptical", "listening", "skeptical", "skeptical", "happy"),
    "gemini": ("surprised", "happy", "happy", "skeptical", "surprised", "happy"),
    "claude": ("skeptical", "skeptical", "listening", "skeptical", "listening", "happy"),
    "qwen": ("skeptical", "surprised", "listening", "skeptical", "nervous", "happy"),
    "glm": ("skeptical", "listening", "listening", "skeptical", "skeptical", "listening"),
    "kimi": ("listening", "skeptical", "happy", "skeptical", "nervous", "happy"),
    "grok": ("happy", "skeptical", "happy", "skeptical", "happy", "happy"),
    "doubao": ("surprised", "listening", "happy", "listening", "nervous", "happy"),
}

SPEECH_CUE_TO_INTENT: dict[str, int] = {
    "surprised": 0,
    "skeptical": 0,
    "nervous": 4,
    "sad": 3,
    "thinking": 3,
    "happy": 5,
    "speaking": 1,
    "listening": 2,
    "idle": 2,
}


def reaction_for_character(
    intent_index: int | None,
    character_key: str,
    *,
    is_wolf: bool = False,
    is_targeted: bool = False,
) -> str:
    """Compute a character's micro-reaction pose using personality & situational weights."""
    if intent_index is None or not (0 <= intent_index < len(INTENTS)):
        return "idle"
    if is_targeted:
        if intent_index == 0:
            return "nervous" if is_wolf else "surprised"
        if intent_index == 2:
            return "happy"
    if is_wolf and intent_index in (0, 4):
        return "nervous" if character_key in {"deepseek", "doubao", "kimi", "qwen"} else "skeptical"
    table = CHARACTER_INTENT_REACTIONS.get(character_key, REACTIONS)
    return table[intent_index]


def infer_intent_from_text(text: str, emotion: str = "idle") -> int:
    """Fast heuristic text + emotion cue fusion for peer-AI reactions during discussion."""
    lower = text.strip()
    if any(k in lower for k in ("狼", "投", "查杀", "悍跳", "有问题", "矛盾", "怀疑", "出局", "漏洞", "穿帮", "杂鱼")):
        return 0
    if any(k in lower for k in ("我是好人", "不是狼", "别投我", "冤枉", "解释", "自证", "相信我")):
        return 1
    if any(k in lower for k in ("站边", "认同", "同意", "支持", "金水", "保", "可信")):
        return 2
    if any(k in lower for k in ("哈哈", "笑死", "乐子", "开玩笑", "抽象", "吃瓜", "可爱")):
        return 5
    if any(k in lower for k in ("慌", "紧张", "完蛋", "救命", "别刀")):
        return 4
    return SPEECH_CUE_TO_INTENT.get(emotion, 3)


@dataclass(frozen=True)
class Reaction:
    index: int | None
    state: str
    scores: tuple[float, ...]
    ms: float
    backend: str = "MindSpore CPU"
    camera_expression: str = ""
    mic_tone: str = ""
    face_rect: tuple[int, int, int, int] | None = None
    mic_level: float = 0.0


class ReactionState:
    """Keep transient poses readable and ignore brief silent gaps."""

    def __init__(self):
        self.state = "idle"
        self.until = 0.0

    def apply(self, desired: str, now: float) -> str:
        if desired == self.state:
            if desired != "idle":
                self.until = now + 0.38
        elif now >= self.until or desired == "surprised":
            self.state = desired
            self.until = now + 0.38 if desired != "idle" else 0.0
        return self.state


class MindSporeIntent:
    def __init__(self):
        import mindspore as ms

        self.ms = ms
        ms.set_context(mode=ms.PYNATIVE_MODE)
        ms.set_device("CPU")
        self.prototypes = ms.Tensor(PRESETS, ms.float32)
        self.cuda = None
        self.backend = "MindSpore CPU"
        if os.name == "nt" and os.getenv("WHALE_PET_COMPUTE", "").lower() != "cpu":
            try:
                self.cuda = CudaDistance(np.asarray(PRESETS, dtype=np.float32))
                self.backend = f"CUDA · {self.cuda.name} + MindSpore"
            except (CudaError, OSError) as exc:
                self.backend = f"MindSpore CPU（CUDA 不可用：{exc}）"

    def _distances(self, features, mask):
        ms = self.ms
        if self.cuda is not None:
            try:
                return ms.Tensor(self.cuda.compute(features, mask), ms.float32)
            except CudaError as exc:
                self.cuda.close()
                self.cuda = None
                self.backend = f"MindSpore CPU（CUDA 运行失败：{exc}）"
        delta = self.prototypes - ms.Tensor(features, ms.float32)
        return ms.ops.sum(ms.ops.square(delta) * ms.Tensor(mask, ms.float32), dim=1)

    def classify(self, features, mask=(1, 1, 1, 1, 1)):
        start = perf_counter()
        scores = tuple(map(float, self.ms.ops.softmax(-12 * self._distances(features, mask)).asnumpy()))
        index = max(range(len(scores)), key=scores.__getitem__)
        return Reaction(index, REACTIONS[index], scores, (perf_counter() - start) * 1000, self.backend)


def _describe_mic_tone(voiced: bool, level: float, rise: float, variation: float) -> str:
    if not voiced:
        return "麦克风待机"
    if level >= 0.72 and rise >= 0.45:
        return "高声质疑"
    if variation >= 0.55:
        return "语速急促"
    if level >= 0.35:
        return "清晰陈述"
    return "低声犹豫"


class LocalPerception:
    """Combines live camera facial expression cues and live microphone voice cues."""

    def __init__(self, model_factory=MindSporeIntent):
        self.model = None
        self.model_factory = model_factory
        self._face_cascade = None
        self._smile_cascade = None

    def sample(self, pcm: bytes, previous_level: float, frame, previous_face, preset=None):
        if self.model is None:
            self.model = self.model_factory()
        if preset is not None:
            result = self.model.classify(PRESETS[preset])
            preset_expr = ("皱眉质疑", "急切辩解", "微笑点头", "低眉思考", "惊慌睁眼", "大笑放松")[preset]
            preset_mic = ("高声质疑", "急促辩解", "温和肯定", "低声停顿", "声线微颤", "轻松笑语")[preset]
            return replace(result, camera_expression=preset_expr, mic_tone=preset_mic, mic_level=PRESETS[preset][0]), 0.0, None

        face = None
        smile = motion = brow_tension = 0.0
        face_rect = None
        cam_expr = ""
        if frame is not None:
            face, smile, motion, brow_tension, face_rect, cam_expr = self._visual_cues(frame, previous_face)

        samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        level = rise = variation = 0.0
        if samples.size >= 320:
            windows = samples[:samples.size // 160 * 160].reshape(-1, 160)
            energy = np.sqrt(np.mean(windows ** 2, axis=1))
            level = min(1.0, float(np.mean(energy)) * 10.0)
            rise = min(1.0, max(0.0, level - previous_level) * 2.0)
            variation = min(1.0, float(np.std(energy)) * 15.0)
        voiced = level >= 0.045
        mic_tone = _describe_mic_tone(voiced, level, rise, variation) if pcm else ""
        visual_active = face is not None and (smile > 0.0 or motion >= 0.18 or brow_tension >= 0.58)
        if not voiced and not visual_active:
            return (
                Reaction(
                    None, "idle", (), 0.0, self.model.backend,
                    camera_expression=cam_expr, mic_tone=mic_tone, face_rect=face_rect, mic_level=level,
                ),
                level,
                face,
            )

        # If camera sees a furrowed brow without speech, map into accusation/skeptical axis
        eff_level = max(level, brow_tension * 0.85) if (not voiced and brow_tension >= 0.58) else level
        eff_rise = max(rise, brow_tension * 0.78) if (not voiced and brow_tension >= 0.58) else rise
        audio_mask = int(voiced or brow_tension >= 0.58)
        mask = (audio_mask, audio_mask, int(voiced), int(face is not None), int(face is not None))
        result = self.model.classify((eff_level, eff_rise, variation, smile, motion), mask)
        return (
            replace(
                result,
                camera_expression=cam_expr,
                mic_tone=mic_tone,
                face_rect=face_rect,
                mic_level=level,
            ),
            level,
            face,
        )

    def _visual_cues(self, frame, previous_face):
        import cv2

        if self._face_cascade is None:
            base = Path(cv2.data.haarcascades)
            cascades = []
            for name in ("frontalface_default", "smile"):
                xml = (base / f"haarcascade_{name}.xml").read_text(encoding="utf-8")
                storage = cv2.FileStorage(xml, cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
                classifier = cv2.CascadeClassifier()
                loaded = classifier.read(storage.getFirstTopLevelNode())
                storage.release()
                if not loaded:
                    raise RuntimeError(f"无法加载摄像头特征模型 {name}")
                cascades.append(classifier)
            self._face_cascade, self._smile_cascade = cascades

        faces = self._face_cascade.detectMultiScale(frame, 1.15, 5, minSize=(36, 36))
        if len(faces) == 0:
            return None, 0.0, 0.0, 0.0, None, "未检测到人脸"
        x, y, width, height = (int(v) for v in max(faces, key=lambda rect: rect[2] * rect[3]))
        mouth = frame[y + height // 2:y + height, x:x + width]
        smiles = self._smile_cascade.detectMultiScale(mouth, 1.3, 16)
        smile = 0.95 if len(smiles) else 0.0

        # Estimate brow furrow tension from upper-middle face vertical edge energy
        brow_roi = frame[y + int(height * 0.22):y + int(height * 0.42), x + int(width * 0.25):x + int(width * 0.75)]
        brow_tension = 0.0
        if brow_roi.size >= 36:
            gx = np.abs(np.diff(brow_roi.astype(np.float32), axis=1))
            brow_tension = min(1.0, float(np.mean(gx)) / 28.0)

        center = (float(x + width / 2.0), float(y + height / 2.0))
        distance = 0.0 if previous_face is None else float(np.linalg.norm(np.subtract(center, previous_face)))
        motion = min(1.0, distance / max(1.0, width * 0.26))

        if smile > 0.5:
            expr = "微笑愉悦"
        elif motion >= 0.55:
            expr = "神情激动/晃动"
        elif brow_tension >= 0.60:
            expr = "皱眉质疑"
        elif motion >= 0.20:
            expr = "微表情变化"
        else:
            expr = "专注平静"
        return center, smile, motion, brow_tension, (x, y, width, height), expr
