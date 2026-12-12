"""Deterministic, network-free six-seat Werewolf rules with strict memory isolation.

Only this module owns hidden roles and per-seat private memory vaults.
Give an agent ``observe(seat)`` rather than the engine object, its internal
attributes, or a spectator transcript.
"""
from __future__ import annotations

from copy import deepcopy
import random
from typing import Any, Iterable, Mapping


ROLE_NAMES = {"wolf": "狼人", "seer": "预言家", "witch": "女巫", "villager": "平民"}
TEACHING_ROLES = ("wolf", "seer", "villager", "villager", "villager", "villager")
CLASSIC_ROLES = ("wolf", "wolf", "seer", "witch", "villager", "villager")
TARGET_ACTIONS = {"attack", "inspect", "vote", "heal", "poison"}
PHASE_NAMES = {
    "idle": "未开局",
    "night": "夜晚",
    "discussion": "白天发言",
    "vote": "投票",
    "revote": "平票重投",
    "ended": "本局结束",
}
EMOTIONS = {
    "idle", "happy", "thinking", "speaking", "sad",
    "surprised", "listening", "skeptical", "nervous",
}


class GameEngine:
    """Six seats supporting both teaching and classic boards with isolated AI memory.

    ``current_actor`` and ``expected_action`` are trusted local scheduling APIs.
    They MUST NOT be broadcast to other players during the night. Public UI
    should use ``state``; a player's private UI should use ``observe(seat)``.
    No UI, speech, API, or file access is performed here.
    """

    def __init__(
        self,
        seed: int | None = None,
        human_seats: Iterable[int] = (1,),
        names: Mapping[int, str] | None = None,
        *,
        classic: bool = False,
        personality_cards: Mapping[int, tuple[str, ...]] | None = None,
        random_order: bool = False,
    ) -> None:
        self._rng = random.Random(seed)
        self.human_seats = frozenset(human_seats)
        if not self.human_seats or len(self.human_seats) > 5 or not self.human_seats <= set(range(1, 7)):
            raise ValueError("真人席位须为 1–6 中的 1–5 个席位")
        self.names = {seat: str((names or {}).get(seat, f"{seat}号")) for seat in range(1, 7)}
        self.lineup = CLASSIC_ROLES if classic else TEACHING_ROLES
        self._personality_cards = dict(personality_cards or {})
        self._personalities: dict[int, str] = {}
        self.random_order = bool(random_order)
        self.phase = "idle"
        self.day = 0
        self.winner: str | None = None
        self._roles: dict[int, str] = {}
        self._alive: set[int] = set()
        self._queue: list[int] = []
        self._speaking_order: list[int] = []
        self._spoken_today: list[int] = []
        self._night_actions: dict[str, dict[str, Any]] = {}
        self._wolf_actions: dict[int, int] = {}
        self._witch_stock: set[str] = set()
        self._inspections: dict[int, list[dict[str, Any]]] = {}
        self._private_notes: dict[int, list[dict[str, Any]]] = {}
        self._live_cues: list[dict[str, Any]] = []
        self._votes: dict[int, int] = {}
        self._revote_candidates: list[int] = []
        self._public_log: list[dict[str, Any]] = []

    def start(self, roles: Mapping[int, str] | list[str] | None = None) -> dict[str, Any]:
        """Start/reset a game. Explicit roles are for reproducible tests only."""
        if roles is None:
            shuffled = list(self.lineup)
            self._rng.shuffle(shuffled)
            role_map = dict(enumerate(shuffled, 1))
        elif isinstance(roles, Mapping):
            role_map = dict(roles)
        else:
            role_map = dict(enumerate(roles, 1))
        if set(role_map) != set(range(1, 7)) or sorted(role_map.values()) != sorted(self.lineup):
            raise ValueError("身份分配必须符合当前六人规则")
        self._roles = role_map
        self._alive = set(range(1, 7))
        self._inspections = {seat: [] for seat in range(1, 7)}
        self._private_notes = {seat: [] for seat in range(1, 7)}
        self._live_cues = []
        self._public_log = []
        self._votes = {}
        self._night_actions = {}
        self._witch_stock = {"heal", "poison"}
        self._speaking_order = []
        self._spoken_today = []
        self._personalities = {
            seat: self._rng.choice(cards) for seat, cards in self._personality_cards.items() if cards
        }
        self._revote_candidates = []
        self.winner = None
        self.day = 1
        lineup = "、".join(f"{self.lineup.count(role)} {ROLE_NAMES[role]}" for role in dict.fromkeys(self.lineup))
        self._log("game_started", f"主持人：六人局开始。{lineup}。")
        self._begin_night()
        return self.state

    def new_game(self, seed: int | None = None) -> dict[str, Any]:
        if seed is not None:
            self._rng.seed(seed)
        return self.start()

    @property
    def current_actor(self) -> int | None:
        return self._queue[0] if self._queue else None

    @property
    def alive_seats(self) -> list[int]:
        return sorted(self._alive)

    @property
    def speaking_order(self) -> list[int]:
        return list(self._speaking_order)

    @property
    def spoken_today(self) -> list[int]:
        return list(self._spoken_today)

    def is_human(self, seat: int) -> bool:
        return seat in self.human_seats

    @property
    def public_log(self) -> list[dict[str, Any]]:
        return deepcopy(self._public_log)

    @property
    def public_blackboard(self) -> list[dict[str, Any]]:
        """Alias emphasizing the shared-only public blackboard boundary."""
        return self.public_log

    def add_host_note(self, text: str, *, event: str = "host_narration", **data: Any) -> None:
        """Append a public Host AI narration entry (never holds secret data)."""
        clean = str(text or "").strip()
        if clean:
            self._log(event, f"主持 AI：{clean}", **data)

    def record_observable_cue(self, seat: int, intent_label: str, pose_label: str, confidence: float = 0.0) -> None:
        """Record an observable public expression/voice cue detected by local perception."""
        if seat not in range(1, 7) or not intent_label:
            return
        entry = {
            "day": self.day,
            "seat": seat,
            "name": self.names[seat],
            "intent": intent_label,
            "pose": pose_label,
            "confidence": round(float(confidence), 2),
        }
        self._live_cues.append(entry)
        self._live_cues = self._live_cues[-12:]

    @property
    def state(self) -> dict[str, Any]:
        """Safe for a public screen: no live roles, inspections, private notes, or night actors."""
        snapshot: dict[str, Any] = {
            "phase": self.phase,
            "phase_name": PHASE_NAMES[self.phase],
            "day": self.day,
            "lineup": {role: self.lineup.count(role) for role in dict.fromkeys(self.lineup)},
            "winner": self.winner,
            "current_actor": None if self.phase == "night" else self.current_actor,
            "players": [
                {
                    "seat": seat,
                    "name": self.names[seat],
                    "alive": seat in self._alive,
                    "is_human": self.is_human(seat),
                }
                for seat in range(1, 7)
            ],
            "alive_seats": self.alive_seats,
            "speaking_order": self.speaking_order if self.phase in {"discussion", "vote", "revote"} else [],
            "spoken_today": self.spoken_today if self.phase == "discussion" else [],
            "revote_candidates": self._revote_candidates[:] if self.phase == "revote" else [],
            "observable_cues": deepcopy(self._live_cues[-6:]),
            "public_log": self.public_log,
        }
        if self.phase == "ended":
            snapshot["revealed_roles"] = deepcopy(self._roles)
        return snapshot

    def observe(self, seat: int) -> dict[str, Any]:
        """A strictly isolated per-player view: Public Blackboard + THIS seat's private vault only."""
        if seat not in self._roles:
            raise ValueError("请先开局，并使用有效席位 1–6")
        view = self.state
        view.update({
            "seat": seat,
            "role": self._roles[seat],
            "role_name": ROLE_NAMES[self._roles[seat]],
            "alive": seat in self._alive,
            "is_my_turn": seat == self.current_actor,
            "legal_targets": self.legal_targets(seat),
            "expected_action": self.expected_action(seat),
            # A seer killed this same night receives no new result.
            "inspections": deepcopy(self._inspections[seat]) if seat in self._alive else [],
            "private_notes": deepcopy(self._private_notes.get(seat, [])[-6:]),
        })
        role = self._roles[seat]
        if seat in self._personalities:
            view["personality"] = self._personalities[seat]
        if role == "wolf" and seat in self._alive:
            view["wolf_teammates"] = sorted(
                other for other in self._roles if other != seat and self._roles[other] == "wolf"
            )
            if view["expected_action"] == "attack":
                view["wolf_proposals"] = dict(self._wolf_actions)
        if role == "witch" and seat in self._alive:
            view["witch_stock"] = sorted(self._witch_stock)
            if view["expected_action"] == "heal":
                view["attack_victim"] = self._night_actions["attack"]["target"]
        return view

    def isolation_summary(self, *, include_secrets: bool = False) -> dict[str, Any]:
        """Return a structured summary for the UI Memory Isolation Inspector.

        Secrets (roles and private thoughts) are ONLY included when the game has
        ended and ``include_secrets=True``. During live play, only isolation
        boundary counts are exposed so zero hidden truth leaks.
        """
        allow_secrets = include_secrets and self.phase == "ended"
        seats_info = []
        for seat in range(1, 7):
            info: dict[str, Any] = {
                "seat": seat,
                "name": self.names[seat],
                "is_human": self.is_human(seat),
                "alive": seat in self._alive,
                "private_note_count": len(self._private_notes.get(seat, [])),
                "inspection_count": len(self._inspections.get(seat, [])),
                "personality": self._personalities.get(seat, ""),
            }
            if allow_secrets and seat in self._roles:
                info["role_name"] = ROLE_NAMES[self._roles[seat]]
                info["private_notes"] = deepcopy(self._private_notes.get(seat, []))
                info["inspections"] = deepcopy(self._inspections.get(seat, []))
            seats_info.append(info)
        return {
            "phase": self.phase,
            "public_entries": len(self._public_log),
            "observable_cues": len(self._live_cues),
            "secrets_revealed": allow_secrets,
            "seats": seats_info,
        }

    def expected_action(self, seat: int | None = None) -> str | None:
        actor = self.current_actor if seat is None else seat
        if actor != self.current_actor or actor is None:
            return None
        if self.phase == "night":
            role = self._roles[actor]
            if role == "witch":
                return "heal" if "heal" in self._witch_stock and "heal" not in self._night_actions else "poison"
            return {"wolf": "attack", "seer": "inspect"}[role]
        return {"discussion": "speak", "vote": "vote", "revote": "vote"}.get(self.phase)

    def legal_targets(self, seat: int | None = None) -> list[int]:
        actor = self.current_actor if seat is None else seat
        expected = self.expected_action(actor)
        if actor is None or actor not in self._alive or expected not in TARGET_ACTIONS:
            return []
        if expected == "heal":
            return [self._night_actions["attack"]["target"]]
        if expected == "attack":
            return sorted(s for s in self._alive if self._roles[s] != "wolf")
        candidates = set(self._revote_candidates) if self.phase == "revote" else self._alive
        return sorted((candidates & self._alive) - {actor})

    def validate_action(self, seat: int, action: dict[str, Any]) -> dict[str, Any]:
        """Return normalized action or raise ValueError, without mutating state."""
        if self.phase in {"idle", "ended"}:
            raise ValueError("当前没有进行中的游戏")
        if seat not in self._alive:
            raise ValueError("出局玩家不能行动")
        if seat != self.current_actor:
            raise ValueError("还没轮到该席位")
        if not isinstance(action, dict):
            raise ValueError("动作必须为字典")
        expected = self.expected_action(seat)
        if action.get("action") != expected:
            raise ValueError(f"当前应执行 {expected}")
        target = action.get("target")
        if expected in {"heal", "poison"} and target is None:
            pass
        elif expected in TARGET_ACTIONS:
            # bool is an int subclass, but never a valid seat.
            if type(target) is not int or target not in self.legal_targets(seat):
                raise ValueError("请选择当前行动允许的目标")
        else:
            target = None
        say = str(action.get("say") or "").strip()
        if expected == "speak" and not say:
            raise ValueError("发言内容不能为空")
        emotion = action.get("emotion", "idle")
        if not isinstance(emotion, str) or emotion not in EMOTIONS:
            emotion = "idle"
        thought = str(action.get("thought") or "").strip()[:160]
        cue = str(action.get("cue") or "").strip()[:60]
        result = {"action": expected, "target": target, "say": say[:500], "emotion": emotion}
        if thought:
            result["thought"] = thought
        if cue:
            result["cue"] = cue
        return result

    def submit(self, seat: int, action: dict[str, Any]) -> dict[str, Any]:
        """Submit one action; transition only when all required actions arrive."""
        clean = self.validate_action(seat, action)
        self._queue.pop(0)
        # Private thought goes ONLY into this seat's isolated vault; never public.
        if clean.get("thought"):
            self._private_notes.setdefault(seat, []).append({
                "day": self.day,
                "phase": self.phase,
                "note": clean["thought"],
            })
        if self.phase == "night":
            kind = clean["action"]
            self._night_actions[kind] = {"seat": seat, **clean}
            if kind == "attack":
                self._wolf_actions[seat] = clean["target"]
            if kind in {"heal", "poison"} and clean["target"] is not None:
                self._witch_stock.remove(kind)
            if not self._queue:
                witch = next((other for other in self._alive if self._roles[other] == "witch"), None)
                if witch is not None and self._witch_stock.difference(self._night_actions):
                    self._queue.append(witch)
                    return self.state
                self._resolve_night()
        elif self.phase == "discussion":
            self._spoken_today.append(seat)
            cue_tag = f"（{clean['cue']}）" if clean.get("cue") else ""
            self._log(
                "speech",
                f"{self.names[seat]}{cue_tag}：{clean['say']}",
                seat=seat,
                say=clean["say"],
                emotion=clean["emotion"],
                cue=clean.get("cue", ""),
            )
            if not self._queue:
                self.phase = "vote"
                self._votes = {}
                self._queue = self.alive_seats
                self._log("vote_started", "发言结束，请依次投票；不能投自己。")
        elif self.phase in {"vote", "revote"}:
            self._votes[seat] = clean["target"]
            if not self._queue:
                self._resolve_votes()
        return self.state

    def _begin_night(self) -> None:
        self.phase = "night"
        self._night_actions = {}
        self._wolf_actions = {}
        self._votes = {}
        self._revote_candidates = []
        self._speaking_order = []
        self._spoken_today = []
        # Collect wolf & seer actions before applying either, even if the seer is attacked.
        self._queue = [
            seat for role in ("wolf", "seer") for seat in self.alive_seats if self._roles[seat] == role
        ]
        self._log("night_started", f"主持人：第 {self.day} 夜，天黑请闭眼。")

    def _draw_speaking_order(self) -> list[int]:
        seats = self.alive_seats
        if not self.random_order or len(seats) <= 1:
            return seats
        order = seats[:]
        self._rng.shuffle(order)
        return order

    def _resolve_night(self) -> None:
        attack = self._night_actions.get("attack")
        inspection = self._night_actions.get("inspect")
        victim = attack["target"] if attack else None
        healed = self._night_actions.get("heal", {}).get("target")
        poisoned = self._night_actions.get("poison", {}).get("target")
        deaths = sorted({target for target in (victim if victim != healed else None, poisoned) if target is not None})
        self._alive.difference_update(deaths)
        if inspection and inspection["seat"] in self._alive:
            target = inspection["target"]
            self._inspections[inspection["seat"]].append({
                "night": self.day,
                "target": target,
                "is_wolf": self._roles[target] == "wolf",
            })
        # Never write the attacker, seer, private target or result into public history.
        announcement = "、".join(self.names[seat] for seat in deaths) + "出局。" if deaths else "昨夜平安。"
        self._log(
            "day_started",
            f"主持人：天亮了。{announcement}",
            eliminated=deaths[0] if deaths else None,
            eliminated_seats=deaths,
        )
        if self._check_winner():
            return
        self.phase = "discussion"
        self._speaking_order = self._draw_speaking_order()
        self._spoken_today = []
        self._queue = list(self._speaking_order)
        if self.random_order:
            order_text = " → ".join(f"{seat}号" for seat in self._speaking_order)
            self._log(
                "order_drawn",
                f"主持人抽签定序：第 {self.day} 天发言顺序为 {order_text}。",
                order=list(self._speaking_order),
            )

    def _resolve_votes(self) -> None:
        tally: dict[int, int] = {}
        for target in self._votes.values():
            tally[target] = tally.get(target, 0) + 1
        self._log(
            "vote_result",
            "投票结果：" + "；".join(
                f"{self.names[seat]}→{self.names[target]}" for seat, target in sorted(self._votes.items())
            ),
            votes=deepcopy(self._votes),
            tally=tally,
        )
        maximum = max(tally.values(), default=0)
        tied = sorted(seat for seat, count in tally.items() if count == maximum)
        if len(tied) > 1 and self.phase == "vote":
            self.phase = "revote"
            self._revote_candidates = tied
            self._votes = {}
            # All living players vote again. Candidates still cannot vote themselves.
            self._queue = self.alive_seats
            self._log(
                "revote_started",
                "最高票平票，仅对以下席位重投一次：" + "、".join(map(str, tied)),
                candidates=tied[:],
            )
            return
        if len(tied) == 1:
            victim = tied[0]
            self._alive.remove(victim)
            self._log("eliminated", f"{self.names[victim]}被投票出局。", eliminated=victim)
            if self._check_winner():
                return
        else:
            self._log("no_elimination", "重投仍平票，本日无人被投票出局。")
        self.day += 1
        self._begin_night()

    def _check_winner(self) -> bool:
        wolves = sum(self._roles[seat] == "wolf" for seat in self._alive)
        good = len(self._alive) - wolves
        if wolves == 0:
            self.winner = "villagers"
        elif wolves >= good:
            self.winner = "wolf"
        else:
            return False
        self.phase = "ended"
        self._queue = []
        text = "好人阵营获胜" if self.winner == "villagers" else "狼人阵营获胜"
        self._log(
            "game_ended",
            text + "。本局结束，身份公开。",
            winner=self.winner,
            revealed_roles=deepcopy(self._roles),
        )
        return True

    def _log(self, event: str, text: str, **data: Any) -> None:
        self._public_log.append({
            "id": len(self._public_log) + 1,
            "day": self.day,
            "event": event,
            "text": text,
            **data,
        })


WerewolfGame = GameEngine
