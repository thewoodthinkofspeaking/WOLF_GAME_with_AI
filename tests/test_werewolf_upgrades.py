"""Tests for 9-AI clan draw, Host AI, random speaking order, strict memory isolation, rule guide & MindSpore CUDA."""
from __future__ import annotations

import json
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from whale_pet.config import Settings
from whale_pet.game import (
    CAST,
    CAST_BY_KEY,
    HOST_CHARACTER,
    RULE_SLIDES,
    GameEngine,
    ask_pet_rule_question,
    build_messages,
    draw_ai_cast,
    fallback_action,
    generate_host_narration,
    get_next_ai_action,
)
from whale_pet.services.fast_track import (
    PRESETS,
    MindSporeIntent,
    infer_intent_from_text,
    reaction_for_character,
)


class WerewolfUpgradeTests(unittest.TestCase):
    def test_public_ai_speech_waits_for_playback(self):
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtWidgets import QApplication
        from whale_pet.ui.game_panel import GamePanel
        from whale_pet.game.engine import GameEngine

        class Playback(QObject):
            speaking = Signal(bool)
            playback_started = Signal()
            active = False

            def stop(self):
                self.active = False

            def play_prepared(self, *_args, **_kwargs):
                self.active = True
                return True

        app = QApplication.instance() or QApplication([])
        speaker = Playback()
        panel = GamePanel(Settings(), speaker)
        panel.auto_check.setChecked(False)
        game = GameEngine(human_seats=(6,))
        game.start(["wolf", "seer", "villager", "villager", "villager", "villager"])
        while game.phase == "night":
            actor = game.current_actor
            game.submit(actor, fallback_action(game.observe(actor)))
        actor = game.current_actor
        panel.game = game
        panel.cast = dict.fromkeys(range(1, 6), CAST[0])
        panel._busy = True
        action = {"action": "speak", "say": "请听我的发言。", "emotion": "idle"}
        before = game.public_log
        try:
            panel._ai_ready(panel._epoch, game, actor, action)
            self.assertEqual(game.public_log, before)
            self.assertEqual(game.current_actor, actor)
            speaker.playback_started.emit()
            self.assertEqual(game.public_log[-1]["say"], action["say"])
            self.assertNotEqual(game.current_actor, actor)
        finally:
            panel.cleanup()
            panel.deleteLater()
            app.processEvents()

    def test_nine_ai_clan_roster_and_random_draw(self):
        expected_keys = {"claude", "chatgpt", "gemini", "deepseek", "glm", "kimi", "grok", "qwen", "doubao"}
        self.assertEqual(set(CAST_BY_KEY.keys()), expected_keys)
        self.assertEqual(len(CAST), 9)
        drawn = draw_ai_cast(5)
        self.assertEqual(len(drawn), 5)
        self.assertEqual(len({c.key for c in drawn}), 5)
        self.assertEqual(HOST_CHARACTER.key, "host")

    def test_random_speaking_order_and_strict_private_note_isolation(self):
        engine = GameEngine(seed=7, human_seats=(1,), classic=True, random_order=True)
        engine.start({1: "villager", 2: "wolf", 3: "wolf", 4: "seer", 5: "witch", 6: "villager"})
        # Complete night 1 with private thoughts on each seat
        engine.submit(2, {"action": "attack", "target": 6, "thought": "2号狼秘密计划刀6号"})
        engine.submit(3, {"action": "attack", "target": 6, "thought": "3号狼同意刀6号"})
        engine.submit(4, {"action": "inspect", "target": 2, "thought": "4号预言家先验2号"})
        engine.submit(5, {"action": "heal", "target": None, "thought": "5号女巫首夜省药"})
        engine.submit(5, {"action": "poison", "target": None})

        self.assertEqual(engine.phase, "discussion")
        order = engine.speaking_order
        self.assertEqual(sorted(order), [1, 2, 3, 4, 5])
        self.assertTrue(any(e["event"] == "order_drawn" for e in engine.public_log))

        # Verify strict memory isolation: seat 2's private thought MUST NOT leak to public or seat 4/5
        public_dump = json.dumps(engine.state, ensure_ascii=False)
        self.assertNotIn("2号狼秘密计划", public_dump)
        self.assertNotIn("4号预言家先验2号", public_dump)
        obs2 = engine.observe(2)
        obs4 = engine.observe(4)
        self.assertTrue(any("2号狼秘密计划" in n["note"] for n in obs2["private_notes"]))
        self.assertFalse(any("2号狼秘密计划" in n["note"] for n in obs4["private_notes"]))
        self.assertTrue(any("4号预言家先验2号" in n["note"] for n in obs4["private_notes"]))
        self.assertFalse(any("4号预言家先验2号" in n["note"] for n in obs2["private_notes"]))

        # Isolation audit MUST NOT reveal secrets while game is live
        live_audit = engine.isolation_summary(include_secrets=True)
        self.assertFalse(live_audit["secrets_revealed"])
        self.assertTrue(all("role_name" not in s for s in live_audit["seats"]))

    def test_observable_cues_and_peer_reactions(self):
        engine = GameEngine(seed=3, human_seats=(1,), classic=True, random_order=False)
        engine.start({1: "villager", 2: "wolf", 3: "wolf", 4: "seer", 5: "witch", 6: "villager"})
        engine.record_observable_cue(1, "质疑指控", "震惊后仰", 0.88)
        obs = engine.observe(2)
        self.assertEqual(obs["observable_cues"][-1]["intent"], "质疑指控")
        self.assertEqual(infer_intent_from_text("我怀疑2号是狼人，发言漏洞太大！", "speaking"), 0)
        self.assertEqual(reaction_for_character(0, "deepseek", is_wolf=True, is_targeted=True), "nervous")
        self.assertEqual(reaction_for_character(0, "grok"), "happy")
        msgs = build_messages(obs, character=CAST_BY_KEY["kimi"])
        self.assertIn("Kimi", msgs[0]["content"])
        self.assertIn("绝对记忆隔离原则", msgs[0]["content"])

    def test_host_narration_and_rule_guide_offline(self):
        from whale_pet.game.cast import draw_host_and_cast
        host, players = draw_host_and_cast(5)
        self.assertEqual(len(players), 5)
        self.assertNotIn(host.key, {p.key for p in players})
        text, src = generate_host_narration("opening", {"ai_roster": ["2号Kimi", "3号豆包"]}, client=None, host_character=host)
        self.assertEqual(src, "local_demo")
        self.assertIn(host.name, text)
        self.assertGreaterEqual(len(RULE_SLIDES), 5)
        # Rule guide must focus purely on Werewolf gameplay, not technical implementation details
        all_rule_text = " ".join(s.speech + " " + " ".join(s.bullets) for s in RULE_SLIDES)
        self.assertNotIn("PyTorch", all_rule_text)
        self.assertNotIn("API", all_rule_text)
        ans, emo, qsrc = ask_pet_rule_question("女巫的解药和毒药能在同一晚用吗？", Settings(demo_mode=True))
        self.assertEqual(qsrc, "local_demo")
        self.assertIn("解药", ans)
        self.assertIn(emo, {"idle", "happy", "thinking", "surprised"})

    def test_pcm_resampling_and_role_dialogs(self):
        import numpy as np
        from PySide6.QtMultimedia import QAudioFormat
        from PySide6.QtWidgets import QApplication
        from whale_pet.services.devices import convert_pcm_to_16k_mono_int16
        from whale_pet.ui.role_dialogs import RoleArtWidget

        app = QApplication.instance() or QApplication([])
        fmt = QAudioFormat()
        fmt.setSampleRate(48000)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
        # 0.1s of 48kHz stereo float -> should resample to 0.1s of 16kHz mono int16 (1600 samples = 3200 bytes)
        stereo = np.zeros((4800, 2), dtype="<f4")
        stereo[:, 0] = 0.5
        stereo[:, 1] = 0.5
        out = convert_pcm_to_16k_mono_int16(stereo.tobytes(), fmt)
        self.assertEqual(len(out), 3200)
        for role in ("wolf", "seer", "witch", "villager"):
            w = RoleArtWidget(role)
            self.assertFalse(w.grab().isNull())
            w.deleteLater()
        app.processEvents()

    def test_mindspore_fast_track_classifier(self):
        from whale_pet.services.intent_process import IntentProcess

        clf = IntentProcess()
        try:
            res = clf.classify(PRESETS[0])
            self.assertEqual(res.index, 0)
            self.assertEqual(len(res.scores), 6)
            self.assertAlmostEqual(sum(res.scores), 1.0, places=4)
            self.assertIn("MindSpore", res.backend)
        finally:
            clf.close()


    def test_ai_girl_voice_profiles_and_camera_mic_perception_metadata(self):
        self.assertIn("傲娇", CAST_BY_KEY["claude"].voice_style)
        self.assertIn("雌小鬼", CAST_BY_KEY["grok"].voice_style)
        self.assertIn("派蒙", CAST_BY_KEY["deepseek"].voice_style)
        for actor in (*CAST, HOST_CHARACTER):
            self.assertTrue(actor.voice.endswith("Neural"))
            self.assertTrue(actor.voice_style)
            self.assertTrue(actor.sample_line)
        # Verify synthetic loud microphone PCM triggers mic_tone and mic_level cleanly
        import numpy as np
        from whale_pet.services.fast_track import LocalPerception

        t = np.linspace(0, 0.2, 3200, endpoint=False)
        loud_pcm = (np.sin(2 * np.pi * 440 * t) * 20000).astype("<i2").tobytes()
        from whale_pet.services.intent_process import IntentProcess

        worker = IntentProcess()
        try:
            perception = LocalPerception(lambda: worker)
            reaction, level, _face = perception.sample(loud_pcm, 0.0, None, None)
        finally:
            worker.close()
        self.assertGreater(level, 0.5)
        self.assertIsNotNone(reaction.index)
        self.assertTrue(reaction.mic_tone)


if __name__ == "__main__":
    unittest.main()
