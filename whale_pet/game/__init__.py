"""Independent six-seat Werewolf rules, 9-AI clan cast, Host AI, and rule guide."""

from .agents import build_messages, fallback_action, get_next_ai_action
from .cast import CAST, CAST_BY_KEY, HOST_CHARACTER, Character, draw_ai_cast, draw_host_and_cast, get_character
from .engine import GameEngine, PHASE_NAMES, ROLE_NAMES, WerewolfGame
from .host import STANDARD_HOST_CUES, build_roster_summary, generate_host_narration
from .rule_guide import QUICK_RULE_QUESTIONS, RULE_SLIDES, RuleSlide, ask_pet_rule_question

__all__ = [
    "CAST",
    "CAST_BY_KEY",
    "HOST_CHARACTER",
    "Character",
    "draw_ai_cast",
    "get_character",
    "GameEngine",
    "WerewolfGame",
    "PHASE_NAMES",
    "ROLE_NAMES",
    "build_messages",
    "fallback_action",
    "get_next_ai_action",
    "build_roster_summary",
    "generate_host_narration",
    "RULE_SLIDES",
    "RuleSlide",
    "QUICK_RULE_QUESTIONS",
    "ask_pet_rule_question",
]
