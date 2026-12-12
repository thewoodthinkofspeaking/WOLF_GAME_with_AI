"""UI-independent conversation adapter and validated avatar reactions."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from .llm import LLMClient, image_part

EMOTIONS = {"idle", "happy", "thinking", "surprised", "sad"}


@dataclass(frozen=True)
class Reply:
    text: str
    emotion: str
    user_message: dict


def parse_reply(raw: str) -> tuple[str, str]:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = "\n".join(cleaned.splitlines()[1:-1]).strip()
    try:
        data = json.loads(cleaned)
        if not isinstance(data, dict) or not isinstance(data.get("text"), str) or not data["text"].strip():
            raise ValueError()
        emotion = data.get("emotion", "idle")
        return data["text"].strip()[:1500], emotion if isinstance(emotion, str) and emotion in EMOTIONS else "idle"
    except (ValueError, TypeError):
        # A provider may ignore JSON mode. Its response remains ordinary text.
        return (raw.strip()[:1500] or "这次没有收到回复，请再试一次。"), "idle"


def respond(settings, history: list[dict], text: str, image: Path | None = None, perception=None) -> Reply:
    parts = [{"type": "text", "text": text or "请描述这张图片。"}]
    if image is not None:
        parts.append(image_part(image))
        if perception is not None:
            events = perception.analyze(image)
            if events:
                parts.append({"type": "text", "text": "本地感知插件的观察信号（可能有误）：" + json.dumps(
                    [vars(event) for event in events], ensure_ascii=False)})
    user_message = {"role": "user", "content": parts if image else text}
    # State comes from the app, not from stale demo dialogue or the model's guess.
    is_demo = bool(settings.demo_mode or not settings.api_key.strip())
    runtime = ("当前是本地演示模式，没有调用真实模型。" if is_demo else
               "本轮回复通过用户配置的真实模型 API 生成，当前不是本地演示，API Key 已在本次会话中配置。"
               "不要因为旧对话出现过演示或配置提示，就说用户还没启用真实聊天。")
    contract = (
        "\n\n程序提供的本轮运行状态（优先于历史状态描述）：" + runtime +
        '\n回复必须是 JSON 对象，例如 {"text":"你好，我在听。","emotion":"happy"}。'
        "text 为给用户的自然中文；emotion 只能是 idle/happy/thinking/surprised/sad。"
    )
    messages = [{"role": "system", "content": settings.system_prompt + contract}] + history[-24:] + [user_message]
    raw = LLMClient(settings).chat(messages, json_mode=True)
    answer, emotion = parse_reply(raw)
    # Do not retain base64 payloads or private camera images in conversation memory.
    stored = {"role": "user", "content": text + (" [用户附带了一张图片]" if image else "")}
    return Reply(answer, emotion, stored)


def is_game_command(text: str) -> bool:
    normalized = text.strip().rstrip("。.!！?？ ").replace(" ", "")
    return normalized in {"开一局狼人杀", "开始狼人杀", "来一局狼人杀", "请开一局狼人杀", "帮我开一局狼人杀"}
