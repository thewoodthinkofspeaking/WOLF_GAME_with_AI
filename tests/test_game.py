"""Meaningful rule and privacy tests; uses only Python's standard library."""

import json
import unittest

from whale_pet.game import GameEngine, get_next_ai_action


ROLES = {1: "villager", 2: "wolf", 3: "seer", 4: "villager", 5: "villager", 6: "villager"}


def game() -> GameEngine:
    result = GameEngine()
    result.start(ROLES)
    return result


def night(engine: GameEngine, victim: int = 6, inspection: int = 2) -> None:
    engine.submit(2, {"action": "attack", "target": victim})
    if engine.phase == "night":
        engine.submit(3, {"action": "inspect", "target": inspection})


def discuss(engine: GameEngine) -> None:
    while engine.phase == "discussion":
        engine.submit(engine.current_actor, {"action": "speak", "say": "请结合公开信息判断。"})


def vote(engine: GameEngine, votes: dict[int, int]) -> None:
    for actor, target in votes.items():
        engine.submit(actor, {"action": "vote", "target": target})


class RulesTests(unittest.TestCase):
    def test_live_private_views_are_isolated_and_copies(self):
        engine = game()
        state = engine.state
        self.assertNotIn("role", state)
        self.assertNotIn("revealed_roles", state)
        self.assertIsNone(state["current_actor"])
        for seat in range(1, 7):
            view = engine.observe(seat)
            self.assertEqual(view["role"], ROLES[seat])
            self.assertTrue(all("role" not in player for player in view["players"]))
            self.assertEqual(view["inspections"], [])
        state["players"][0]["alive"] = False
        state["public_log"].clear()
        self.assertTrue(engine.state["players"][0]["alive"])
        self.assertGreater(len(engine.public_log), 0)

    def test_night_is_simultaneous_and_result_is_private(self):
        engine = game()
        engine.submit(2, {"action": "attack", "target": 6, "say": "secret attack"})
        self.assertEqual(engine.phase, "night")
        self.assertIn(6, engine.alive_seats)
        self.assertEqual(engine.current_actor, 3)
        engine.submit(3, {"action": "inspect", "target": 2, "say": "secret inspect"})
        self.assertEqual(engine.phase, "discussion")
        self.assertNotIn(6, engine.alive_seats)
        self.assertEqual(engine.observe(3)["inspections"], [{"night": 1, "target": 2, "is_wolf": True}])
        self.assertEqual(engine.observe(1)["inspections"], [])
        public = json.dumps(engine.state, ensure_ascii=False)
        self.assertNotIn("secret", public)
        self.assertNotIn("is_wolf", public)

    def test_killed_seer_still_submits_but_receives_no_result(self):
        engine = game()
        engine.submit(2, {"action": "attack", "target": 3})
        self.assertEqual(engine.current_actor, 3)
        engine.submit(3, {"action": "inspect", "target": 2})
        self.assertNotIn(3, engine.alive_seats)
        self.assertEqual(engine.observe(3)["inspections"], [])
        self.assertEqual(engine.current_actor, 1)

    def test_invalid_actions_do_not_advance_state(self):
        engine = game()
        original = engine.state
        for seat, action in [
            (1, {"action": "attack", "target": 2}),
            (2, {"action": "attack", "target": 2}),
            (2, {"action": "attack", "target": True}),
            (2, {"action": "inspect", "target": 3}),
            (2, {"action": "attack", "target": 99}),
        ]:
            with self.assertRaises(ValueError):
                engine.submit(seat, action)
            self.assertEqual(engine.state, original)
            self.assertEqual(engine.current_actor, 2)
        night(engine)
        with self.assertRaises(ValueError):
            engine.submit(6, {"action": "speak", "say": "死者发言"})
        with self.assertRaises(ValueError):
            engine.submit(1, {"action": "speak", "say": " "})
        discuss(engine)
        with self.assertRaises(ValueError):
            engine.submit(1, {"action": "vote", "target": 6})

    def test_first_tie_limits_revote_targets_and_unique_revote_eliminates(self):
        engine = game()
        night(engine)
        discuss(engine)
        # Five voters, two seats receive two votes; one receives one vote.
        vote(engine, {1: 2, 2: 3, 3: 2, 4: 3, 5: 4})
        self.assertEqual(engine.phase, "revote")
        self.assertEqual(engine.state["revote_candidates"], [2, 3])
        self.assertEqual(engine.legal_targets(1), [2, 3])
        with self.assertRaises(ValueError):
            engine.submit(1, {"action": "vote", "target": 4})
        # An odd number of compulsory, valid votes cannot tie between only two
        # candidates, so this re-vote has a unique winner.
        vote(engine, {1: 3, 2: 3, 3: 2, 4: 3, 5: 2})
        self.assertEqual(engine.phase, "night")
        self.assertNotIn(3, engine.alive_seats)

    def test_second_tie_of_three_candidates_has_no_elimination(self):
        # Force a four-player day through legitimate play: eliminate a villager
        # on day1, kill another on night2 -> three alive, so teaching one-wolf
        # odd-day electorates can tie only across three candidates.
        engine = game()
        night(engine, victim=6)
        discuss(engine)
        vote(engine, {1: 4, 2: 4, 3: 4, 4: 5, 5: 4})
        night(engine, victim=5)
        self.assertEqual(engine.alive_seats, [1, 2, 3])
        discuss(engine)
        vote(engine, {1: 2, 2: 3, 3: 1})
        self.assertEqual(engine.phase, "revote")
        self.assertEqual(engine.state["revote_candidates"], [1, 2, 3])
        vote(engine, {1: 2, 2: 3, 3: 1})
        self.assertEqual(engine.phase, "night")
        self.assertEqual(engine.day, 3)
        self.assertEqual(engine.alive_seats, [1, 2, 3])
        self.assertTrue(any(event["event"] == "no_elimination" for event in engine.public_log))

    def test_good_wins_only_after_wolf_eliminated_and_roles_reveal(self):
        engine = game()
        night(engine)
        discuss(engine)
        vote(engine, {1: 2, 2: 3, 3: 2, 4: 2, 5: 2})
        self.assertEqual(engine.phase, "ended")
        self.assertEqual(engine.winner, "villagers")
        self.assertEqual(engine.state["revealed_roles"], ROLES)
        with self.assertRaises(ValueError):
            engine.submit(1, {"action": "speak", "say": "结束后"})

    def test_wolf_wins_when_wolves_reach_good_count(self):
        engine = game()
        night(engine, victim=6)
        discuss(engine)
        vote(engine, {1: 4, 2: 4, 3: 4, 4: 5, 5: 4})
        night(engine, victim=5)
        discuss(engine)
        vote(engine, {1: 3, 2: 3, 3: 1})
        self.assertEqual(engine.phase, "ended")
        self.assertEqual(engine.winner, "wolf")
        self.assertEqual(engine.alive_seats, [1, 2])


class AgentTests(unittest.TestCase):
    def test_model_receives_only_current_players_observation(self):
        engine = game()
        captured = []

        class Client:
            def chat(self, messages, json_mode=False):
                captured.append((messages, json_mode))
                return '{"action":"attack","target":6,"say":"提交","emotion":"idle"}'

        result = get_next_ai_action(engine, Client())
        view = json.loads(captured[0][0][1]["content"].split("\n", 1)[1])
        self.assertTrue(captured[0][1])
        self.assertEqual(view["seat"], 2)
        self.assertEqual(view["role"], "wolf")
        self.assertNotIn("revealed_roles", view)
        self.assertTrue(all("role" not in player for player in view["players"]))
        self.assertEqual(result["source"], "model")
        self.assertEqual(engine.phase, "night")  # A generation never commits.

    def test_invalid_model_action_falls_back_legally_without_secret_logging(self):
        engine = game()

        class Client:
            def chat(self, messages, json_mode=False):
                raise RuntimeError("sensitive provider payload or key")

        result = get_next_ai_action(engine, Client())
        self.assertEqual(result["source"], "local_demo")
        self.assertNotIn("sensitive", result["reason"])
        engine.validate_action(2, result)
        with self.assertRaises(ValueError):
            night(engine)
            get_next_ai_action(engine)  # Human seat1 starts the day.

    def test_full_offline_game_always_uses_valid_actions(self):
        engine = GameEngine(seed=42)
        engine.start()
        steps = 0
        # Run all seats with the observation-only policy, simulating human clicks.
        from whale_pet.game import fallback_action
        while engine.phase != "ended" and steps < 200:
            seat = engine.current_actor
            action = fallback_action(engine.observe(seat))
            engine.submit(seat, action)
            steps += 1
        self.assertEqual(engine.phase, "ended")
        self.assertLess(steps, 200)


if __name__ == "__main__":
    unittest.main()
