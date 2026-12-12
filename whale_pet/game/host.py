"""DeepSeek-powered Host AI narrator drawn from the 9-AI clan (does not play).

The Host AI strictly receives PUBLIC state only — never live hidden roles or
private night choices — and provides crisp, spoken Werewolf moderator guidance
just like an in-person game host.
"""
from __future__ import annotations

import json
from typing import Any

from .cast import Character, HOST_CHARACTER


STANDARD_HOST_CUES: dict[str, str] = {
    "night_close": "天黑请闭眼。",
    "wolf_wake": "狼人请睁眼。请选择今晚袭击的目标。",
    "seer_wake": "预言家请睁眼。请选择一个人查验。",
    "witch_heal": "女巫请睁眼。请决定是否使用解药。",
    "witch_poison": "请决定是否使用毒药。",
    "vote_call": "发言结束。请秘密投票。",
}


def _host_system_prompt(host_char: Character) -> str:
    return (
        f"你是本局六人狼人杀抽签选出的专属主持人：{host_char.name}（你不参与游戏对局，仅担任中立裁判与控场主持）。\n"
        f"你的风格设定：{host_char.persona_prompt}\n"
        "请用自然口语化、像真人桌游主持人一样清晰干脆的中文输出 1-2 句主持引导语（不超过 65 字）。"
        "绝对禁止猜测或泄露未公开的身份、死亡原因或夜间秘密。"
        '仅输出 JSON 对象：{"text":"主持词"}。'
    )


def _parse_host_reply(raw: Any) -> str:
    if isinstance(raw, dict):
        text = str(raw.get("text") or raw.get("content") or "").strip()
        if text:
            return text[:130]
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict) and isinstance(data.get("text"), str) and data["text"].strip():
            return data["text"].strip()[:130]
    except (ValueError, TypeError):
        pass
    return text[:130]


def _local_host_line(event_kind: str, payload: dict[str, Any], host_char: Character) -> str:
    hname = host_char.name
    if event_kind == "opening":
        return f"我是本局主持人，{hname}。请记住自己的身份牌。"
    if event_kind == "night":
        return STANDARD_HOST_CUES["night_close"]
    if event_kind == "dawn":
        day = payload.get("day", 1)
        deaths = payload.get("deaths", [])
        order = payload.get("speaking_order_text", "")
        first_speaker = payload.get("first_speaker", "")
        lead = f"天亮了！昨夜 {'、'.join(deaths)} 出局。" if deaths else "天亮了！昨夜是个平安夜，无人倒牌。"
        tail = f"本轮抽签发言顺序为：{order}。首先请 {first_speaker} 开始发言！" if order else "请各位存活玩家准备发言！"
        return f"{lead}{tail}"
    if event_kind == "turn_call":
        speaker = payload.get("speaker_name", "下一位玩家")
        is_human = payload.get("is_human", False)
        return f"现在轮到 {speaker} 发言，请按下麦克风或输入你的观点！" if is_human else f"下面请 {speaker} 发言！"
    if event_kind == "vote":
        return STANDARD_HOST_CUES["vote_call"]
    if event_kind == "revote":
        cands = "、".join(payload.get("candidates", []))
        return f"票数打平啦！现在仅对 {cands} 进行一次加赛重投，请大家投票！"
    if event_kind == "ended":
        winner = "好人阵营" if payload.get("winner") == "villagers" else "狼人阵营"
        return f"游戏结束！恭喜【{winner}】获胜！现在公开全部身份牌，大家快来复盘吧！"
    return STANDARD_HOST_CUES.get(event_kind, "请听从主持人引导，继续当前回合。")


def generate_host_narration(
    event_kind: str,
    payload: dict[str, Any],
    client: Any = None,
    *,
    host_character: Character | None = None,
) -> tuple[str, str]:
    """Return ``(narration_text, source)``.

    For fast turn-call & night-wake prompts, uses instant deterministic cues so
    gameplay feels snappy like a live tabletop host; for major ceremonies
    (opening / dawn / revote / ended), lets DeepSeek roleplay the drawn AI Host.
    """
    host_char = host_character or HOST_CHARACTER
    fallback = _local_host_line(event_kind, payload, host_char)
    if event_kind in {"turn_call", "wolf_wake", "seer_wake", "witch_heal", "witch_poison", "vote", "night"}:
        return fallback, "local_demo"
    if client is None or getattr(client, "is_demo", True):
        return fallback, "local_demo"
    safe_payload = {"event": event_kind, **payload}
    messages = [
        {"role": "system", "content": _host_system_prompt(host_char)},
        {"role": "user", "content": "公开圆桌事件：\n" + json.dumps(safe_payload, ensure_ascii=False)},
    ]
    try:
        raw = client.chat(messages, json_mode=True, max_tokens=160)
        text = _parse_host_reply(raw)
        if text:
            return text, "model"
    except Exception:
        pass
    return fallback, "local_demo"


def build_roster_summary(cast: dict[int, Character]) -> list[str]:
    return [f"{seat}号{actor.name}" for seat, actor in sorted(cast.items())]
