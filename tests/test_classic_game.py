from copy import deepcopy
import unittest

from whale_pet.game.agents import fallback_action, get_next_ai_action
from whale_pet.game.engine import GameEngine


ROLES = ["wolf", "wolf", "seer", "witch", "villager", "villager"]


class ClassicGameTests(unittest.TestCase):
    def setUp(self):
        self.game = GameEngine(human_seats=(1, 2, 3), classic=True,
                               personality_cards={4: ("谨慎观察",)})
        self.game.start(ROLES)

    def act(self, name, target):
        return self.game.submit(self.game.current_actor, {"action": name, "target": target})

    def test_wolf_proposals_witch_inventory_and_private_views(self):
        self.assertEqual(self.game.legal_targets(1), [3, 4, 5, 6])
        with self.assertRaises(ValueError):
            self.act("attack", 2)
        self.act("attack", 5)
        self.assertEqual(self.game.observe(2)["wolf_proposals"], {1: 5})
        self.assertNotIn("wolf_proposals", self.game.observe(3))
        self.act("attack", 3)
        self.act("inspect", 1)
        self.assertEqual(self.game.observe(4)["attack_victim"], 3)
        self.assertEqual(self.game.observe(4)["personality"], "谨慎观察")
        private = deepcopy(self.game.state)
        self.assertNotIn("attack_victim", private)
        self.assertIsNone(private["current_actor"])
        self.act("heal", 3)
        self.act("poison", 2)
        self.assertEqual(self.game.observe(4)["witch_stock"], [])
        self.assertEqual(self.game.phase, "discussion")
        self.assertEqual(self.game.public_log[-1]["eliminated_seats"], [2])
        self.assertTrue(self.game.observe(3)["inspections"][0]["is_wolf"])
        self.assertNotIn("revealed_roles", self.game.state)

    def test_single_potion_can_be_reused_only_when_skipped(self):
        self.act("attack", 5)
        self.act("attack", 5)
        self.act("inspect", 1)
        self.act("heal", 5)
        self.act("poison", None)
        for _ in range(6):
            self.game.submit(self.game.current_actor, {"action": "speak", "say": "请参考公开记录。"})
        while self.game.phase in {"vote", "revote"}:
            seat = self.game.current_actor
            options = self.game.legal_targets(seat)
            self.act("vote", 6 if 6 in options else options[0])
        self.assertEqual(self.game.phase, "night")
        self.act("attack", 3)
        self.act("attack", 3)
        self.act("inspect", 2)
        self.assertEqual(self.game.current_actor, 4)
        self.assertEqual(self.game.expected_action(), "poison")
        self.assertEqual(self.game.observe(4)["witch_stock"], ["poison"])

    def test_offline_policy_finishes_classic_games(self):
        for seed in range(16):
            game = GameEngine(seed=seed, classic=True)
            game.start()
            for _ in range(100):
                if game.phase == "ended":
                    break
                seat = game.current_actor
                action = fallback_action(game.observe(seat)) if game.is_human(seat) else get_next_ai_action(game)
                game.submit(seat, action)
            self.assertEqual(game.phase, "ended", seed)
