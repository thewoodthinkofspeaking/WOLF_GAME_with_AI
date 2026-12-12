"""Pure Werewolf gameplay rule guide narrated by the Desktop Pet (no tech jargon)."""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from whale_pet.services.llm import LLMClient


@dataclass(frozen=True)
class RuleSlide:
    title: str
    badge: str
    emotion: str
    scene: str
    speech: str
    bullets: tuple[str, ...]
    highlight: str


RULE_SLIDES: tuple[RuleSlide, ...] = (
    RuleSlide(
        title="六人狼人杀：两大阵营对决",
        badge="第 1 幕 · 阵营与目标",
        emotion="happy",
        scene="camps",
        speech=(
            "欢迎来到六人狼人杀！游戏里共有六位玩家，分成【狼人阵营】和【好人阵营】两大派，"
            "另外还会抽签选出一名不参与游戏的专属主持人，全程语音带着大家玩哦！"
        ),
        bullets=(
            "◆ 狼人阵营（2 人）：隐藏真实身份，每晚暗中袭击好人，白天靠演技发言误导大家。",
            "◆ 好人阵营（4 人）：包含 1 位预言家、1 位女巫和 2 位平民，通过推理找出全部狼人！",
            "◆ 专属主持人（不参战）：负责暗箱发身份牌、夜晚依次唤醒各职业、天亮抽签决定发言顺序与计票。",
        ),
        highlight="★ 核心玩法很简单：你只需要听主持人的语音引导，看懂桌面弹窗就能像线下桌游一样轻松上手！",
    ),
    RuleSlide(
        title="四大职业身份牌与技能",
        badge="第 2 幕 · 职业技能",
        emotion="speaking",
        scene="roles",
        speech=(
            "开局抽签后，每个人都会拿到一张专属身份牌，千万别让别人偷看哦！"
            "狼人晚上商量刀人，预言家每晚能查验一人好坏，女巫手握一瓶解药和一瓶毒药，平民则靠火眼金睛投票抓狼！"
        ),
        bullets=(
            "◆ 狼人 × 2：夜晚互相认识队友，共同选定一名非狼人玩家袭击；白天要努力装成好人。",
            "◆ 预言家 × 1：每晚秘密查验一名存活玩家，立刻得知对方是【好人】还是【狼人】。",
            "◆ 女巫 × 1：全局拥有 1 瓶解药（可救当晚倒牌者）和 1 瓶毒药（可毒杀任意存活者），每瓶限用一次。",
            "◆ 平民 × 2：没有夜间技能，但千万别小看平民——白天的发言分析与放逐投票全靠你们带飞！",
        ),
        highlight="★ 小技巧：好人神职既要给出有效信息，又要注意保护自己别太早暴露成为狼人目标哦！",
    ),
    RuleSlide(
        title="天黑请闭眼：夜晚行动顺序",
        badge="第 3 幕 · 暗夜流程",
        emotion="thinking",
        scene="night",
        speech=(
            "主持人喊出『天黑请闭眼』后，就进入秘密的夜晚阶段啦！"
            "主持人会按顺序悄悄唤醒狼人、预言家和女巫，轮到你的职业时屏幕会自动弹出行动窗口，选完就闭眼等待天亮！"
        ),
        bullets=(
            "1. 狼人先睁眼：两位狼人依次提议目标，统一确定今晚要袭击的席位。",
            "2. 预言家睁眼：选择一名存活玩家查验；若预言家平安活到天亮，就能看到查验结果。",
            "3. 女巫最后睁眼：得知今晚谁被袭击，决定是否使用解药救人，以及是否使用毒药淘汰一人。",
            "4. 统一结算：夜晚行动全程保密不公开，直到天亮时由主持人统一公布昨夜结果。",
        ),
        highlight="★ 注意：在本局规则中，女巫的解药与毒药可跳过不用，也可以在同一晚一起使用！",
    ),
    RuleSlide(
        title="天亮请发言：抽签定序与找破绽",
        badge="第 4 幕 · 白天讨论",
        emotion="surprised",
        scene="day",
        speech=(
            "天亮啦！主持人会公布昨夜谁出局、或者是个平安夜，然后重新随机抽签决定大家的发言顺序！"
            "轮到你发言时，仔细听前面的逻辑漏洞，也可以留意场上大家的微表情和语气变化哦！"
        ),
        bullets=(
            "◆ 公布夜果：只公布倒牌席位，不会公开出局者的真实身份牌。",
            "◆ 抽签定序：每天天亮由主持人随机抽签决定发言先后顺序，避免固定座位吃亏。",
            "◆ 轮流发言：按主持人点名顺序依次发言，可报查验、表立场、质疑矛盾或拉票站边。",
            "◆ 察言观色：说谎的人往往会在被点名时露出紧张、犹豫或前后矛盾的破绽！",
        ),
        highlight="★ 发言贴士：轮到你时可以直接对着麦克风说话或打字，确认后再提交发言！",
    ),
    RuleSlide(
        title="放逐投票与胜负判定",
        badge="第 5 幕 · 投票与胜负",
        emotion="happy",
        scene="vote",
        speech=(
            "所有存活玩家发言结束后，主持人会宣布开始投票！大家秘密选出最怀疑的席位，票数最高的玩家出局。"
            "记住不能投自己哦！平票时会加赛重投一次，狼人全部出局好人胜，狼人数追平好人则狼人翻盘！"
        ),
        bullets=(
            "◆ 秘密投票：所有存活玩家从弹窗中点选要放逐的目标（不可投自己、不可投已出局者）。",
            "◆ 平票重投：若最高票出现平票，仅在平票候选人之间重投一次；再次平票则今天无人出局。",
            "◆ 好人获胜：当全部 2 名狼人都被淘汰出局时，好人阵营立刻获胜！",
            "◆ 狼人获胜：当存活狼人数 ≥ 存活好人数（例如 2 狼对 2 好人或 1 狼对 1 好人）时，狼人获胜！",
        ),
        highlight="★ 规则全都掌握啦！点击左侧「立刻去开一局」，抽张身份牌上桌实战吧！",
    ),
)

QUICK_RULE_QUESTIONS: tuple[str, ...] = (
    "女巫的解药和毒药能在同一晚用吗？",
    "预言家第一晚被刀还能看到查验结果吗？",
    "投票平票的时候怎么处理？",
    "平民没有技能，白天应该怎么玩？",
    "狼人阵营怎么样才算赢？",
)

RULE_QA_SYSTEM_PROMPT = (
    "你是可爱的狼人杀规则小导师『鲸鱼娘大肥鱼』，正在给玩家讲解六人经典狼人杀玩法。"
    "只讲狼人杀游戏规则与桌游技巧，绝对不要谈论代码、PyTorch、API、算法或程序实现细节！\n"
    "本局规则要点：\n"
    "- 6人局：2狼人、1预言家、1女巫、2平民，另由抽签选出1名不参战的AI担任主持人。\n"
    "- 夜晚顺序：狼人商议刀人 → 预言家查验1人阵营 → 女巫决定解药/毒药（可跳过，也允许同夜双药），天亮统一结算。\n"
    "- 若预言家当夜被杀且未被救，无法获得当夜查验结果。\n"
    "- 白天主持人公布倒牌（不公开身份），随机抽签决定发言顺序，存活玩家依次发言。\n"
    "- 发言结束后秘密投票（不能投自己），最高票出局；首轮平票仅对平票候选人重投一次，再平则当天无人出局。\n"
    "- 胜负：狼人全灭好人胜；存活狼人数 >= 存活好人数则狼人胜；终局才公开全部身份牌。\n"
    "请用生动活泼、像派蒙一样自然可爱的中文回答（90字以内）。"
    '仅输出 JSON 对象：{"text":"回答","emotion":"idle|happy|thinking|surprised"}。'
)


def _offline_rule_answer(question: str) -> tuple[str, str]:
    q = question.strip()
    if "女巫" in q or "药" in q:
        return (
            "可以哦！女巫全局有 1 瓶解药和 1 瓶毒药，既可以留着不用，也可以在同一晚同时救人和毒人，天亮统一结算！",
            "happy",
        )
    if "预言家" in q or "查验" in q:
        return (
            "如果预言家在晚上被狼人袭击而且没被女巫救回来，天亮就会出局，拿不到当晚的查验结果哦；平安活下来就能立刻看到对方是好人还是狼人！",
            "thinking",
        )
    if "平票" in q or "投票" in q:
        return (
            "投票不能投自己！如果最高票出现平票，主持人会组织仅在平票的候选人里重投一次；如果重投还是平票，今天就没人出局，直接入夜~",
            "thinking",
        )
    if "平民" in q:
        return (
            "平民虽然晚上没有技能，但白天超重要！多听谁的发言前后矛盾、谁在乱带节奏、保护好真预言家并把票投给狼人，就是全场 MVP 啦！",
            "happy",
        )
    if "狼" in q or "赢" in q or "胜" in q:
        return (
            "好人要把 2 名狼人全部投出去或毒死才能赢；狼人只要在白天或夜晚把好人淘汰到『存活狼人数 ≥ 存活好人数』，就能立刻翻盘获胜！",
            "surprised",
        )
    return (
        "六人局里有 2 狼人、1 预言家、1 女巫、2 平民，听着主持人语音一步步走完夜晚行动、天亮抽序发言和投票就可以啦！看看上面的动画演示更清楚哦~",
        "happy",
    )


def ask_pet_rule_question(question: str, settings: Any) -> tuple[str, str, str]:
    """Answer a user's Werewolf gameplay question as Whale-Girl."""
    q = str(question or "").strip()
    if not q:
        return "你想问哪条狼人杀玩法规则呀？直接点快捷问题或打字问我吧~", "happy", "local_demo"
    client = LLMClient(settings)
    if client.is_demo:
        text, emotion = _offline_rule_answer(q)
        return text, emotion, "local_demo"
    messages = [
        {"role": "system", "content": RULE_QA_SYSTEM_PROMPT},
        {"role": "user", "content": q},
    ]
    try:
        raw = client.chat(messages, json_mode=True, max_tokens=200)
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        data = json.loads(cleaned)
        text = str(data.get("text") or "").strip()[:220]
        emotion = str(data.get("emotion") or "happy")
        if emotion not in {"idle", "happy", "thinking", "surprised", "sad"}:
            emotion = "happy"
        if text:
            return text, emotion, "model"
    except Exception:
        pass
    text, emotion = _offline_rule_answer(q)
    return text, emotion, "local_demo"
